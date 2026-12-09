"""GLM-Realtime WebSocket 客户端（仅服务端使用，API Key 不下发给手机）。

事件名与字段依据智谱官方 AsyncAPI 文档（docs.bigmodel.cn/asyncapi/asyncapi.json）。

2026-12-09 真实联调结论（已用真实 Key 验证）：
- 输入必须用 input_audio_format="wav"，且每个 append 包要把约 100ms 的 PCM
  包成一个独立的小 WAV 再 base64（官方 server_vad 样例的做法）。直接发裸
  pcm16 时 VAD 只报 speech_started、从不 speech_stopped/committed，轮次不
  关闭，模型只会回「您还在吗」这类兜底话术。
- beta_fields 必须带 tts_source="e2e"，否则没有用户转写。
- 工具参数的每个属性必须带 description，否则服务端 422 model_query_error。
- set_emotion 调用后不需要回传 function_call_output，回复会自行完成。
"""
import asyncio
import base64
import io
import json
import time
import uuid
import wave
from typing import AsyncIterator

from websockets.asyncio.client import connect

from .characters import EMOTIONS

SET_EMOTION_TOOL = {
    "type": "function",
    "name": "set_emotion",
    "description": "设置数字人当前的表情/情绪。每次回答前必须先调用一次，再开始说话；没有这次调用，回答不完整。",
    "parameters": {
        "type": "object",
        "properties": {"emotion": {"type": "string", "description": "要设置的情绪",
                                   "enum": EMOTIONS}},
        "required": ["emotion"],
    },
}

PACKET_MS = 100  # 每包 100ms（官方样例推荐）


class GlmRealtimeClient:
    def __init__(self, url: str, api_key: str, model: str, input_sample_rate: int = 16000):
        self.url, self.api_key, self.model = url, api_key, model
        self.input_sample_rate = input_sample_rate
        self._packet_bytes = int(input_sample_rate * 2 * PACKET_MS / 1000)  # 16bit 单声道
        self._buf = bytearray()
        self._ws = None
        self._flush_task: asyncio.Task | None = None
        self._last_append = 0.0

    async def connect(self, instructions: str, voice: str) -> None:
        self._ws = await connect(
            self.url,
            additional_headers={"Authorization": f"Bearer {self.api_key}"},
            max_size=None,
            ping_interval=20,
            open_timeout=30,
            proxy=True,
        )
        await self._send({
            "type": "session.update",
            "session": {
                "model": self.model,
                "input_audio_format": "wav",            # 见文件头联调结论
                "output_audio_format": "pcm",          # 固定：24kHz / 单声道 / 16bit
                "instructions": instructions,
                "voice": voice,
                "modalities": ["text", "audio"],
                "turn_detection": {"type": "server_vad"},   # 服务端 VAD，打断由服务端判定
                "input_audio_noise_reduction": {"type": "near_field"},
                "tools": [SET_EMOTION_TOOL],
                "beta_fields": {"chat_mode": "audio", "tts_source": "e2e",
                                "auto_search": False},
            },
        })
        self._flush_task = asyncio.create_task(self._flusher())

    async def _flusher(self) -> None:
        # 不足 100ms 的尾巴（比如一句话说完）也要及时送出，不能一直攒着
        while True:
            await asyncio.sleep(0.05)
            if self._buf and time.monotonic() - self._last_append > PACKET_MS / 1000:
                await self.flush_audio()

    async def _send(self, event: dict) -> None:
        event.setdefault("event_id", uuid.uuid4().hex)
        event.setdefault("client_timestamp", int(time.time() * 1000))
        await self._ws.send(json.dumps(event, ensure_ascii=False))

    def _wrap_wav(self, pcm: bytes) -> str:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(self.input_sample_rate)
            out.writeframes(pcm)
        return base64.b64encode(buf.getvalue()).decode()

    async def _append_packet(self, packet: bytes) -> None:
        self._last_append = time.monotonic()
        await self._send({"type": "input_audio_buffer.append",
                          "audio": self._wrap_wav(packet)})

    async def send_audio(self, pcm: bytes) -> None:
        # 手机帧长不固定，先攒够 100ms 再包成小 WAV 发出
        if not self._buf:
            self._last_append = time.monotonic()
        self._buf.extend(pcm)
        while len(self._buf) >= self._packet_bytes:
            packet = bytes(self._buf[:self._packet_bytes])
            del self._buf[:self._packet_bytes]
            await self._append_packet(packet)

    async def flush_audio(self) -> None:
        if self._buf:
            packet = bytes(self._buf)
            self._buf.clear()
            await self._append_packet(packet)

    async def cancel_response(self) -> None:
        await self._send({"type": "response.cancel"})

    async def events(self) -> AsyncIterator[dict]:
        async for raw in self._ws:
            yield json.loads(raw)

    async def close(self) -> None:
        if self._flush_task is not None:
            self._flush_task.cancel()
        if self._ws is not None:
            await self._ws.close()
