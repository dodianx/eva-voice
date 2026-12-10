"""一通电话 = 一个 CallSession：手机 WebSocket <-> GLM-Realtime 双向中转。

手机 -> 后端
  二进制帧: PCM16LE 16kHz 单声道（建议 20~40ms 一帧）
  文本帧:  {"type":"start","character_id":"eva","user_id":"u1"}（必须第一条）
           {"type":"interrupt"}（用户手动打断） / {"type":"end"}

后端 -> 手机
  二进制帧: PCM16LE 24kHz 单声道（数字人语音，直接流式播放 + 驱动口型）
  文本帧:  {"type":"ready", ...}
           {"type":"state","state":"listening|thinking|speaking"}
           {"type":"interrupt"}                  收到后立刻清空播放缓冲
           {"type":"emotion","emotion":"happy"}  驱动表情/动作
           {"type":"transcript","role":"assistant","text":"...","final":false}
           {"type":"error","message":"..."}
"""
import asyncio
import base64
import json
import logging

from starlette.websockets import WebSocket

from .characters import build_instructions, get_character, persona_for
from .config import Settings
from .glm_client import GlmRealtimeClient
from .memory import memory_store

log = logging.getLogger("call")


class CallSession:
    def __init__(self, phone: WebSocket, settings: Settings, auth_user_id: str = ""):
        self.phone, self.cfg = phone, settings
        self.glm: GlmRealtimeClient | None = None
        # JWT 校验出的 user_id 优先（防伪造），start 消息里的仅开发期兜底
        self.user_id = auth_user_id or "anonymous"
        self._state = ""
        self._transcript = ""
        self._emotion_sent = False  # 本轮是否已收到 set_emotion（模型有时漏调，见 response.done 兜底）

    async def _state_to(self, state: str) -> None:
        if state != self._state:
            self._state = state
            await self.phone.send_json({"type": "state", "state": state})

    async def run(self) -> None:
        start = await asyncio.wait_for(self._wait_start(), timeout=10)
        character = get_character(start.get("character_id"))
        if self.user_id == "anonymous":
            self.user_id = start.get("user_id", "anonymous")
        memory = await memory_store.load_summary(self.user_id)

        self.glm = GlmRealtimeClient(self.cfg.glm_ws_url, self.cfg.glm_api_key,
                                     self.cfg.glm_model, self.cfg.input_sample_rate)
        await self.glm.connect(
            build_instructions(character, memory,
                               persona_for(character, self.user_id,
                                           self.cfg.owner_user_id)),
            character.voice or self.cfg.glm_voice)
        await self.phone.send_json({
            "type": "ready", "character": character.name,
            "input": {"format": "pcm16", "sample_rate": self.cfg.input_sample_rate},
            "output": {"format": "pcm16", "sample_rate": self.cfg.output_sample_rate},
        })
        await self._state_to("listening")

        tasks = [asyncio.create_task(self._phone_to_glm()),
                 asyncio.create_task(self._glm_to_phone())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()
            # 同 cascade：关闭握手限时，别让名额迟迟不释放
            try:
                await asyncio.wait_for(self.glm.close(), timeout=5)
            except Exception:
                pass

    async def _wait_start(self) -> dict:
        msg = await self.phone.receive_text()
        data = json.loads(msg)
        if data.get("type") != "start":
            raise ValueError("first message must be {'type':'start'}")
        return data

    async def _phone_to_glm(self) -> None:
        frames, nbytes = 0, 0
        while True:
            msg = await self.phone.receive()
            if msg["type"] == "websocket.disconnect":
                log.info("phone disconnected frames=%d bytes=%d", frames, nbytes)
                return
            if msg.get("bytes"):
                frames += 1
                nbytes += len(msg["bytes"])
                if frames == 1 or frames % 250 == 0:
                    log.info("phone audio frames=%d bytes=%d", frames, nbytes)
                await self.glm.send_audio(msg["bytes"])
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "end":
                    return
                if data.get("type") == "interrupt":
                    await self.glm.cancel_response()
                    await self.phone.send_json({"type": "interrupt"})

    async def _glm_to_phone(self) -> None:
        audio_bytes = 0
        async for ev in self.glm.events():
            t = ev.get("type")
            if t != "response.audio.delta":
                log.info("glm event: %s", t)
            if t == "input_audio_buffer.speech_started":
                # 用户开口：让手机立刻停播；服务端 VAD 会自行中断当前回复
                await self.phone.send_json({"type": "interrupt"})
                await self._state_to("listening")
            elif t == "response.created":
                self._transcript = ""
                self._emotion_sent = False
                await self._state_to("thinking")
            elif t == "response.audio.delta":
                audio_bytes += len(ev["delta"]) * 3 // 4  # base64 长度换算回字节数（近似）
                await self._state_to("speaking")
                await self.phone.send_bytes(base64.b64decode(ev["delta"]))
            elif t == "response.audio_transcript.delta":
                self._transcript += ev.get("delta", "")
                await self.phone.send_json({"type": "transcript", "role": "assistant",
                                            "text": ev.get("delta", ""), "final": False})
            elif t == "response.audio_transcript.done":
                text = ev.get("transcript", self._transcript)
                await self.phone.send_json({"type": "transcript", "role": "assistant",
                                            "text": text, "final": True})
                await memory_store.save_turn(self.user_id, "assistant", text)
            elif t == "conversation.item.input_audio_transcription.completed":
                # 用户语音转写（需 beta_fields.tts_source="e2e"，2026-12-09 实测有此事件）
                text = ev.get("transcript", "")
                await self.phone.send_json({"type": "transcript", "role": "user",
                                            "text": text, "final": True})
                await memory_store.save_turn(self.user_id, "user", text)
            elif t == "response.function_call_arguments.done":
                if ev.get("name") == "set_emotion":
                    try:
                        emotion = json.loads(ev.get("arguments") or "{}").get("emotion", "neutral")
                    except json.JSONDecodeError:
                        emotion = "neutral"
                    await self.phone.send_json({"type": "emotion", "emotion": emotion})
                    self._emotion_sent = True
            elif t == "response.done":
                log.info("glm response done, audio sent this turn ~%d bytes", audio_bytes)
                audio_bytes = 0
                if not self._emotion_sent:
                    # 兜底：模型本轮漏调 set_emotion 时补发 neutral，避免 3D 表情卡在上一轮
                    await self.phone.send_json({"type": "emotion", "emotion": "neutral"})
                await self._state_to("listening")
            elif t == "error":
                log.error("GLM error: %s", ev.get("error"))
                await self.phone.send_json({"type": "error",
                                            "message": ev.get("error", {}).get("message", "")})
