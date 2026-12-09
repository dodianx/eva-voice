"""CosyVoice 语音合成客户端（级联模式的嗓子）。

2026-12-09 沙箱实测：POST /api/v1/services/audio/tts/SpeechSynthesizer
model=cosyvoice-v2、format=pcm、sample_rate=24000 时返回一段临时 URL，
下载即为裸 PCM（24kHz/16bit/单声道），正好是手机端播放格式，可直接转发。
克隆音色 eva（夏茉授权）为默认角色音色，见 characters.py。
同步 requests 放线程里执行，不阻塞事件循环。
"""
import asyncio
import logging
import time

import requests

log = logging.getLogger("tts")

TTS_URL = "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"


class CosyVoiceTts:
    def __init__(self, api_key: str, model: str = "cosyvoice-v2", rate: float = 1.4):
        self.api_key = api_key
        self.model = model
        self.rate = rate
        self.session = requests.Session()  # 连接复用，省去每次 TLS 握手

    def _synthesize_sync(self, text: str, voice_id: str) -> bytes:
        # 两级重试（2026-12-10 沙箱实测：音频文件下载偶发 HTTP 错误，
        # 整轮回复会因此失败）：合成 POST 最多 2 次；拿到临时 URL 后
        # 递增等待下载（同一 URL 重下不重复计费）。
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = self.session.post(
                    TTS_URL,
                    json={"model": self.model,
                          "input": {"text": text, "voice": voice_id,
                                    "format": "pcm", "sample_rate": 24000,
                                    "rate": self.rate}},
                    headers={"Authorization": f"Bearer {self.api_key}",
                             "Content-Type": "application/json"},
                    timeout=60,
                )
                if resp.status_code >= 400:
                    # 带上响应体再抛：光看状态码定位不了问题（实测 400 是文本问题）
                    raise RuntimeError(
                        f"TTS HTTP {resp.status_code}: {resp.text[:200]}")
                url = resp.json().get("output", {}).get("audio", {}).get("url")
                if not url:
                    raise RuntimeError(f"TTS no audio url: {resp.text[:200]}")
                # 结果文件偶发"刚生成还没就绪"：立即下载会 404，
                # 递增等待重试（实测数秒内就绪），别一次失败就整轮报废。
                for dl, wait in enumerate((0, 1, 2, 4, 6, 8)):
                    if wait:
                        time.sleep(wait)
                    try:
                        audio = requests.get(url, timeout=60)
                        audio.raise_for_status()
                        return audio.content
                    except requests.RequestException as exc:
                        last_exc = exc
                raise last_exc  # type: ignore[misc]
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                # 4xx（除 429）是请求本身的问题，重发一模一样还会失败，直接抛
                if (isinstance(exc, RuntimeError)
                        and str(exc).startswith("TTS HTTP 4")
                        and "429" not in str(exc)):
                    raise
                if attempt < 1:
                    log.warning("TTS synth failed (%s), retrying", exc)
                    time.sleep(1.0)
        raise last_exc  # type: ignore[misc]

    async def synthesize(self, text: str, voice_id: str) -> bytes:
        return await asyncio.to_thread(self._synthesize_sync, text, voice_id)
