import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


@dataclass(frozen=True)
class Settings:
    glm_api_key: str = field(default_factory=lambda: _env("GLM_API_KEY", ""))
    glm_ws_url: str = field(default_factory=lambda: _env(
        "GLM_WS_URL", "wss://open.bigmodel.cn/api/paas/v4/realtime"))
    glm_model: str = field(default_factory=lambda: _env("GLM_MODEL", "glm-realtime-flash"))
    glm_voice: str = field(default_factory=lambda: _env("GLM_VOICE", "tongtong"))
    # 手机端接入口令（开发用后门）。生产环境把 APP_TOKEN 留空，只走 JWT。
    app_token: str = field(default_factory=lambda: _env("APP_TOKEN", "dev-token"))
    # JWT 签名密钥（上线必须改成随机长串，并通过 .env 注入）
    jwt_secret: str = field(default_factory=lambda: _env("JWT_SECRET", "dev-secret-change-me"))
    # 单个用户同时只允许 1 路通话（防滥用/控成本），全局上限防打爆
    max_sessions_per_user: int = 1
    max_sessions_total: int = 50

    # 音频格式：手机 -> 后端 PCM16 16kHz 单声道；GLM -> 手机 PCM16 24kHz 单声道（GLM 固定）
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000


settings = Settings()
