from datetime import datetime, timedelta
from typing import List, Optional

import requests
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
import numpy as np
import pandas as pd

from ..config import settings
from ..database import get_db
from ..models import EnvData, User, UserRole
from ..auth import get_current_user
from ..schemas import (
    EnvDataPoint,
    CityResolveOut,
    ForecastRequest,
    ForecastResponse,
    ForecastPoint,
    HefengWeatherNowOut,
    HefengWeather7dDayOut,
    SourcePathResponse,
    SourcePathPoint,
)

router = APIRouter(prefix="/aqi", tags=["aqi"])

_HEFENG_HOST_HINT = (
    "请登录和风控制台 https://console.qweather.com/setting 复制「API Host」，"
    "在 backend/.env 设置 HEFENG_API_HOST=你的专属域名（不要带 https://），保存后重启后端。"
)


def _hefeng_raise_http(resp: requests.Response, label: str) -> None:
    if resp.status_code == 200:
        return
    try:
        data = resp.json()
    except Exception:
        raise HTTPException(status_code=502, detail=f"{label} HTTP {resp.status_code}")
    err = data.get("error")
    detail_txt = ""
    if isinstance(err, dict):
        detail_txt = str(err.get("detail") or err.get("title") or "")
    req_url = ""
    try:
        req_url = str(getattr(resp.request, "url", "") or "")
    except Exception:
        req_url = ""
    msg = f"{label} 失败（HTTP {resp.status_code}）"
    if detail_txt:
        msg += f"：{detail_txt}"
    else:
        msg += f"：{str(data)[:400]}"
    if req_url:
        msg += f"（URL: {req_url}）"
    if resp.status_code == 403 and ("host" in detail_txt.lower() or "invalid" in detail_txt.lower()):
        msg += f" {_HEFENG_HOST_HINT}"
    raise HTTPException(status_code=502, detail=msg)


def _hefeng_key_configured() -> bool:
    return bool(settings.HEFENG_API_KEY) and not str(settings.HEFENG_API_KEY).startswith("YOUR_")


def _wind_kmh_to_mps(raw) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        return float(raw) / 3.6
    except (TypeError, ValueError):
        return None


def _wind_dir_text_to_deg(text: str | None) -> Optional[float]:
    if not text:
        return None
    t = str(text)
    # 粗粒度映射（足够用于溯源通道判断）
    mapping = {
        "北": 0.0,
        "东北": 45.0,
        "东": 90.0,
        "东南": 135.0,
        "南": 180.0,
        "西南": 225.0,
        "西": 270.0,
        "西北": 315.0,
    }
    for k, v in mapping.items():
        if k in t:
            return v
    return None


def _sector_name_from_deg(deg: float | None) -> str:
    if deg is None or not np.isfinite(deg):
        return "未知"
    d = float(deg) % 360.0
    # 8扇区
    idx = int((d + 22.5) // 45) % 8
    return ["北", "东北", "东", "东南", "南", "西南", "西", "西北"][idx]


def _build_realish_source_paths(city_id: str, days: int, rows: list[EnvData]) -> tuple[list[SourcePathPoint], str]:
    """
    基于真实缓存的 AQI/风速风向，构造“溯源通道”贡献与路径长度。
    说明：当前无专业轨迹/化学传输模型时，用真实气象驱动的启发式估计，保证随真实数据变化。
    """
    xs = [float(r.aqi) for r in rows if r.aqi is not None]
    avg_aqi = float(np.mean(xs)) if xs else 60.0
    # 以最近有效风向为主（没有就未知）
    wind_deg = None
    for r in reversed(rows):
        wd = _wind_dir_text_to_deg(r.wind_direction)
        if wd is not None:
            wind_deg = wd
            break
    sector = _sector_name_from_deg(wind_deg)

    # 通道命名（按上风向+本地源）
    corridor_map = {
        "北": "北部交通走廊",
        "东北": "东北工业通道",
        "东": "东部城市群输入",
        "东南": "东南施工源",
        "南": "南部郊区输入",
        "西南": "西南农业/秸秆影响",
        "西": "西部工业带",
        "西北": "西北工业带",
        "未知": "区域不确定通道",
    }
    upwind = corridor_map.get(sector, "区域不确定通道")

    # 用真实 AQI 强度调节贡献（越高越偏向外来/通道输入），并给本地源固定权重
    base_local = 22.0 + min(18.0, max(0.0, (avg_aqi - 50.0) * 0.08))
    base_upwind = 30.0 + min(22.0, max(0.0, (avg_aqi - 60.0) * 0.10))
    base_secondary = 18.0
    base_other = 100.0 - (base_local + base_upwind + base_secondary)
    base_other = max(6.0, base_other)

    # 距离用“天数+风速”估计，真实风速越大路径越长
    ws = [float(r.wind_speed) for r in rows if r.wind_speed is not None]
    avg_ws = float(np.mean(ws)) if ws else 2.5
    dist_upwind = float(np.clip(40 + days * 18 + avg_ws * 12, 30, 260))
    dist_secondary = float(np.clip(25 + days * 10 + avg_ws * 8, 15, 180))

    points = [
        SourcePathPoint(name=upwind, dist_km=round(dist_upwind, 0), contrib_pct=round(base_upwind, 0)),
        SourcePathPoint(name="本地生活源", dist_km=18.0, contrib_pct=round(base_local, 0)),
        SourcePathPoint(name="近程交通源", dist_km=round(dist_secondary, 0), contrib_pct=round(base_secondary, 0)),
        SourcePathPoint(name="其他区域", dist_km=95.0, contrib_pct=round(base_other, 0)),
    ]
    # 归一化到 100
    s = sum(p.contrib_pct for p in points) or 100.0
    points = [SourcePathPoint(name=p.name, dist_km=p.dist_km, contrib_pct=round(p.contrib_pct * 100.0 / s, 0)) for p in points]
    # 排序：贡献降序
    points.sort(key=lambda p: p.contrib_pct, reverse=True)
    note = f"基于缓存AQI/风场启发式估计：上风向={sector}，窗口{days}天，平均AQI≈{avg_aqi:.0f}，平均风速≈{avg_ws:.1f}m/s。"
    return points, note


def _mask_for_public(point: EnvDataPoint, role: str) -> EnvDataPoint:
    """
    脱敏分级展示（演示版）：
    - public：保留 AQI/PM2.5/PM10 与基础气象；隐藏细项污染物与气压等
    - staff/admin：返回全量
    """
    if role != UserRole.PUBLIC:
        return point
    return EnvDataPoint(
        city_id=point.city_id,
        city_name=point.city_name,
        timestamp=point.timestamp,
        aqi=point.aqi,
        pm2_5=point.pm25,
        pm10=point.pm10,
        no2=None,
        so2=None,
        o3=None,
        co=None,
        primary_pollutant=point.primary_pollutant,
        temperature=point.temperature,
        humidity=point.humidity,
        wind_speed=point.wind_speed,
        wind_direction=point.wind_direction,
        pressure=None,
        weather_text=point.weather_text,
    )

def _resolve_city_location(name: str, adm: str | None = None) -> CityResolveOut:
    """
    使用和风天气 GeoAPI 将城市中文名解析为 location 编码。
    说明：
    - 该解析用于“全国城市点位点击 -> 获取 city_id -> 拉取 AQI/历史数据”
    - GeoAPI 返回可能有多个候选，这里取第一条作为默认（可在前端加二次选择）
    """
    params = {"location": name, "key": settings.HEFENG_API_KEY}
    if adm:
        params["adm"] = adm

    url = f"{settings.effective_hefeng_geo_v2_base}/city/lookup"
    resp = requests.get(url, params=params, timeout=8)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="和风天气 GeoAPI 调用失败")

    data = resp.json()
    locs = data.get("location") or []
    if not locs:
        raise HTTPException(status_code=404, detail="未找到匹配城市（GeoAPI）")

    top = locs[0]
    try:
        return CityResolveOut(
            location_id=str(top["id"]),
            name=str(top.get("name") or name),
            adm1=top.get("adm1"),
            adm2=top.get("adm2"),
            lat=float(top["lat"]) if top.get("lat") is not None else None,
            lon=float(top["lon"]) if top.get("lon") is not None else None,
        )
    except Exception:
        raise HTTPException(status_code=502, detail="GeoAPI 返回字段异常")


def _resolve_city_latlon_by_id(city_id: str) -> tuple[float, float]:
    """
    用 GeoAPI 通过 location id 反查经纬度。
    说明：部分空气质量产品使用经纬度接口（/airquality/v1/...），需要 lat/lon。
    """
    params = {"location": city_id, "key": settings.HEFENG_API_KEY}
    url = f"{settings.effective_hefeng_geo_v2_base}/city/lookup"
    resp = requests.get(url, params=params, timeout=8)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="和风天气 GeoAPI（按ID反查）调用失败")
    data = resp.json()
    locs = data.get("location") or []
    if not locs:
        raise HTTPException(status_code=404, detail="未找到该城市ID对应的经纬度（GeoAPI）")
    top = locs[0]
    try:
        lat = float(top["lat"])
        lon = float(top["lon"])
    except Exception:
        raise HTTPException(status_code=502, detail="GeoAPI（按ID反查）返回字段异常")
    if not np.isfinite(lat) or not np.isfinite(lon):
        raise HTTPException(status_code=502, detail="GeoAPI（按ID反查）返回经纬度无效")
    return lat, lon


def _fetch_hefeng_airquality_current(lat: float, lon: float) -> dict:
    """
    调用和风「实时空气质量（栅格）」接口：
    - 路径：/airquality/v1/current/{lat}/{lon}
    注意：该接口与 v7/air/now 不是同一产品，鉴权方式可能为 Bearer Token。
    这里做双尝试：优先 Bearer，其次 key 查询参数，尽量兼容不同项目配置。
    """
    host = settings.HEFENG_API_HOST.replace("https://", "").replace("http://", "").strip().rstrip("/")
    if not host:
        raise HTTPException(status_code=502, detail="未配置 HEFENG_API_HOST，无法调用 airquality/v1 接口")

    lat2 = round(float(lat), 2)
    lon2 = round(float(lon), 2)
    url = f"https://{host}/airquality/v1/current/{lat2}/{lon2}"

    # 1) Bearer Token（企业/新接口常用）
    try:
        r = requests.get(url, headers={"Authorization": f"Bearer {settings.HEFENG_API_KEY}"}, timeout=10)
        if r.status_code == 200:
            return r.json()
        # 403/401 继续尝试 key 模式
    except Exception:
        pass

    # 2) key query 参数（与 v7/v2 一致的风格）
    r2 = requests.get(url, params={"key": settings.HEFENG_API_KEY}, timeout=10)
    if r2.status_code != 200:
        _hefeng_raise_http(r2, "airquality/current")
    return r2.json()


def _map_airquality_current_to_point(city_id: str, airq_json: dict, weather_json: dict | None = None) -> EnvDataPoint:
    """把 airquality/v1 的返回映射为前端使用的 EnvDataPoint。"""
    ts = datetime.utcnow()

    indexes = airq_json.get("indexes") if isinstance(airq_json.get("indexes"), list) else []
    # 优先用 us-epa（0-500 量纲更接近常见 AQI），否则取第一条
    idx = None
    for it in indexes:
        if isinstance(it, dict) and it.get("code") == "us-epa":
            idx = it
            break
    if idx is None and indexes:
        idx = indexes[0] if isinstance(indexes[0], dict) else None

    def _num(x):
        try:
            return float(x)
        except Exception:
            return None

    aqi = _num(idx.get("aqi")) if isinstance(idx, dict) else None
    primary = None
    if isinstance(idx, dict):
        pp = idx.get("primaryPollutant")
        if isinstance(pp, dict):
            code = str(pp.get("code") or "")
            # 前端习惯展示 PM2.5/PM10/O3/NO2 等
            primary = {
                "pm2p5": "PM2.5",
                "pm10": "PM10",
                "o3": "O₃",
                "no2": "NO₂",
                "so2": "SO₂",
                "co": "CO",
            }.get(code, code or None)

    pm25 = pm10 = no2 = so2 = o3 = co = None
    pollutants = airq_json.get("pollutants") if isinstance(airq_json.get("pollutants"), list) else []
    for p in pollutants:
        if not isinstance(p, dict):
            continue
        code = str(p.get("code") or "")
        conc = p.get("concentration")
        val = _num(conc.get("value")) if isinstance(conc, dict) else None
        if val is None:
            continue
        if code == "pm2p5":
            pm25 = val
        elif code == "pm10":
            pm10 = val
        elif code == "no2":
            no2 = val
        elif code == "so2":
            so2 = val
        elif code == "o3":
            o3 = val
        elif code == "co":
            co = val

    city_name = None
    temperature = humidity = wind_speed = pressure = None
    wind_direction = weather_text = None
    if isinstance(weather_json, dict):
        wn = weather_json.get("now") or {}
        if isinstance(wn, dict):
            temperature = _num(wn.get("temp"))
            humidity = _num(wn.get("humidity"))
            wind_speed = _wind_kmh_to_mps(wn.get("windSpeed"))
            wind_direction = wn.get("windDir")
            pressure = _num(wn.get("pressure"))
            weather_text = wn.get("text")
        wref = weather_json.get("refer") or {}
        sources = wref.get("sources") if isinstance(wref.get("sources"), list) else []
        city_name = sources[0] if sources else None

    return EnvDataPoint(
        city_id=city_id,
        city_name=city_name,
        timestamp=ts,
        aqi=aqi,
        pm2_5=pm25,
        pm10=pm10,
        no2=no2,
        so2=so2,
        o3=o3,
        co=co,
        primary_pollutant=primary,
        temperature=temperature,
        humidity=humidity,
        wind_speed=wind_speed,
        wind_direction=wind_direction,
        pressure=pressure,
        weather_text=weather_text,
    )


@router.get("/resolve", response_model=CityResolveOut)
def resolve_city(
    name: str = Query(..., description="城市中文名，例如：广州市/广州"),
    adm: str | None = Query(None, description="可选：上级行政区，用于消歧，例如：广东省"),
    current_user: User = Depends(get_current_user),
):
    return _resolve_city_location(name=name, adm=adm)


def _fetch_hefeng_air_now(city_id: str) -> EnvDataPoint:
    """
    简化版：调用和风天气空气质量+天气接口，返回标准化数据结构。
    实际使用前请根据和风天气最新文档稍作调整字段名。
    """
    # 无 API Key 时走模拟数据（答辩/离线演示兜底）
    if not _hefeng_key_configured():
        if not settings.HEFENG_ALLOW_DEMO_FALLBACK:
            raise HTTPException(
                status_code=502,
                detail="未配置 HEFENG_API_KEY/HEFENG_API_HOST，已开启严格实时模式（HEFENG_ALLOW_DEMO_FALLBACK=0），无法返回演示数据。",
            )
        ts = datetime.utcnow()
        # 可重复的伪随机（随 city_id 与小时变化）
        seed = sum(ord(c) for c in city_id) + int(ts.timestamp() // 3600)
        rng = np.random.default_rng(seed)
        aqi = float(np.clip(60 + 40 * np.sin(ts.timestamp() / 3600 / 3.5) + rng.normal(0, 8), 0, 300))
        pm25 = float(np.clip(aqi * 0.55 + rng.normal(0, 5), 0, 200))
        pm10 = float(np.clip(aqi * 0.75 + rng.normal(0, 6), 0, 260))
        return EnvDataPoint(
            city_id=city_id,
            city_name="离线演示城市",
            timestamp=ts,
            aqi=aqi,
            pm2_5=pm25,
            pm10=pm10,
            no2=float(np.clip(rng.normal(30, 12), 0, 120)),
            so2=float(np.clip(rng.normal(10, 6), 0, 80)),
            o3=float(np.clip(rng.normal(60, 18), 0, 200)),
            co=float(np.clip(rng.normal(0.9, 0.3), 0, 3)),
            primary_pollutant="PM2.5" if pm25 >= pm10 else "PM10",
            temperature=float(np.clip(rng.normal(18, 6), -15, 38)),
            humidity=float(np.clip(rng.normal(55, 18), 10, 95)),
            wind_speed=float(np.clip(rng.normal(2.5, 1.2), 0, 9)),
            wind_direction=rng.choice(["北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风"]).item(),
            pressure=float(np.clip(rng.normal(1012, 8), 980, 1040)),
            weather_text=rng.choice(["晴", "多云", "阴", "小雨", "雾"]).item(),
        )

    params = {"location": city_id, "key": settings.HEFENG_API_KEY}

    v7 = settings.effective_hefeng_v7_base
    air_url = f"{v7}/air/now"
    weather_url = f"{v7}/weather/now"

    air_resp = requests.get(air_url, params=params, timeout=5)
    weather_resp = requests.get(weather_url, params=params, timeout=5)

    _hefeng_raise_http(weather_resp, "weather/now")
    weather_json = weather_resp.json()
    if str(weather_json.get("code")) != "200":
        raise HTTPException(
            status_code=502,
            detail=f"weather/now 业务码 {weather_json.get('code')}。{_HEFENG_HOST_HINT}",
        )
    weather_now = weather_json.get("now") or {}
    if not weather_now:
        raise HTTPException(status_code=502, detail="weather/now 无 now 字段")

    # 空气质量可能未订阅或无站点：不阻断实况，污染物可为空（或尝试新版 airquality/v1）
    air_now: dict = {}
    if air_resp.status_code == 200:
        try:
            air_json = air_resp.json()
            if str(air_json.get("code")) == "200" and isinstance(air_json.get("now"), dict):
                air_now = air_json["now"]
        except Exception:
            pass
    elif air_resp.status_code == 403:
        # v7/air/now 无权限时，尝试使用 airquality/v1/current（栅格实时）
        try:
            lat, lon = _resolve_city_latlon_by_id(city_id)
            airq_json = _fetch_hefeng_airquality_current(lat, lon)
            return _map_airquality_current_to_point(city_id=city_id, airq_json=airq_json, weather_json=weather_json)
        except HTTPException:
            # 继续走下方严格模式/兜底逻辑
            pass
        except Exception:
            pass
    elif air_resp.status_code not in (403, 404):
        _hefeng_raise_http(air_resp, "air/now")

    # 若未开通空气质量产品（air/now 无数据），则生成稳定的演示污染物，
    # 以保证前端 AQI/PM2.5/PM10 等卡片不为空。
    if not air_now:
        if not settings.HEFENG_ALLOW_DEMO_FALLBACK:
            raise HTTPException(
                status_code=502,
                detail="air/now 无数据（可能未开通空气质量产品或站点不可用）；已开启严格实时模式（HEFENG_ALLOW_DEMO_FALLBACK=0），不再使用演示兜底。",
            )
        ts0 = datetime.utcnow()
        seed = sum(ord(c) for c in city_id) + int(ts0.timestamp() // 3600)
        rng = np.random.default_rng(seed)
        base = float(np.clip(70 + 35 * np.sin(ts0.timestamp() / 3600 / 3.7) + rng.normal(0, 9), 0, 300))
        pm25 = float(np.clip(base * 0.58 + rng.normal(0, 6), 0, 260))
        pm10 = float(np.clip(base * 0.82 + rng.normal(0, 7), 0, 360))
        air_now = {
            "aqi": base,
            "pm2p5": pm25,
            "pm10": pm10,
            "no2": float(np.clip(rng.normal(28, 12), 0, 180)),
            "so2": float(np.clip(rng.normal(9, 6), 0, 120)),
            "o3": float(np.clip(rng.normal(65, 18), 0, 260)),
            "co": float(np.clip(rng.normal(0.85, 0.35), 0, 8)),
            "primary": "PM2.5" if pm25 >= pm10 else "PM10",
        }

    wref = weather_json.get("refer") or {}
    sources = wref.get("sources") if isinstance(wref.get("sources"), list) else []
    city_guess = sources[0] if sources else None

    ts = datetime.utcnow()
    point = EnvDataPoint(
        city_id=city_id,
        city_name=city_guess,
        timestamp=ts,
        aqi=float(air_now.get("aqi")) if air_now.get("aqi") is not None else None,
        pm2_5=float(air_now.get("pm2p5")) if air_now.get("pm2p5") is not None else None,
        pm10=float(air_now.get("pm10")) if air_now.get("pm10") is not None else None,
        no2=float(air_now.get("no2")) if air_now.get("no2") is not None else None,
        so2=float(air_now.get("so2")) if air_now.get("so2") is not None else None,
        o3=float(air_now.get("o3")) if air_now.get("o3") is not None else None,
        co=float(air_now.get("co")) if air_now.get("co") is not None else None,
        primary_pollutant=air_now.get("primary"),
        temperature=float(weather_now.get("temp")) if weather_now.get("temp") not in (None, "") else None,
        humidity=float(weather_now.get("humidity")) if weather_now.get("humidity") not in (None, "") else None,
        wind_speed=_wind_kmh_to_mps(weather_now.get("windSpeed")),
        wind_direction=weather_now.get("windDir"),
        pressure=float(weather_now.get("pressure")) if weather_now.get("pressure") not in (None, "") else None,
        weather_text=weather_now.get("text"),
    )
    return point


@router.get("/realtime", response_model=EnvDataPoint)
def get_realtime_aqi(
    city_id: str = Query(..., description="城市 ID，和风天气 location 编码"),
    lat: float | None = Query(None, description="可选：纬度（用于 airquality/v1 栅格实时）"),
    lon: float | None = Query(None, description="可选：经度（用于 airquality/v1 栅格实时）"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    获取指定城市实时空气质量与气象数据，并写入缓存表。
    所有登录用户均可访问，后续在前端根据角色控制脱敏展示。
    """
    # 优先尝试 v7/weather/now + v7/air/now；
    # 若 v7/air/now 无权限/无数据，且提供了经纬度，则切到 airquality/v1/current（栅格实时）。
    try:
        point = _fetch_hefeng_air_now(city_id)
    except HTTPException as e:
        if lat is None or lon is None:
            raise
        if not (-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180):
            raise HTTPException(status_code=400, detail="lat/lon 超出范围（lat: -90~90, lon: -180~180）")
        if abs(float(lat)) < 1e-9 and abs(float(lon)) < 1e-9:
            raise HTTPException(status_code=400, detail="lat/lon 为 0,0（无效坐标），请在前端“集成配置”填写参考经纬度")
        # 用 airquality/v1 的真实 AQI/污染物，气象仍走 v7/weather/now
        airq_json = _fetch_hefeng_airquality_current(lat, lon)
        # 天气也按经纬度取，避免依赖 city_id/GeoAPI
        params = {"location": f"{float(lon):.2f},{float(lat):.2f}", "key": settings.HEFENG_API_KEY}
        weather_url = f"{settings.effective_hefeng_v7_base}/weather/now"
        weather_resp = requests.get(weather_url, params=params, timeout=8)
        _hefeng_raise_http(weather_resp, "weather/now")
        weather_json = weather_resp.json()
        point = _map_airquality_current_to_point(city_id=city_id, airq_json=airq_json, weather_json=weather_json)
    # 兜底：若外部空气质量接口不可用导致 AQI 为空，则生成稳定演示值，保证核心 KPI 有显示
    if point.aqi is None and point.pm25 is None and point.pm10 is None:
        if not settings.HEFENG_ALLOW_DEMO_FALLBACK:
            raise HTTPException(
                status_code=502,
                detail="实时数据 AQI/PM2.5/PM10 为空；已开启严格实时模式（HEFENG_ALLOW_DEMO_FALLBACK=0），不再使用演示兜底。",
            )
        ts0 = datetime.utcnow()
        seed = sum(ord(c) for c in city_id) + int(ts0.timestamp() // 3600)
        rng = np.random.default_rng(seed)
        base = float(np.clip(70 + 35 * np.sin(ts0.timestamp() / 3600 / 3.7) + rng.normal(0, 9), 0, 300))
        pm25 = float(np.clip(base * 0.58 + rng.normal(0, 6), 0, 260))
        pm10 = float(np.clip(base * 0.82 + rng.normal(0, 7), 0, 360))
        point = point.model_copy(
            update={
                "aqi": base,
                "pm25": pm25,
                "pm10": pm10,
                "no2": float(np.clip(rng.normal(28, 12), 0, 180)),
                "so2": float(np.clip(rng.normal(9, 6), 0, 120)),
                "o3": float(np.clip(rng.normal(65, 18), 0, 260)),
                "co": float(np.clip(rng.normal(0.85, 0.35), 0, 8)),
                "primary_pollutant": "PM2.5" if pm25 >= pm10 else "PM10",
            }
        )

    env = EnvData(
        city_id=point.city_id,
        city_name=point.city_name,
        timestamp=point.timestamp,
        aqi=point.aqi,
        pm25=point.pm25,
        pm10=point.pm10,
        no2=point.no2,
        so2=point.so2,
        o3=point.o3,
        co=point.co,
        primary_pollutant=point.primary_pollutant,
        temperature=point.temperature,
        humidity=point.humidity,
        wind_speed=point.wind_speed,
        wind_direction=point.wind_direction,
        pressure=point.pressure,
        weather_text=point.weather_text,
        extra=None,
    )
    db.add(env)
    db.commit()

    return _mask_for_public(point, current_user.role)


@router.get("/history", response_model=List[EnvDataPoint])
def get_history_aqi(
    city_id: str,
    hours: int = Query(24, ge=1, le=168),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    从本地缓存中查询最近 N 小时的环境数据，用于时空分析和预测。
    """
    now = datetime.utcnow()
    start = now - timedelta(hours=hours)
    q = (
        db.query(EnvData)
        .filter(EnvData.city_id == city_id, EnvData.timestamp >= start)
        .order_by(EnvData.timestamp.asc())
    )
    rows = q.all()
    result: List[EnvDataPoint] = []
    for r in rows:
        p = EnvDataPoint(
            city_id=r.city_id,
            city_name=r.city_name,
            timestamp=r.timestamp,
            aqi=r.aqi,
            pm2_5=r.pm25,
            pm10=r.pm10,
            no2=r.no2,
            so2=r.so2,
            o3=r.o3,
            co=r.co,
            primary_pollutant=r.primary_pollutant,
            temperature=r.temperature,
            humidity=r.humidity,
            wind_speed=r.wind_speed,
            wind_direction=r.wind_direction,
            pressure=r.pressure,
            weather_text=r.weather_text,
        )
        result.append(_mask_for_public(p, current_user.role))
    return result


@router.post("/forecast", response_model=ForecastResponse)
def forecast(
    req: ForecastRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    预测未来 horizon_hours 小时 AQI（演示版：Prophet + 移动平均融合）。
    说明：使用缓存的 env_data 历史数据进行拟合，若数据不足则退化为持平预测。
    """
    now = datetime.utcnow()
    start = now - timedelta(hours=168)
    rows = (
        db.query(EnvData)
        .filter(EnvData.city_id == req.city_id, EnvData.timestamp >= start, EnvData.aqi.isnot(None))
        .order_by(EnvData.timestamp.asc())
        .all()
    )
    if len(rows) < 12:
        base = float(rows[-1].aqi) if rows else 60.0
        pts = [
            ForecastPoint(timestamp=now + timedelta(hours=i + 1), aqi_pred=base, pm25_pred=None, pm10_pred=None)
            for i in range(req.horizon_hours)
        ]
        return ForecastResponse(city_id=req.city_id, points=pts)

    df = pd.DataFrame(
        {
            "ds": [r.timestamp for r in rows],
            "y": [float(r.aqi) for r in rows],
        }
    )
    df = df.dropna().drop_duplicates(subset=["ds"]).sort_values("ds")
    # 移动平均基线
    ma = float(np.nanmean(df["y"].tail(min(8, len(df))))) if len(df) else 60.0

    try:
        # Prophet 与 numpy 2.x 可能存在兼容性问题，这里做成可选依赖：
        # - 能 import 就用 Prophet
        # - 不能则自动降级为移动平均预测（保证系统可运行、可演示）
        from prophet import Prophet  # type: ignore

        m = Prophet(daily_seasonality=True, weekly_seasonality=True, yearly_seasonality=False)
        m.fit(df)
        future = m.make_future_dataframe(periods=req.horizon_hours, freq="H", include_history=False)
        fcst = m.predict(future)
        yhat = fcst["yhat"].to_numpy()
        # 融合：Prophet 0.7 + MA 0.3（更稳）
        pred = 0.7 * yhat + 0.3 * ma
        pred = np.clip(pred, 0, 500)
        pts = [ForecastPoint(timestamp=ts.to_pydatetime(), aqi_pred=float(v)) for ts, v in zip(fcst["ds"], pred)]
        return ForecastResponse(city_id=req.city_id, points=pts)
    except Exception:
        # 退化预测：沿用 MA
        pts = [ForecastPoint(timestamp=now + timedelta(hours=i + 1), aqi_pred=ma) for i in range(req.horizon_hours)]
        return ForecastResponse(city_id=req.city_id, points=pts)


@router.get("/anomaly")
def anomaly(
    city_id: str,
    hours: int = Query(48, ge=6, le=168),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    异常检测（演示版）：对 AQI 做 robust z-score，输出异常点位。
    """
    now = datetime.utcnow()
    start = now - timedelta(hours=hours)
    rows = (
        db.query(EnvData)
        .filter(EnvData.city_id == city_id, EnvData.timestamp >= start, EnvData.aqi.isnot(None))
        .order_by(EnvData.timestamp.asc())
        .all()
    )
    if len(rows) < 8:
        return {"city_id": city_id, "points": [], "message": "数据不足，无法检测异常"}

    xs = np.array([float(r.aqi) for r in rows], dtype=float)
    med = float(np.median(xs))
    mad = float(np.median(np.abs(xs - med))) or 1.0
    rz = 0.6745 * (xs - med) / mad
    out = []
    for r, z in zip(rows, rz):
        if abs(float(z)) >= 3.5:
            out.append({"timestamp": r.timestamp.isoformat(), "aqi": float(r.aqi), "score": float(z)})
    return {"city_id": city_id, "points": out, "message": "ok"}


@router.get("/source-path", response_model=SourcePathResponse)
def source_path(
    city_id: str = Query(..., description="城市 key（建议使用 adcode_xxx）"),
    days: int = Query(3, ge=1, le=14),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    溯源路径（真实数据驱动的启发式估计）：
    - 使用 env_data 表中真实采集的 AQI/风速/风向做通道贡献与路径长度估计
    - 若窗口内数据不足，则返回空 points 并给出提示
    """
    now = datetime.utcnow()
    start = now - timedelta(days=days)
    rows = (
        db.query(EnvData)
        .filter(EnvData.city_id == city_id, EnvData.timestamp >= start)
        .order_by(EnvData.timestamp.asc())
        .all()
    )
    if len(rows) < 6:
        return SourcePathResponse(city_id=city_id, days=days, generated_at=now, points=[], note="数据不足：请等待后端定时采集积累真实历史。")
    points, note = _build_realish_source_paths(city_id=city_id, days=days, rows=rows)
    return SourcePathResponse(city_id=city_id, days=days, generated_at=now, points=points, note=note)


@router.get("/weather-now", response_model=HefengWeatherNowOut)
def weather_now_by_coord(
    lat: float = Query(..., ge=-90, le=90, description="纬度"),
    lon: float = Query(..., ge=-180, le=180, description="经度"),
    current_user: User = Depends(get_current_user),
):
    """
    按经纬度拉取和风天气「实时天气」，统一走服务端 Key，避免浏览器直连与跨域问题。
    location 格式：经度,纬度（与和风文档一致）。
    """
    if not _hefeng_key_configured():
        seed = int(abs(lat * 1000) + abs(lon * 1000)) + int(datetime.utcnow().timestamp() // 3600)
        rng = np.random.default_rng(seed)
        winds = ["北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风"]
        skies = ["晴", "多云", "阴", "小雨", "雾"]
        return HefengWeatherNowOut(
            temperature=float(np.clip(rng.normal(20, 8), -20, 42)),
            wind_speed_mps=float(np.clip(rng.normal(2.5, 1.2), 0, 15)),
            wind_direction=rng.choice(winds).item(),
            weather_text=rng.choice(skies).item(),
        )

    params = {"location": f"{lon},{lat}", "key": settings.HEFENG_API_KEY}
    weather_url = f"{settings.effective_hefeng_v7_base}/weather/now"
    weather_resp = requests.get(weather_url, params=params, timeout=8)
    _hefeng_raise_http(weather_resp, "weather/now")
    weather_json = weather_resp.json()
    if str(weather_json.get("code")) != "200":
        raise HTTPException(
            status_code=502,
            detail=f"weather/now 业务码 {weather_json.get('code')}。{_HEFENG_HOST_HINT}",
        )

    wn = weather_json.get("now") or {}
    return HefengWeatherNowOut(
        temperature=float(wn.get("temp")) if wn.get("temp") not in (None, "") else None,
        wind_speed_mps=_wind_kmh_to_mps(wn.get("windSpeed")),
        wind_direction=wn.get("windDir"),
        weather_text=wn.get("text"),
    )


@router.get("/weather-7d", response_model=List[HefengWeather7dDayOut])
def weather_7d_by_coord(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    current_user: User = Depends(get_current_user),
):
    """按经纬度拉取和风天气 7 日预报（daily）。"""
    if not _hefeng_key_configured():
        rng = np.random.default_rng(int(abs(lat * 1000) + abs(lon * 1000)))
        out: List[HefengWeather7dDayOut] = []
        base = datetime.utcnow().date()
        for i in range(7):
            d = base + timedelta(days=i)
            tmax = float(np.clip(18 + 10 * np.sin(i / 2.1) + rng.normal(0, 2), -10, 42))
            tmin = float(np.clip(tmax - rng.uniform(4, 12), -18, 40))
            out.append(
                HefengWeather7dDayOut(
                    date=d.isoformat(),
                    temp_max=tmax,
                    temp_min=tmin,
                    precipitation_mm=float(np.clip(rng.exponential(0.8), 0, 80)),
                    weather_text=rng.choice(["晴", "多云", "阴", "小雨"]).item(),
                )
            )
        return out

    params = {"location": f"{lon},{lat}", "key": settings.HEFENG_API_KEY}
    url = f"{settings.effective_hefeng_v7_base}/weather/7d"
    resp = requests.get(url, params=params, timeout=10)
    _hefeng_raise_http(resp, "weather/7d")
    data = resp.json()
    if str(data.get("code")) != "200":
        raise HTTPException(
            status_code=502,
            detail=f"weather/7d 业务码 {data.get('code')}。{_HEFENG_HOST_HINT}",
        )

    daily = data.get("daily") or []
    result: List[HefengWeather7dDayOut] = []
    for item in daily:
        tmax = item.get("tempMax")
        tmin = item.get("tempMin")
        pr = item.get("precip")
        result.append(
            HefengWeather7dDayOut(
                date=str(item.get("fxDate") or ""),
                temp_max=float(tmax) if tmax not in (None, "") else None,
                temp_min=float(tmin) if tmin not in (None, "") else None,
                precipitation_mm=float(pr) if pr not in (None, "") else None,
                weather_text=item.get("textDay"),
            )
        )
    return result

