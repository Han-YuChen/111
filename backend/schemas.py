from datetime import datetime
from typing import Optional, List, Literal

from pydantic import BaseModel, Field

from .models import UserRole


class UserBase(BaseModel):
    username: str = Field(..., max_length=50)


class UserCreate(UserBase):
    password: str = Field(..., min_length=6, max_length=50)
    role: Literal["admin", "staff", "public"] = UserRole.PUBLIC


class UserLogin(UserBase):
    password: str


class UserOut(UserBase):
    id: int
    role: str
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenPayload(BaseModel):
    sub: str
    user_id: int
    role: str


class EnvDataPoint(BaseModel):
    city_id: str
    city_name: Optional[str] = None
    timestamp: datetime
    aqi: Optional[float] = None
    pm25: Optional[float] = Field(None, alias="pm2_5")
    pm10: Optional[float] = None
    no2: Optional[float] = None
    so2: Optional[float] = None
    o3: Optional[float] = None
    co: Optional[float] = None
    primary_pollutant: Optional[str] = None
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_direction: Optional[str] = None
    pressure: Optional[float] = None
    weather_text: Optional[str] = None

    class Config:
        allow_population_by_field_name = True


class HefengWeatherNowOut(BaseModel):
    """经后端代理的和风天气「实时天气」（按经纬度），供前端覆盖展示。"""

    temperature: Optional[float] = None
    wind_speed_mps: Optional[float] = None
    wind_direction: Optional[str] = None
    weather_text: Optional[str] = None


class HefengWeather7dDayOut(BaseModel):
    date: str
    temp_max: Optional[float] = None
    temp_min: Optional[float] = None
    precipitation_mm: Optional[float] = None
    weather_text: Optional[str] = None


class CityResolveOut(BaseModel):
    """
    将前端地图点击的“城市名称”解析为和风天气 location 编码（city_id）。
    这里的 location_id 即后端现有 /aqi/realtime、/aqi/history 使用的 city_id。
    """

    location_id: str
    name: str
    adm1: Optional[str] = None
    adm2: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None


class EnvDataQuery(BaseModel):
    city_id: str
    start_time: datetime
    end_time: datetime


class ForecastRequest(BaseModel):
    city_id: str
    horizon_hours: int = Field(24, ge=1, le=72)


class ForecastPoint(BaseModel):
    timestamp: datetime
    aqi_pred: float
    pm25_pred: Optional[float] = None
    pm10_pred: Optional[float] = None


class ForecastResponse(BaseModel):
    city_id: str
    points: List[ForecastPoint]


class ScenarioConfig(BaseModel):
    city_id: str
    scenario_name: str
    traffic_reduction_ratio: float = Field(0.0, ge=0.0, le=1.0)
    industry_reduction_ratio: float = Field(0.0, ge=0.0, le=1.0)
    dust_control_ratio: float = Field(0.0, ge=0.0, le=1.0)


class ScenarioResultPoint(BaseModel):
    timestamp: datetime
    base_aqi: float
    scenario_aqi: float


class ScenarioResult(BaseModel):
    city_id: str
    scenario_name: str
    points: List[ScenarioResultPoint]


class AIExplainRequest(BaseModel):
    city_id: str
    current_aqi: float
    primary_pollutant: str
    meteo_summary: str


class AIExplainResponse(BaseModel):
    diagnosis: str
    summary_for_public: str
    suggestions: List[str]


class AIChatRequest(BaseModel):
    snapshot: str
    question: str


class AIChatResponse(BaseModel):
    answer: str


class AISourceConclusionRequest(BaseModel):
    city_label: str
    days: int = Field(3, ge=1, le=14)
    # 例如 [{"name":"本地生活源","dist":18,"contrib":31}, ...]
    path_points: List[dict] = []


class AISourceConclusionResponse(BaseModel):
    conclusion: str


class SourcePathPoint(BaseModel):
    name: str
    dist_km: float
    contrib_pct: float


class SourcePathResponse(BaseModel):
    city_id: str
    days: int
    generated_at: datetime
    points: List[SourcePathPoint]
    note: str = ""


class AIForecastPoint(BaseModel):
    timestamp: str
    aqi_pred: float
    pm25_pred: Optional[float] = None
    pm10_pred: Optional[float] = None


class AIForecastRequest(BaseModel):
    city_id: str
    history: List[dict]
    horizon_hours: int = Field(24, ge=1, le=48)


class AIForecastResponse(BaseModel):
    points: List[AIForecastPoint]
    summary: str
    risk_periods: List[str] = []
    dominant_pollutants: List[str] = []
    actions: List[str] = []
    analysis: dict = {}


class HealthProfileIn(BaseModel):
    risk_tags: Optional[str] = Field(
        None, description="例如: elderly,child,asthma,outdoor_sport"
    )
    note: Optional[str] = None


class HealthAdviceRequest(BaseModel):
    city_id: str
    horizon_hours: int = Field(24, ge=1, le=72)


class HealthAdviceResponse(BaseModel):
    risk_level: Literal["low", "medium", "high"]
    summary: str
    tips: List[str]


class OperationLogOut(BaseModel):
    id: int
    user_id: Optional[int] = None
    username: Optional[str] = None
    role: Optional[str] = None
    method: str
    path: str
    status_code: int
    client_ip: Optional[str] = None
    detail: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

