from pathlib import Path
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR / "backend" / ".env")


class Settings:
    """
    轻量版配置类：避免依赖 pydantic-settings，直接从环境变量读取即可。
    比赛/本地环境足够使用。
    """

    # 基础
    PROJECT_NAME: str = "城市空气质量时空分析与预测智能决策平台"
    API_V1_PREFIX: str = "/api/v1"
    ENV: str = os.getenv("APP_ENV", "local")

    # 安全与 JWT
    SECRET_KEY: str = os.getenv("SECRET_KEY", "change_this_in_production")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 8))
    ALGORITHM: str = "HS256"

    # 数据库（默认使用 SQLite，本地比赛足够）
    BASE_DIR: Path = BASE_DIR
    SQLITE_DB_PATH: Path = BASE_DIR / "data" / "app.db"
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")

    # 和风天气（2026 起须使用控制台「API Host」专属域名，共享 devapi/geoapi 会 403 Invalid Host）
    HEFENG_API_KEY: str = os.getenv("HEFENG_API_KEY", "YOUR_HEFENG_API_KEY")
    # 是否允许在未配置 Key/未开通产品时使用离线演示兜底（1=允许，0=严格实时）
    HEFENG_ALLOW_DEMO_FALLBACK: bool = os.getenv("HEFENG_ALLOW_DEMO_FALLBACK", "1").strip() not in ("0", "false", "False")
    # 仅域名，无协议，例如 abc1234xyz.def.qweatherapi.com；设置后自动拼出 v7/v2 路径
    HEFENG_API_HOST: str = os.getenv("HEFENG_API_HOST", "").strip()
    HEFENG_BASE_URL: str = os.getenv("HEFENG_BASE_URL", "https://devapi.qweather.com/v7")
    HEFENG_GEO_BASE_URL: str = os.getenv("HEFENG_GEO_BASE_URL", "https://geoapi.qweather.com/v2")
    # 后端定时采集（真实曲线积累）
    AQI_INGEST_ENABLED: bool = os.getenv("AQI_INGEST_ENABLED", "1").strip() not in ("0", "false", "False")
    AQI_INGEST_INTERVAL_SEC: int = int(os.getenv("AQI_INGEST_INTERVAL_SEC", "300"))  # 默认 5 分钟
    # 采集目标（格式示例，多个用 ; 分隔）：
    # adcode_110000,39.90,116.40,北京;adcode_310000,31.23,121.47,上海
    AQI_INGEST_TARGETS: str = os.getenv("AQI_INGEST_TARGETS", "adcode_110000,39.90,116.40,北京")

    @property
    def effective_hefeng_v7_base(self) -> str:
        h = self.HEFENG_API_HOST.replace("https://", "").replace("http://", "").strip().rstrip("/")
        if h:
            return f"https://{h}/v7"
        return self.HEFENG_BASE_URL

    @property
    def effective_hefeng_geo_v2_base(self) -> str:
        h = self.HEFENG_API_HOST.replace("https://", "").replace("http://", "").strip().rstrip("/")
        if h:
            return f"https://{h}/v2"
        return self.HEFENG_GEO_BASE_URL

    # 通义千问（可使用 DashScope 或阿里云端点）
    TONGYI_API_KEY: str = os.getenv("TONGYI_API_KEY", "YOUR_TONGYI_API_KEY")
    TONGYI_BASE_URL: str = os.getenv("TONGYI_BASE_URL", "https://api.silra.cn/v1")
    TONGYI_MODEL: str = os.getenv("TONGYI_MODEL", "qwen3.5-plus")

    @property
    def effective_database_url(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        # 默认 SQLite
        self.SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.SQLITE_DB_PATH.as_posix()}"


settings = Settings()

