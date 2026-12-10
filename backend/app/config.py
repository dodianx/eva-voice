import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv() -> None:
    """把同目录上层的 .env 读进环境变量（已存在的变量优先，不覆盖）。

    2026-12-09 Termux 实测教训：uvicorn 不带 --env-file 时没人加载 .env，
    GLM_API_KEY 为空会直接被智谱以 401 拒绝，表现为"App 连得上但没声音"。
    """
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


# 级联模式的文本对话模型走 OpenAI 兼容接口，可切换供应商：
# - 默认智谱 GLM-4-Flash（免费）：GLM_API_KEY + open.bigmodel.cn
# - 2026-12-11 用户决定换 DeepSeek：.env 里填了 DEEPSEEK_API_KEY 就自动
#   切到 api.deepseek.com / deepseek-chat（流式协议与智谱一致）。
# LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 三个变量可显式覆盖以上默认。
def _llm_base_url() -> str:
    if os.getenv("LLM_BASE_URL"):
        return os.environ["LLM_BASE_URL"]
    if os.getenv("DEEPSEEK_API_KEY"):
        return "https://api.deepseek.com/chat/completions"
    return "https://open.bigmodel.cn/api/paas/v4/chat/completions"


def _llm_api_key() -> str:
    return (os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
            or os.getenv("GLM_API_KEY", ""))


def _llm_model() -> str:
    if os.getenv("LLM_MODEL"):
        return os.environ["LLM_MODEL"]
    if os.getenv("DEEPSEEK_API_KEY"):
        return "deepseek-chat"
    return "glm-4-flash"


@dataclass(frozen=True)
class Settings:
    glm_api_key: str = field(default_factory=lambda: _env("GLM_API_KEY", ""))
    # 级联模式（ASR->文本模型->CosyVoice 克隆音色）用的百炼 Key 与开关
    dashscope_api_key: str = field(default_factory=lambda: _env("DASHSCOPE_API_KEY", ""))
    voice_pipeline: str = field(default_factory=lambda: _env("VOICE_PIPELINE", "realtime"))
    # 文本对话模型（级联模式）：供应商由 .env 决定，见上方 _llm_* 说明
    deepseek_api_key: str = field(default_factory=lambda: _env("DEEPSEEK_API_KEY", ""))
    llm_base_url: str = field(default_factory=_llm_base_url)
    llm_api_key: str = field(default_factory=_llm_api_key)
    llm_model: str = field(default_factory=_llm_model)
    tts_model: str = field(default_factory=lambda: _env("TTS_MODEL", "cosyvoice-v2"))
    # 合成语速 0.5~2.0：曾定 1.4，用户反馈倍速压得语调发平、听着机械；
    # 2026-12-10 逐档试听改到 1.15，真机又反馈讲话拖，最终定为 1.25
    # （自然与利落的折中）。.env TTS_RATE 可调，注意服务器 .env 里若写了
    # TTS_RATE 会覆盖此默认值。
    tts_rate: float = field(default_factory=lambda: float(_env("TTS_RATE", "1.25")))
    # 语速归一化：把每段合成的语速拉回本通话的参考线，治"时快时慢"。
    pace_normalize: bool = field(
        default_factory=lambda: _env("PACE_NORMALIZE", "1") not in ("0", "false", "no"))
    glm_ws_url: str = field(default_factory=lambda: _env(
        "GLM_WS_URL", "wss://open.bigmodel.cn/api/paas/v4/realtime"))
    glm_model: str = field(default_factory=lambda: _env("GLM_MODEL", "glm-realtime-flash"))
    glm_voice: str = field(default_factory=lambda: _env("GLM_VOICE", "tongtong"))
    # 手机端接入口令（开发用后门）。生产环境把 APP_TOKEN 留空，只走 JWT。
    app_token: str = field(default_factory=lambda: _env("APP_TOKEN", "dev-token"))
    # JWT 签名密钥（上线必须改成随机长串，并通过 .env 注入）
    jwt_secret: str = field(default_factory=lambda: _env("JWT_SECRET", "dev-secret-change-me"))
    # 分享版：主人 user_id 不需要邀请码；其他 ID 换票时必须带对 INVITE_CODE。
    # INVITE_CODE 留空 = 还没开启分享，非主人 ID 一律拒绝换票（防陌生人白嫖额度）。
    owner_user_id: str = field(default_factory=lambda: _env("OWNER_USER_ID", "u1"))
    invite_code: str = field(default_factory=lambda: _env("INVITE_CODE", ""))
    # 单个用户同时只允许 1 路通话（防滥用/控成本），全局上限防打爆
    max_sessions_per_user: int = 1
    max_sessions_total: int = 50
    # 长期记忆：未总结的旧对话攒够 memory_summary_every 轮（扣掉最近
    # memory_keep_recent 轮短期原文）就用 LLM 压缩进长期摘要，见 cascade_session。
    memory_summary_every: int = field(
        default_factory=lambda: int(_env("MEMORY_SUMMARY_EVERY", "24")))
    memory_keep_recent: int = field(
        default_factory=lambda: int(_env("MEMORY_KEEP_RECENT", "10")))

    # 音频格式：手机 -> 后端 PCM16 16kHz 单声道；GLM -> 手机 PCM16 24kHz 单声道（GLM 固定）
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000


settings = Settings()
