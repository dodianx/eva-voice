import logging
import time

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from .auth import issue_token, verify_token
from .cascade_session import CascadeSession
from .config import settings
from .session import CallSession

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("relay")

_active_users: set[str] = set()  # 正在通话的 user_id（限流：单用户单路）
_stats = {"calls_total": 0, "calls_failed": 0, "talk_seconds": 0.0}


async def health(request: Request):
    return JSONResponse({"ok": True, "active_calls": len(_active_users), **_stats})


async def auth_token(request: Request):
    """开发期换票口：正式版必须先校验账号凭证再调用 issue_token。

    TODO(正式版): 在这里校验密码/验证码，校验通过才签发。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    user_id = str(body.get("user_id") or "").strip()
    if not user_id:
        return JSONResponse({"detail": "user_id required"}, status_code=400)
    # 分享版门槛：主人免码；客人必须带对邀请码。服务器没配 INVITE_CODE
    # 时客人一律拒绝（宁可关门，不开无门槛的口子烧主人的 API 额度）。
    if user_id != settings.owner_user_id:
        code = str(body.get("invite_code") or "").strip()
        if not settings.invite_code or code != settings.invite_code:
            return JSONResponse({"detail": "邀请码不对或未填写"},
                                status_code=403)
    return JSONResponse({"token": issue_token(user_id, settings.jwt_secret),
                         "token_type": "Bearer"})


async def call(ws: WebSocket):
    token = ws.query_params.get("token", "")
    user_id = verify_token(token, settings.jwt_secret, settings.app_token)
    if user_id is None:
        await ws.close(code=4401)
        return
    if user_id in _active_users or len(_active_users) >= settings.max_sessions_total:
        await ws.close(code=4429)  # 已有通话在进行 / 全局已满
        return
    await ws.accept()
    _active_users.add(user_id)
    _stats["calls_total"] += 1
    started = time.monotonic()
    log.info("call start user=%s active=%d", user_id, len(_active_users))
    try:
        session_cls = CascadeSession if settings.voice_pipeline == "cascade" else CallSession
        await session_cls(ws, settings, auth_user_id="" if user_id == "dev" else user_id).run()
    except WebSocketDisconnect:
        pass
    except Exception:  # 不把内部细节发给手机
        _stats["calls_failed"] += 1
        log.exception("call failed user=%s", user_id)
        try:
            await ws.send_json({"type": "error", "message": "call failed"})
        except Exception:
            pass
    finally:
        dur = time.monotonic() - started
        _stats["talk_seconds"] += dur
        log.info("call end user=%s duration=%.1fs failed_total=%d",
                 user_id, dur, _stats["calls_failed"])
        _active_users.discard(user_id)
        try:
            await ws.close()
        except Exception:
            pass


app = Starlette(routes=[
    Route("/health", health),
    Route("/auth/token", auth_token, methods=["POST"]),
    WebSocketRoute("/ws/call", call),
])
