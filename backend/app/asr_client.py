"""阿里云 Paraformer 实时语音识别客户端（级联模式的耳朵）。

协议（2026-12-09 沙箱实测通过）：wss://dashscope.aliyuncs.com/api-ws/v1/inference/
- 先发 run-task（model=paraformer-realtime-v2, format=pcm, sample_rate=16000）
- 之后持续发二进制 PCM 帧；服务端回 result-generated 事件，
  payload.output.sentence.text 为当前句文本，sentence_end=true 表示一句说完
- 结束发 finish-task，等 task-finished
"""
import asyncio
import json
import logging
import uuid
from typing import AsyncIterator

from websockets.asyncio.client import connect

log = logging.getLogger("asr")

WS_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference/"


class ParaformerAsr:
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.task_id = uuid.uuid4().hex
        self._ws = None
        self._queue: asyncio.Queue = asyncio.Queue()
        self._recv_task: asyncio.Task | None = None

    async def connect(self) -> None:
        self._ws = await connect(
            WS_URL,
            additional_headers={"Authorization": f"Bearer {self.api_key}"},
            max_size=None, ping_interval=20, open_timeout=30,
        )
        await self._ws.send(json.dumps({
            "header": {"action": "run-task", "task_id": self.task_id,
                       "streaming": "duplex"},
            "payload": {"task_group": "audio", "task": "asr",
                        "function": "recognition",
                        "model": "paraformer-realtime-v2",
                        "parameters": {"format": "pcm", "sample_rate": 16000,
                                       "language_hints": ["zh"],
                                       "max_sentence_silence": 550},
                        "input": {}},
        }))
        self._recv_task = asyncio.create_task(self._receiver())

    async def _receiver(self) -> None:
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    continue
                ev = json.loads(raw)
                header = ev.get("header", {})
                event = header.get("event")
                if event == "result-generated":
                    sentence = ev.get("payload", {}).get("output", {}).get("sentence", {})
                    text = sentence.get("text", "")
                    if sentence.get("sentence_end"):
                        await self._queue.put({"type": "final", "text": text})
                    elif text:
                        await self._queue.put({"type": "partial", "text": text})
                elif event == "task-failed":
                    log.error("ASR task failed: %s", header.get("error_message"))
                    await self._queue.put({"type": "error",
                                           "text": header.get("error_message", "")})
                elif event == "task-finished":
                    await self._queue.put({"type": "closed"})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("ASR receiver died")
            await self._queue.put({"type": "closed"})

    async def send_audio(self, pcm: bytes) -> None:
        if self._ws is not None:
            await self._ws.send(pcm)

    async def events(self) -> AsyncIterator[dict]:
        while True:
            item = await self._queue.get()
            yield item
            if item["type"] == "closed":
                return

    async def close(self) -> None:
        try:
            if self._ws is not None:
                await self._ws.send(json.dumps({
                    "header": {"action": "finish-task", "task_id": self.task_id,
                               "streaming": "duplex"},
                    "payload": {"input": {}},
                }))
        except Exception:
            pass
        if self._recv_task is not None:
            self._recv_task.cancel()
        if self._ws is not None:
            await self._ws.close()
