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

# 级联模式没有 GLM-Realtime 的 set_emotion 工具调用：文本模型只出文字，
# 所以按首句的关键词推断情绪（直连模式靠模型调 set_emotion，见 session.py）。
# 规则简单但无额外 API 调用、不增加首音延迟；没命中关键词时回落 neutral，
# 与直连模式漏调时的兜底一致。顺序有讲究：惊讶词优先（“哇，太好了”应是
# surprised 而不是 happy），其余按开心/害羞/难过/生气/担心依次判断。
_EMOTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("surprised", ("哇", "哇塞", "天啊", "真的吗", "不会吧", "居然", "竟然")),
    ("happy", ("哈哈", "嘿嘿", "嘻嘻", "开心", "太好了", "喜欢", "好呀", "太棒了", "耶")),
    ("shy", ("害羞", "不好意思", "哎呀", "脸红")),
    ("sad", ("难过", "伤心", "抱歉", "对不起", "可惜", "难受", "心疼", "遗憾")),
    ("angry", ("生气", "气死", "讨厌", "好烦", "可恶")),
    ("worried", ("担心", "小心", "别怕", "注意", "怎么办", "糟了")),
)


def _infer_emotion(text: str) -> str:
    for emotion, keywords in _EMOTION_KEYWORDS:
        if any(k in text for k in keywords):
            return emotion
    return "neutral"


def _clean(text: str) -> str:
    return _NOISE.sub("", text).strip()


class CascadeSession:
    def __init__(self, phone: WebSocket, settings: Settings, auth_user_id: str = ""):
        self.phone, self.cfg = phone, settings
        self.user_id = auth_user_id or "anonymous"
        self.character: Character | None = None
        self.asr: ParaformerAsr | None = None
        self.llm = GlmChat(settings.glm_api_key, settings.llm_model)
        self.tts = CosyVoiceTts(settings.dashscope_api_key, settings.tts_model,
                                settings.tts_rate)
        self.history: list[dict] = []
        self._state = ""
        self._reply_task: asyncio.Task | None = None
        # 回复阶段：idle -> thinking（LLM 生成中）-> speaking（正在播 TTS）
        # 打断只允许在 speaking 阶段触发；thinking 阶段的新句子与上一句合并重答。
        # 2026-12-09 真机教训：ASR 的零碎 partial 若在 thinking 阶段就打断，
        # 回复永远被自己掐死，表现为"识别都对、就是没声音"。
        self._phase = "idle"
        self._last_user_text = ""
        self._emotion_sent = False  # 本轮是否已向手机发过 emotion（级联无 set_emotion，见 _speak）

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
                if data.get("type") == "text_input":
                    # 打字聊天：跳过 ASR，直接当作一句说完的话处理
                    text = (data.get("text") or "").strip()
                    if text:
                        await self._handle_user_text(text)

    async def _asr_events(self) -> None:
        async for ev in self.asr.events():
            if ev["type"] == "partial":
                if self._phase == "speaking" and len(ev["text"]) >= 2:
                    await self._interrupt()
                await self.phone.send_json({"type": "transcript", "role": "user",
                                            "text": ev["text"], "final": False})
            elif ev["type"] == "final":
                text = ev["text"].strip()
                if not text:
                    continue
                log.info("user said: %s", text)
                await self._handle_user_text(text)
            elif ev["type"] == "error":
                await self.phone.send_json({"type": "error",
                                            "message": "语音识别出错: " + ev["text"]})
            elif ev["type"] == "closed":
                return

    async def _handle_user_text(self, text: str) -> None:
        """一句完整的用户输入（来自 ASR 定稿或打字）-> 触发回复。"""
        await self.phone.send_json({"type": "transcript", "role": "user",
                                    "text": text, "final": True})
        await memory_store.save_turn(self.user_id, "user", text)
        if (self._reply_task is not None and not self._reply_task.done()
                and self._phase == "thinking" and self._last_user_text):
            # ASR 把一句话切成两段：合并后重新回答，别把前半句丢了
            self._reply_task.cancel()
            text = self._last_user_text + text
        elif self._reply_task is not None and not self._reply_task.done():
            self._reply_task.cancel()
        self._last_user_text = text
        self._reply_task = asyncio.create_task(self._reply(text))

    async def _interrupt(self) -> None:
        if self._reply_task is not None and not self._reply_task.done():
            self._reply_task.cancel()
        if self._phase == "speaking":
            await self.phone.send_json({"type": "interrupt"})
        self._phase = "idle"
        await self._state_to("listening")

    def _system_prompt(self) -> str:
        return (self.character.persona +
                "你的回复会被语音合成朗读出来，务必口语化、简短自然，"
                "不要用任何符号、列表或 Markdown。")

    async def _reply(self, user_text: str) -> None:
        """流式管线：LLM 边生成边切句，TTS 工人边合成边播。

        旧版要等 LLM 全文生成完才合成第一句，首音延迟 = ASR 断句
        + LLM 全程 + 第一句合成。改后首音 ≈ 断句 + LLM 首句 + 一句合成。
        """
        self._phase = "thinking"
        await self._state_to("thinking")
        messages = ([{"role": "system", "content": self._system_prompt()}]
                    + self.history
                    + [{"role": "user", "content": user_text}])
        queue: asyncio.Queue = asyncio.Queue()
        worker = asyncio.create_task(self._speak_worker(queue))
        full = ""
        try:
            # 不再像以前那样每轮先发 neutral：_speak 会按首句推断情绪再发，
            # 表情随回复内容变，而不是整轮都定格 neutral。
            self._emotion_sent = False
            buf = ""
            held = ""
            try:
                async for delta in self.llm.stream(messages):
                    full += delta
                    buf += delta
                    while True:
                        seg, buf = self._cut(buf, final=False)
                        if not seg:
                            break
                        held += seg
                        if len(held) >= 4:
                            await queue.put(held)
                            held = ""
            except Exception:
                if not full:
                    # 流式不可用且一个字都没出：回退非流式整段生成
                    log.warning("llm stream failed, fallback to complete")
                    full = await self.llm.complete(messages)
                    buf = full
                else:
                    raise
            seg, _ = self._cut(buf, final=True)
            held += seg
            if held:
                await queue.put(held)
            await queue.put(None)
            await worker
        except asyncio.CancelledError:
            log.info("reply interrupted")
            worker.cancel()
            raise
        except Exception:
            log.exception("reply failed")
            worker.cancel()
            try:
                await self.phone.send_json({"type": "error", "message": "回复生成失败"})
            except Exception:
                pass
        finally:
            self._phase = "idle"
            await self._state_to("listening")
        text = _clean(full)
        if text:
            self.history += [{"role": "user", "content": user_text},
                             {"role": "assistant", "content": text}]
            self.history = self.history[-10:]
            await memory_store.save_turn(self.user_id, "assistant", text)

    @staticmethod
    def _cut(buf: str, final: bool) -> tuple[str, str]:
        """从缓冲里切出第一段可合成的文本，返回 (段落, 剩余)。

        优先在句末标点处切；缓冲较长时在逗号处先切，让首音更早出来。
        """
        m = _SENTENCE_END.search(buf)
        if m:
            return buf[:m.end()], buf[m.end():]
        if final:
            return buf, ""
        if len(buf) >= 30:
            idx = max(buf.rfind("，"), buf.rfind("、"), buf.rfind(","))
            if idx >= 12:
                return buf[:idx + 1], buf[idx + 1:]
        return "", buf

    async def _speak_worker(self, queue: asyncio.Queue) -> None:
        """预取流水线：最多 2 段同时合成、按原顺序播放。

        旧版逐段串行（合成完一段才开始下一段），段与段之间要干等
        下一段的合成往返，听感上一卡一卡。预取后下一段在当前段
        播放时就已在合成，段间基本无缝。
        """
        tasks: dict[int, asyncio.Task] = {}
        seq_in = 0
        seq_out = 0
        exhausted = False
        try:
            while True:
                while not exhausted and len(tasks) < 2:
                    try:
                        seg = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    if seg is None:
                        exhausted = True
                        break
                    tasks[seq_in] = asyncio.create_task(self._synth(seg))
                    seq_in += 1
                if seq_out in tasks:
                    item = await tasks.pop(seq_out)
                    seq_out += 1
                    await self._play(item)
                    continue
                if exhausted and not tasks:
                    return
                seg = await queue.get()
                if seg is None:
                    exhausted = True
                else:
                    tasks[seq_in] = asyncio.create_task(self._synth(seg))
                    seq_in += 1
        finally:
            for t in tasks.values():
                t.cancel()

    async def _synth(self, sentence: str):
        """合成一段，返回 (文本, PCM)；空段返回 None。"""
        text = _clean(sentence)
        if not text:
            return None
        pcm = await self.tts.synthesize(text, self.character.tts_voice)
        return text, pcm

    async def _play(self, item) -> None:
        if item is None:
            return
        text, pcm = item
        if not self._emotion_sent:
            # 级联没有 set_emotion 工具调用：按本轮首段内容推断一次情绪，
            # 赶在首段音频之前发（结论见文件头注释），整轮只发这一次。
            await self.phone.send_json({"type": "emotion",
                                        "emotion": _infer_emotion(text)})
            self._emotion_sent = True
        await self.phone.send_json({"type": "transcript", "role": "assistant",
                                    "text": text, "final": False})
        self._phase = "speaking"
        await self._state_to("speaking")
        for i in range(0, len(pcm), CHUNK):
            await self.phone.send_bytes(pcm[i:i + CHUNK])
