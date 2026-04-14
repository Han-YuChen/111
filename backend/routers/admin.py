from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import require_role
from ..database import get_db
from ..models import OperationLog, User
from ..schemas import OperationLogOut

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/logs", response_model=List[OperationLogOut])
def list_operation_logs(
    hours: int = Query(24, ge=1, le=720, description="查询最近 N 小时审计日志"),
    limit: int = Query(200, ge=1, le=2000),
    username: Optional[str] = Query(None),
    path_prefix: Optional[str] = Query(None, description="按 path 前缀过滤，例如 /api/v1/aqi"),
    db: Session = Depends(get_db),
    _: User = Depends(require_role("admin")),
):
    since = datetime.utcnow() - timedelta(hours=hours)
    q = db.query(OperationLog).filter(OperationLog.created_at >= since)
    if username:
        q = q.filter(OperationLog.username == username)
    if path_prefix:
        q = q.filter(OperationLog.path.like(f"{path_prefix}%"))
    rows = q.order_by(OperationLog.created_at.desc()).limit(limit).all()
    return rows

