"""CosyVoice 语音合成客户端（级联模式的嗓子）。

2026-12-09 沙箱实测：POST /api/v1/services/audio/tts/SpeechSynthesizer
model=cosyvoice-v2、format=pcm、sample_rate=24000 时返回一段临时 URL，
下载即为裸 PCM（24kHz/16bit/单声道），正好是手机端播放格式，可直接转发。
克隆音色 eva（夏茉授权）为默认角色音色，见 characters.py。
同步 requests 放线程里执行，不阻塞事件循环。
"""
import asyncio
import logging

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
        resp.raise_for_status()
        url = resp.json().get("output", {}).get("audio", {}).get("url")
        if not url:
            raise RuntimeError(f"TTS no audio url: {resp.text[:200]}")
        audio = requests.get(url, timeout=60)
        audio.raise_for_status()
        return audio.content

    async def synthesize(self, text: str, voice_id: str) -> bytes:
        return await asyncio.to_thread(self._synthesize_sync, text, voice_id)
