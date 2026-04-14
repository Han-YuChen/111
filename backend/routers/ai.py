from typing import List
import json
import re

import requests
from fastapi import APIRouter, Depends, HTTPException

from ..auth import get_current_user
from ..config import settings
from ..models import User
from ..schemas import (
    AIChatRequest,
    AIChatResponse,
    AIExplainRequest,
    AIExplainResponse,
    AIForecastRequest,
    AIForecastResponse,
    AISourceConclusionRequest,
    AISourceConclusionResponse,
)

router = APIRouter(prefix="/ai", tags=["ai"])


def _call_tongyi_chat(
    messages: list[dict],
    temperature: float = 0.3,
    timeout: int = 15,
    max_tokens: int = 420,
    force_json: bool = False,
) -> str:
    payload = {
        "model": settings.TONGYI_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max(64, int(max_tokens)),
    }
    if force_json:
        payload["response_format"] = {"type": "json_object"}

    try:
        resp = requests.post(
            f"{settings.TONGYI_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {settings.TONGYI_API_KEY}", "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
    except requests.exceptions.Timeout:
        raise HTTPException(status_code=502, detail=f"大模型请求超时（>{timeout}s）")
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=502, detail=f"大模型网络错误: {str(e)[:160]}")
    if resp.status_code != 200:
        body = (resp.text or "").strip().replace("\n", " ")
        raise HTTPException(status_code=502, detail=f"大模型请求失败: HTTP {resp.status_code} {body[:220]}")
    data = resp.json()
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    if not content.strip():
        raise HTTPException(status_code=502, detail="大模型返回内容为空")
    return content.strip()


def _fallback_explain(req: AIExplainRequest) -> AIExplainResponse:
    diagnosis = (
        f"当前 AQI 为 {req.current_aqi:.0f}，首要污染物为 {req.primary_pollutant}。"
        f"结合气象概况（{req.meteo_summary}），可能与不利扩散条件、交通/工业排放叠加有关。"
    )
    summary_for_public = "空气质量较差，建议减少户外剧烈运动，敏感人群做好防护。"
    suggestions: List[str] = [
        "出行尽量避开高峰时段与主干道，佩戴口罩。",
        "室内可使用空气净化器并减少开窗时间。",
        "如有咳嗽/哮喘等不适，及时就医。",
    ]
    return AIExplainResponse(diagnosis=diagnosis, summary_for_public=summary_for_public, suggestions=suggestions)


def _fallback_chat(req: AIChatRequest) -> AIChatResponse:
    q = req.question.strip()
    snap = req.snapshot.strip() or "当前环境数据暂无"
    lower_q = q.lower()

    if "散步" in q or "跑步" in q or "户外" in q:
        ans = (
            f"基于当前快照（{snap}），如果 AQI 偏高或首要污染物为颗粒物，建议缩短户外时长、"
            "避开车流高峰，并佩戴口罩；若体感无明显不适，可进行低强度短时活动。"
        )
    elif "钓鱼" in q:
        ans = (
            f"基于当前快照（{snap}），若风速较小且无明显降水，出行钓鱼可行；"
            "但若 AQI 偏高，建议佩戴口罩并减少久坐暴露时间。"
        )
    elif "开窗" in q or "通风" in q:
        ans = (
            f"基于当前快照（{snap}），建议采用短时多次通风策略，避开早晚污染高峰时段开窗。"
        )
    elif "口罩" in q or "防护" in q:
        ans = (
            f"基于当前快照（{snap}），若 AQI 超过中度污染区间，建议佩戴防护口罩并减少高强度户外活动。"
        )
    elif "suitable" in lower_q or "outdoor" in lower_q:
        ans = (
            f"Based on current snapshot ({snap}), outdoor activity is possible at low intensity, "
            "but reduce duration and use mask protection when AQI is elevated."
        )
    else:
        ans = (
            f"基于当前快照（{snap}），建议你优先关注 AQI 与首要污染物变化，"
            "并结合温湿度与风速调整户外活动强度。"
        )
    return AIChatResponse(answer=ans)


def _extract_json_block(text: str) -> str:
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    return text


def _try_parse_json_loose(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty content")

    candidates = []
    candidates.append(raw)
    candidates.append(_extract_json_block(raw))

    # 去掉 markdown 代码块围栏
    cleaned = raw.replace("```json", "").replace("```", "").strip()
    candidates.append(cleaned)
    candidates.append(_extract_json_block(cleaned))

    # 移除尾逗号、非法 NaN/Infinity
    for c in list(candidates):
        t = re.sub(r",\s*([}\]])", r"\1", c)
        t = re.sub(r"\bNaN\b|\bInfinity\b|-Infinity", "null", t)
        candidates.append(t)
        candidates.append(_extract_json_block(t))

    last_err = None
    for c in candidates:
        try:
            v = json.loads(c)
            if isinstance(v, dict):
                return v
        except Exception as e:
            last_err = e
            continue
    raise last_err or ValueError("json parse failed")


def _parse_points_table(text: str) -> list[dict]:
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    out: list[dict] = []
    for line in lines:
        # 兼容前缀序号：1. 2026-...|80|50|70
        line = re.sub(r"^\d+\.\s*", "", line)
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 4:
            continue
        ts, aqi_s, pm25_s, pm10_s = parts[0], parts[1], parts[2], parts[3]
        try:
            aqi = float(aqi_s)
            pm25 = float(pm25_s)
            pm10 = float(pm10_s)
        except Exception:
            continue
        out.append(
            {
                "timestamp": ts,
                "aqi_pred": max(0.0, min(350.0, aqi)),
                "pm25_pred": max(0.0, min(500.0, pm25)),
                "pm10_pred": max(0.0, min(500.0, pm10)),
            }
        )
    return out


@router.post("/explain", response_model=AIExplainResponse)
def ai_explain(
    req: AIExplainRequest,
    current_user: User = Depends(get_current_user),
):
    # 若未配置 key，则走规则化兜底（保证演示可用）
    if not settings.TONGYI_API_KEY or settings.TONGYI_API_KEY.startswith("YOUR_"):
        return _fallback_explain(req)

    prompt = f"""你是环保领域的空气质量分析助手，请用中文输出：
1) 污染成因诊断（专业但不堆术语）
2) 面向公众的一句话总结
3) 3-6 条可执行建议（短句）

城市编码: {req.city_id}
当前AQI: {req.current_aqi}
首要污染物: {req.primary_pollutant}
气象概况: {req.meteo_summary}
"""

    try:
        content = _call_tongyi_chat(
            messages=[
                {"role": "system", "content": "你是严谨、简洁的空气质量分析助手。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            timeout=12,
            max_tokens=420,
        )
        # 简单切分：第一段诊断，第二段总结，其余为建议
        lines = [x.strip() for x in content.splitlines() if x.strip()]
        diagnosis = lines[0] if lines else _fallback_explain(req).diagnosis
        summary = lines[1] if len(lines) > 1 else _fallback_explain(req).summary_for_public
        suggestions = [x.lstrip("-•0123456789.、 ").strip() for x in lines[2:]] or _fallback_explain(req).suggestions
        suggestions = [s for s in suggestions if s][:8]
        return AIExplainResponse(diagnosis=diagnosis, summary_for_public=summary, suggestions=suggestions)
    except Exception:
        return _fallback_explain(req)


@router.post("/chat", response_model=AIChatResponse)
def ai_chat(
    req: AIChatRequest,
    current_user: User = Depends(get_current_user),
):
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="问题不能为空")

    # 未配置 key 时返回规则化兜底答案，保证页面可用
    if not settings.TONGYI_API_KEY or settings.TONGYI_API_KEY.startswith("YOUR_"):
        return _fallback_chat(req)

    try:
        content = _call_tongyi_chat(
            messages=[
                {"role": "system", "content": "你是空气质量与天气问答助手。回答简洁、可执行，中文输出。"},
                {"role": "user", "content": f"实时快照：{req.snapshot}\n用户问题：{req.question}"},
            ],
            temperature=0.2,
            timeout=10,
            max_tokens=300,
        )
        return AIChatResponse(answer=content)
    except Exception:
        return _fallback_chat(req)


@router.post("/source-conclusion", response_model=AISourceConclusionResponse)
def ai_source_conclusion(
    req: AISourceConclusionRequest,
    current_user: User = Depends(get_current_user),
):
    """
    污染溯源结论生成（长文本版本）。
    用于前端“溯源路径”页面生成更详细的报告式结论。
    """
    city_label = (req.city_label or "").strip() or "目标城市"
    days = int(req.days or 3)
    points = req.path_points or []

    # 未配置 key 时用规则化兜底，保证可演示
    if not settings.TONGYI_API_KEY or settings.TONGYI_API_KEY.startswith("YOUR_"):
        top = None
        try:
            top = sorted([p for p in points if isinstance(p, dict)], key=lambda x: float(x.get("contrib") or 0), reverse=True)[0]
        except Exception:
            top = None
        name = (top or {}).get("name") or "主要通道"
        contrib = (top or {}).get("contrib") or "--"
        dist = (top or {}).get("dist") or "--"
        txt = (
            f"{city_label}近{days}天溯源判定（规则化兜底）：首要来源为“{name}”（贡献约{contrib}%、路径约{dist}km）。"
            f"建议对高贡献通道开展联防联控，并结合本地交通、施工与生活源开展精细化治理；"
            f"同时结合风场与边界层高度变化，滚动更新溯源结论。"
        )
        return AISourceConclusionResponse(conclusion=txt)

    prompt = {
        "task": "生成污染溯源结论（报告体）",
        "requirements": [
            "中文输出，字数尽量多一些（建议 500-900 字），但不要堆砌空话",
            "分段清晰，建议用小标题（例如：总体判断/关键通道/证据链与不确定性/管控建议/后续监测与复核）",
            "必须结合输入的来源通道列表（name/dist/contrib）进行针对性分析",
            "给出 5-8 条可执行建议，尽量具体到‘通道/时段/部门协同/监测手段’",
            "如果信息不足，明确说明不确定性与需要补充的数据",
        ],
        "input": {
            "city": city_label,
            "window_days": days,
            "paths": points,
        },
    }

    try:
        content = _call_tongyi_chat(
            messages=[
                {"role": "system", "content": "你是环保部门的空气污染溯源分析专家，擅长把技术结论写成可执行的报告。"},
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            temperature=0.35,
            timeout=15,
            max_tokens=900,
        )
        return AISourceConclusionResponse(conclusion=content.strip())
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"溯源结论生成失败: {str(e)[:120]}")


@router.post("/forecast", response_model=AIForecastResponse)
def ai_forecast(
    req: AIForecastRequest,
    current_user: User = Depends(get_current_user),
):
    if not settings.TONGYI_API_KEY or settings.TONGYI_API_KEY.startswith("YOUR_"):
        raise HTTPException(status_code=400, detail="后端未配置可用的大模型 API Key")

    latest = (req.history or [])[-12:]
    point_prompt = {
        "city_id": req.city_id,
        "horizon_hours": req.horizon_hours,
        "latest_history": latest,
        "task": "只预测未来24小时AQI、PM2.5、PM10。每小时1个点。",
        "output_rule": "严格输出24行，每行格式为 timestamp|aqi|pm25|pm10，不要标题，不要解释，不要markdown。",
        "example_line": "2026-04-01T16:00:00+08:00|86|52|78",
        "constraints": "aqi范围0-350，pm范围0-500。",
    }
    analysis_prompt = {
        "city_id": req.city_id,
        "task": "基于预测点给出简短解读",
        "format": {
            "summary": "string",
            "risk_periods": ["string"],
            "dominant_pollutants": ["string"],
            "actions": ["string"],
            "analysis": {
                "avg_aqi": 0,
                "peak_aqi": 0,
                "peak_time": "ISO8601",
                "trend": "上升/下降/波动",
                "confidence": 0,
            },
        },
        "constraints": "只输出JSON，不要markdown，不要解释。简短。",
    }

    try:
        point_content = _call_tongyi_chat(
            messages=[
                {"role": "system", "content": "你是空气质量预测助手。严格按用户指定的逐行表格格式输出。"},
                {"role": "user", "content": json.dumps(point_prompt, ensure_ascii=False)},
            ],
            temperature=0.15,
            timeout=20,
            max_tokens=1100,
            force_json=False,
        )
        points = _parse_points_table(point_content)
        if len(points) < 12:
            raise ValueError("AI points empty")
        points = points[:24]

        # 第二段仅做解读，减少单次输出长度，降低 JSON 截断概率
        analysis_content = ""
        try:
            analysis_content = _call_tongyi_chat(
                messages=[
                    {"role": "system", "content": "你是空气质量分析助手。只输出合法JSON。"},
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                **analysis_prompt,
                                "points": points[:24],
                            },
                            ensure_ascii=False,
                        ),
                    },
                ],
                temperature=0.15,
                timeout=10,
                max_tokens=700,
                force_json=True,
            )
        except Exception:
            analysis_content = ""
        try:
            parsed_analysis = _try_parse_json_loose(analysis_content)
        except Exception:
            parsed_analysis = {}

        return AIForecastResponse(
            points=points,
            summary=str(parsed_analysis.get("summary") or "AI已完成预测"),
            risk_periods=[str(x) for x in (parsed_analysis.get("risk_periods") or []) if str(x).strip()],
            dominant_pollutants=[str(x) for x in (parsed_analysis.get("dominant_pollutants") or []) if str(x).strip()],
            actions=[str(x) for x in (parsed_analysis.get("actions") or []) if str(x).strip()],
            analysis=parsed_analysis.get("analysis") or {},
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"AI预测失败: {str(e)[:120]}")

