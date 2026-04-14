from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.staticfiles import StaticFiles
import asyncio
from datetime import datetime

from .config import settings
from .database import Base, engine, SessionLocal
from .logging_middleware import OperationLogMiddleware
from .routers import auth as auth_router
from .routers import aqi as aqi_router
from .routers import ai as ai_router
from .routers import admin as admin_router
from .models import EnvData
import swagger_ui_bundle


def _parse_ingest_targets(raw: str):
    out = []
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        seg = [x.strip() for x in part.split(",")]
        if len(seg) < 3:
            continue
        city_id = seg[0]
        try:
            lat = float(seg[1])
            lon = float(seg[2])
        except Exception:
            continue
        name = seg[3] if len(seg) >= 4 else None
        out.append({"city_id": city_id, "lat": lat, "lon": lon, "name": name})
    return out


async def _ingest_loop(app: FastAPI):
    # 延迟启动：等待应用启动完成
    await asyncio.sleep(1.0)
    targets = _parse_ingest_targets(settings.AQI_INGEST_TARGETS)
    interval = max(30, int(settings.AQI_INGEST_INTERVAL_SEC or 300))
    while True:
        if not settings.AQI_INGEST_ENABLED or not targets:
            await asyncio.sleep(interval)
            continue
        for t in targets:
            try:
                # 直接调用路由模块内的采集函数（无需鉴权）
                point = aqi_router._fetch_hefeng_air_now(str(t["city_id"]))
                # 若 point 无 AQI，则尝试栅格实时（airquality/v1）
                if point.aqi is None and point.pm25 is None and point.pm10 is None:
                    airq_json = aqi_router._fetch_hefeng_airquality_current(float(t["lat"]), float(t["lon"]))
                    # 天气按经纬度取
                    params = {"location": f'{float(t["lon"]):.2f},{float(t["lat"]):.2f}', "key": settings.HEFENG_API_KEY}
                    weather_url = f"{settings.effective_hefeng_v7_base}/weather/now"
                    import requests

                    weather_resp = requests.get(weather_url, params=params, timeout=8)
                    aqi_router._hefeng_raise_http(weather_resp, "weather/now")
                    weather_json = weather_resp.json()
                    point = aqi_router._map_airquality_current_to_point(city_id=str(t["city_id"]), airq_json=airq_json, weather_json=weather_json)

                # 入库
                db = SessionLocal()
                try:
                    env = EnvData(
                        city_id=point.city_id,
                        city_name=t.get("name") or point.city_name,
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
                        extra={"ingested_at": datetime.utcnow().isoformat()},
                    )
                    db.add(env)
                    db.commit()
                finally:
                    db.close()
            except Exception:
                # 忽略单点失败，继续采集下一个
                pass
        await asyncio.sleep(interval)


def create_app() -> FastAPI:
    # 创建数据库表
    Base.metadata.create_all(bind=engine)

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )
    # Swagger UI 兼容性：部分环境/版本对 OpenAPI 3.1 支持不完整，强制降为 3.0.x
    app.openapi_version = "3.0.2"

    # CORS（前端本地调试用）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 操作日志审计中间件
    app.add_middleware(OperationLogMiddleware)

    # 本地静态资源 Swagger UI（避免外网 CDN 导致 /docs 空白）
    app.mount("/_swagger", StaticFiles(directory=swagger_ui_bundle.swagger_ui_path), name="swagger-ui")

    @app.get("/docs", include_in_schema=False)
    async def custom_swagger_ui():
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title=f"{settings.PROJECT_NAME} - Swagger UI",
            swagger_js_url="/_swagger/swagger-ui-bundle.js",
            swagger_css_url="/_swagger/swagger-ui.css",
            swagger_favicon_url="/_swagger/favicon-32x32.png",
        )

    # 路由
    app.include_router(auth_router.router, prefix=settings.API_V1_PREFIX)
    app.include_router(aqi_router.router, prefix=settings.API_V1_PREFIX)
    app.include_router(ai_router.router, prefix=settings.API_V1_PREFIX)
    app.include_router(admin_router.router, prefix=settings.API_V1_PREFIX)

    @app.on_event("startup")
    async def _startup_tasks():
        # 后端常驻采集任务：用于积累真实历史曲线
        asyncio.create_task(_ingest_loop(app))

    @app.get("/")
    async def root():
        return {"message": "城市空气质量时空分析与预测智能决策平台 API 正在运行"}

    return app


app = create_app()

