import datetime as dt
from typing import Optional

from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    Boolean,
    Float,
    JSON,
    ForeignKey,
)
from sqlalchemy.orm import relationship

from .database import Base


class UserRole:
    """简单的 3 级角色定义。"""

    ADMIN = "admin"  # 管理员：可管理用户、查看全量数据、审计
    STAFF = "staff"  # 工作人员：可查看全量环境数据、部分管理操作
    PUBLIC = "public"  # 普通公众：仅可查看脱敏数据与公开信息


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    # 使用 MD5+盐的摘要字符串（实际存储为 hex），这里不直接存明文
    password_hash = Column(String(128), nullable=False)
    role = Column(String(20), default=UserRole.PUBLIC, index=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=dt.datetime.utcnow)

    logs = relationship("OperationLog", back_populates="user")


class OperationLog(Base):
    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    username = Column(String(50), nullable=True)
    role = Column(String(20), nullable=True)

    method = Column(String(10))
    path = Column(String(255))
    status_code = Column(Integer)
    client_ip = Column(String(64), nullable=True)
    detail = Column(String(500), nullable=True)

    created_at = Column(DateTime, default=dt.datetime.utcnow, index=True)

    user = relationship("User", back_populates="logs")


class EnvData(Base):
    """
    环境与气象数据缓存表（用于展示、分析和预测特征构建）。
    用 city_id + timestamp 做索引，value 存 JSON。
    """

    __tablename__ = "env_data"

    id = Column(Integer, primary_key=True, index=True)
    city_id = Column(String(50), index=True)
    city_name = Column(String(50), nullable=True)

    # 观测时间（标准 UTC 或本地时间，可配置）
    timestamp = Column(DateTime, index=True)

    # 主要空气质量指标
    aqi = Column(Float, nullable=True)
    pm25 = Column(Float, nullable=True)
    pm10 = Column(Float, nullable=True)
    no2 = Column(Float, nullable=True)
    so2 = Column(Float, nullable=True)
    o3 = Column(Float, nullable=True)
    co = Column(Float, nullable=True)
    primary_pollutant = Column(String(50), nullable=True)

    # 气象指标
    temperature = Column(Float, nullable=True)
    humidity = Column(Float, nullable=True)
    wind_speed = Column(Float, nullable=True)
    wind_direction = Column(String(10), nullable=True)
    pressure = Column(Float, nullable=True)
    weather_text = Column(String(50), nullable=True)

    # 其他辅助字段（POI、风场、标记字段等）
    extra = Column(JSON, nullable=True)

    created_at = Column(DateTime, default=dt.datetime.utcnow)


class HealthProfile(Base):
    """
    用户健康偏好/敏感人群标签，用于个性化健康建议。
    """

    __tablename__ = "health_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # 逗号分隔标签：elderly,child,asthma,outdoor_sport 等
    risk_tags = Column(String(255), nullable=True)
    note = Column(String(255), nullable=True)

