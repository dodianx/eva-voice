"""级联模式的一通电话：手机音频 -> Paraformer ASR -> GLM 文本模型
-> CosyVoice（克隆音色）-> 手机播放。

与 GLM-Realtime 直连模式（session.py）对手机端的协议完全一致
（上行 PCM16 16kHz、下行 PCM16 24kHz、同样的 JSON 事件），App 不用改。
代价：延迟高于直连（整句识别完才开始想、逐句合成）；收益：能用克隆音色。

打断：播放/思考期间 ASR 出现新的识别结果（说明用户开口了），
立刻取消当前回复并通知手机清缓冲。
"""
import asyncio
import json
import logging
import re

from starlette.websockets import WebSocket

from .asr_client import ParaformerAsr
from .characters import Character, get_character
from .config import Settings
from .llm_client import GlmChat
from .memory import memory_store
from .tts_client import CosyVoiceTts

log = logging.getLogger("cascade")

_SENTENCE_END = re.compile(r"[。！？!?；;\n]")
_NOISE = re.compile(r"[*#`>_\[\]()（）「」『』]")
CHUNK = 24000  # 下行每包 0.5 秒（24kHz/16bit）


def _clean(text: str) -> str:
    return _NOISE.sub("", text).strip()


class CascadeSession:
    def __init__(self, phone: WebSocket, settings: Settings, auth_user_id: str = ""):
        self.phone, self.cfg = phone, settings
        self.user_id = auth_user_id or "anonymous"
        self.character: Character | None = None
        self.asr: ParaformerAsr | None = None
        self.llm = GlmChat(settings.glm_api_key, settings.llm_model)
        self.tts = CosyVoiceTts(settings.dashscope_api_key, settings.tts_model)
        self.history: list[dict] = []
        self._state = ""
        self._reply_task: asyncio.Task | None = None
        self._speaking = False

    async def _state_to(self, state: str) -> None:
        if state != self._state:
            self._state = state
            await self.phone.send_json({"type": "state", "state": state})

    async def run(self) -> None:
        start = await asyncio.wait_for(self._wait_start(), timeout=10)
        self.character = get_character(start.get("character_id"))
        if self.user_id == "anonymous":
            self.user_id = start.get("user_id", "anonymous")
        self.history = await memory_store.load_history(self.user_id, limit=10)

        self.asr = ParaformerAsr(self.cfg.dashscope_api_key)
        await self.asr.connect()
        await self.phone.send_json({
            "type": "ready", "character": self.character.name,
            "input": {"format": "pcm16", "sample_rate": self.cfg.input_sample_rate},
            "output": {"format": "pcm16", "sample_rate": self.cfg.output_sample_rate},
        })
        await self._state_to("listening")

        tasks = [asyncio.create_task(self._phone_to_asr()),
                 asyncio.create_task(self._asr_events())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()
            if self._reply_task is not None:
                self._reply_task.cancel()
            await self.asr.close()

    async def _wait_start(self) -> dict:
        msg = await self.phone.receive_text()
        data = json.loads(msg)
        if data.get("type") != "start":
            raise ValueError("first message must be {'type':'start'}")
        return data

    async def _phone_to_asr(self) -> None:
        while True:
            msg = await self.phone.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes"):
                await self.asr.send_audio(msg["bytes"])
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "end":
                    return
                if data.get("type") == "interrupt":
                    await self._interrupt()

    async def _asr_events(self) -> None:
        async for ev in self.asr.events():
            if ev["type"] == "partial":
                if self._speaking:
                    await self._interrupt()
                await self.phone.send_json({"type": "transcript", "role": "user",
                                            "text": ev["text"], "final": False})
            elif ev["type"] == "final":
                text = ev["text"].strip()
                if not text:
                    continue
                log.info("user said: %s", text)
                await self.phone.send_json({"type": "transcript", "role": "user",
                                            "text": text, "final": True})
                await memory_store.save_turn(self.user_id, "user", text)
                if self._reply_task is not None and not self._reply_task.done():
                    self._reply_task.cancel()
                self._reply_task = asyncio.create_task(self._reply(text))
            elif ev["type"] == "error":
                await self.phone.send_json({"type": "error",
                                            "message": "语音识别出错: " + ev["text"]})
            elif ev["type"] == "closed":
                return

    async def _interrupt(self) -> None:
        if self._reply_task is not None and not self._reply_task.done():
            self._reply_task.cancel()
        if self._speaking:
            self._speaking = False
            await self.phone.send_json({"type": "interrupt"})
            await self._state_to("listening")

    def _system_prompt(self) -> str:
        return (self.character.persona +
                "你的回复会被语音合成朗读出来，务必口语化、简短自然，"
                "不要用任何符号、列表或 Markdown。")

    async def _reply(self, user_text: str) -> None:
        self._speaking = True
        await self._state_to("thinking")
        messages = ([{"role": "system", "content": self._system_prompt()}]
                    + self.history
                    + [{"role": "user", "content": user_text}])
        full = ""
        try:
            await self.phone.send_json({"type": "emotion", "emotion": "neutral"})
            full = await self.llm.complete(messages)
            parts = [s for s in _SENTENCE_END.split(_clean(full)) if s.strip()]
            # split 把标点吃掉了，逐句播报时补回句号不影响听感；直接逐段合成
            segments = [seg.strip() for seg in re.split(r"(?<=[。！？!?；;])", _clean(full))]
            for seg in [s for s in segments if s.strip()] or parts:
                await self._speak(seg)
        except asyncio.CancelledError:
            log.info("reply interrupted")
            raise
        finally:
            self._speaking = False
            await self._state_to("listening")
        text = _clean(full)
        if text:
            self.history += [{"role": "user", "content": user_text},
                             {"role": "assistant", "content": text}]
            self.history = self.history[-10:]
            await memory_store.save_turn(self.user_id, "assistant", text)

    async def _speak(self, sentence: str) -> None:
        text = _clean(sentence)
        if not text:
            return
        await self.phone.send_json({"type": "transcript", "role": "assistant",
                                    "text": text, "final": False})
        pcm = await self.tts.synthesize(text, self.character.tts_voice)
        await self._state_to("speaking")
        for i in range(0, len(pcm), CHUNK):
            await self.phone.send_bytes(pcm[i:i + CHUNK])
