import time
from typing import Callable

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from .database import SessionLocal
from .models import OperationLog
from .config import settings
from jose import jwt
from jose.exceptions import JWTError


class OperationLogMiddleware(BaseHTTPMiddleware):
    """
    记录所有 API 调用的基础信息，用于操作审计。
    """

    async def dispatch(self, request: Request, call_next: Callable):
        start_time = time.time()

        # 尝试从 Authorization: Bearer <token> 解析用户信息（审计用，不做强制鉴权）
        try:
            auth = request.headers.get("authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1].strip()
                payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
                request.state.user_id = payload.get("user_id")
                request.state.username = payload.get("sub")
                request.state.role = payload.get("role")
        except JWTError:
            pass
        except Exception:
            pass

        response = await call_next(request)
        process_time = time.time() - start_time

        # 过滤掉 docs 和静态资源以减少噪音
        path = request.url.path
        if path.startswith("/docs") or path.startswith("/redoc") or path.startswith("/openapi.json"):
            return response

        try:
            db = SessionLocal()
            user_id = request.state.user_id if hasattr(request.state, "user_id") else None
            username = request.state.username if hasattr(request.state, "username") else None
            role = request.state.role if hasattr(request.state, "role") else None
            client_ip = request.client.host if request.client else None

            log = OperationLog(
                user_id=user_id,
                username=username,
                role=role,
                method=request.method,
                path=path,
                status_code=response.status_code,
                client_ip=client_ip,
                detail=f"耗时 {process_time:.3f}s",
            )
            db.add(log)
            db.commit()
        except Exception:
            # 审计失败不影响主流程
            pass
        finally:
            try:
                db.close()
            except Exception:
                pass

        return response

