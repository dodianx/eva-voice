"""账号 JWT：签发与校验。

开发期流程：客户端拿 user_id 调 POST /auth/token 换 JWT（正式版应在此处
校验密码/短信验证码后再签发），之后用 ?token=<JWT> 连接 /ws/call。
APP_TOKEN（dev-token）保留为本地联调后门，生产环境请在 .env 里留空禁用。
"""
import time

import jwt

ALGO = "HS256"
TOKEN_TTL_SECONDS = 7 * 24 * 3600  # 7 天


def issue_token(user_id: str, secret: str) -> str:
    now = int(time.time())
    payload = {"sub": user_id, "iat": now, "exp": now + TOKEN_TTL_SECONDS}
    return jwt.encode(payload, secret, algorithm=ALGO)


def verify_token(token: str, secret: str, dev_token: str) -> str | None:
    """返回 user_id；校验失败返回 None。dev_token 命中时返回 'dev'。"""
    if dev_token and token == dev_token:
        return "dev"
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGO])
        return payload.get("sub")
    except jwt.PyJWTError:
        return None
