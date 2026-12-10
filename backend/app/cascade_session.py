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
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from starlette.websockets import WebSocket

from .asr_client import ParaformerAsr
from .characters import Character, get_character, persona_for
from .config import Settings
from .llm_client import GlmChat
from .memory import memory_store
from .tts_client import CosyVoiceTts

log = logging.getLogger("cascade")

# Eva 的时间感一律按 Asia/Shanghai：服务器 Docker 容器默认 UTC，
# 直接用本地时间会差 8 小时（实测早上 7 点多她说"夜深了"）。
# slim 镜像没有时区数据，靠 requirements 里的 tzdata 包提供；
# 万一还是拿不到就退回本地时间，别让 import 把服务带崩。
try:
    _TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover
    _TZ = None


def _now() -> datetime:
    return datetime.now(_TZ) if _TZ is not None else datetime.now()

_SENTENCE_END = re.compile(r"[。！？!?；;\n]")
_NOISE = re.compile(r"[*#`>_\[\]()（）「」『』]")
# 表情符号合成端不认（实测带 emoji 的句子 TTS 直接 400）：只在送合成前
# 剥掉，不影响手机上显示的文字稿。
_TTS_NOISE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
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


# 读他的情绪：级联 ASR 只给文字、没有语音情感标签，所以按他话里的
# 关键词判断（与 _infer_emotion 同思路，词表换成"说话人自己的感受"）。
# 结果只用来调 Eva 的回应方式和她自己的心情，误判代价低；判断不出
# 就回落 neutral，不硬猜。疲惫优先于低落（"累得想哭"先按累处理）。
_USER_EMOTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tired", ("累", "好困", "困了", "没睡", "熬夜", "疲惫", "撑不住", "没精神")),
    ("sad", ("难过", "伤心", "难受", "郁闷", "低落", "想哭", "委屈", "失眠", "心累")),
    ("lonely", ("无聊", "没意思", "陪我", "想你了", "孤单", "没人陪")),
    ("anxious", ("焦虑", "担心", "害怕", "紧张", "心慌", "压力大", "睡不着")),
    ("angry", ("生气", "气死", "烦死", "讨厌", "火大", "无语", "封号", "被封")),
    ("happy", ("开心", "哈哈", "太好了", "高兴", "爽", "太棒了", "赢了", "上分")),
)

_USER_MOOD_CN = {
    "tired": "有点累、有点疲惫",
    "sad": "情绪有点低落",
    "lonely": "有点无聊、想找人说话",
    "anxious": "有点焦虑、心里不踏实",
    "angry": "有点上火",
    "happy": "心情不错、挺开心的",
}


def _infer_user_emotion(text: str) -> str:
    for emotion, keywords in _USER_EMOTION_KEYWORDS:
        if any(k in text for k in keywords):
            return emotion
    return "neutral"


def _humanize_gap(seconds: float) -> str:
    """把距上次聊天的间隔说成人话；不到 1 小时返回空（刚聊完不提）。"""
    if seconds < 3600:
        return ""
    hours = seconds / 3600
    if hours < 2:
        return "一个多小时"
    if hours < 24:
        return f"{round(hours)}个小时"
    days = hours / 24
    if days < 2:
        return "一天多"
    if days < 30:
        return f"{round(days)}天"
    return "一个多月"


def _base_mood(hour: int) -> tuple[str, str]:
    """按时段给 Eva 一个基础心情（她自己的情绪底色）。"""
    if hour >= 23 or hour < 5:
        return ("sleepy", "现在是深夜，你有点困了，声音软软的，也有点心疼他还没睡")
    if hour < 7:
        return ("sleepy", "现在是清晨，你还有点没睡醒，迷迷糊糊的")
    if hour < 11:
        return ("cheerful", "上午时段，你精神不错、挺元气的")
    if 13 <= hour < 15:
        return ("relaxed", "午后时光，你有点慵懒、放松")
    if 18 <= hour < 23:
        return ("warm", "晚上了，你心情温和，很适合陪他聊聊今天发生的事")
    return ("calm", "你心情平稳、温和")


def _clean(text: str) -> str:
    return _NOISE.sub("", text).strip()


_PUNCT = set("，。！？、；：·…—「」『』（）【】《》,.!?;:\"'()[]{}<>*#`~ \t\r\n")


def _spoken_chars(text: str) -> int:
    """能出声的字数（去掉标点空白），算语速用。"""
    return sum(1 for ch in text if ch not in _PUNCT)


def _stretch_pcm(pcm: bytes, ratio: float) -> bytes:
    """WSOLA 变速不变调：ratio>1 拉长放慢、<1 缩短加快，音高基本不变。

    第一版归一化用简单重采样，连音调一起变（快了变尖、慢了变粗），
    段与段之间听着像换了嗓子——用户实测反馈"声音变来变去"。WSOLA 在
    波形最相似的位置拼接分析帧，只改时长不改音高；修正幅度在 ±14%
    以内，质量足够。numpy 在函数内导入，缺包时上层会跳过归一化。
    """
    import numpy as np

    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n = len(x)
    if n < 2048 or abs(ratio - 1.0) < 0.01:
        return pcm
    W, Hs = 512, 128            # 窗长 ~21ms、合成跳距 ~5ms
    Ha = Hs / ratio             # 分析跳距
    L = W - Hs                  # 帧间重叠长度
    tol = W // 2
    win = np.hanning(W).astype(np.float32)
    target_len = int(n * ratio)
    y = np.zeros(target_len + W, dtype=np.float32)
    wsum = np.zeros(target_len + W, dtype=np.float32)
    covered = 0
    m = 0
    while True:
        out_pos = m * Hs
        if out_pos + W > len(y):
            break
        nominal = int(round(m * Ha))
        if m > 0 and nominal >= n - W:
            break
        if m == 0:
            s = max(0, min(nominal, n - W))
        else:
            lo = max(0, nominal - tol)
            hi = min(n - W, nominal + tol)
            if hi < lo:
                break
            target = y[out_pos:out_pos + L]
            cands = np.lib.stride_tricks.sliding_window_view(x[lo:hi + L], L)
            s = lo + int(np.argmax(cands @ target))
        y[out_pos:out_pos + W] += x[s:s + W] * win
        wsum[out_pos:out_pos + W] += win
        covered = out_pos + W
        m += 1
    if covered == 0:
        return pcm
    out = y[:covered]
    w = wsum[:covered]
    nz = w > 1e-8
    out[nz] /= w[nz]
    return np.clip(out, -32768, 32767).astype(np.int16).tobytes()


class CascadeSession:
    def __init__(self, phone: WebSocket, settings: Settings, auth_user_id: str = ""):
        self.phone, self.cfg = phone, settings
        self.user_id = auth_user_id or "anonymous"
        self.character: Character | None = None
        self.asr: ParaformerAsr | None = None
        self.llm = GlmChat(settings.llm_api_key, settings.llm_model, settings.llm_base_url)
        self.tts = CosyVoiceTts(settings.dashscope_api_key, settings.tts_model,
                                settings.tts_rate)
        self.history: list[dict] = []
        self.long_term: str = ""  # 长期记忆摘要（run 时从 DB 读，总结后刷新）
        # 时间距离感 + 情绪状态（run 开始时算好，本通话内只随对话更新心情）
        self.gap_text: str = ""        # 距上次聊天的人话间隔，如 "3天"；太近为空
        self.last_chat_text: str = ""  # 上次聊天时刻，如 "12月09日 23:40"
        self.mood: str = "calm"        # Eva 自己的当前心情（键名）
        self.mood_note: str = ""       # 心情的中文描述（进 system prompt）
        self.user_mood: str = "neutral"  # 刚从他上一句话读到的情绪
        self._summarizing = False
        self._summary_task: asyncio.Task | None = None
        self._state = ""
        self._reply_task: asyncio.Task | None = None
        # 回复阶段：idle -> thinking（LLM 生成中）-> speaking（正在播 TTS）
        # 打断只允许在 speaking 阶段触发；thinking 阶段的新句子与上一句合并重答。
        # 2026-12-09 真机教训：ASR 的零碎 partial 若在 thinking 阶段就打断，
        # 回复永远被自己掐死，表现为"识别都对、就是没声音"。
        self._phase = "idle"
        self._last_user_text = ""
        self._emotion_sent = False  # 本轮是否已向手机发过 emotion（级联无 set_emotion，见 _speak）
        self._seg_ok = 0    # 本轮成功合成的段数（_reply 每轮重置）
        self._seg_fail = 0  # 本轮合成失败被跳过的段数
        self._pace_ref: float | None = None  # 本通话的语速参考（字/秒），归一化用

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
        self.long_term, _ = await memory_store.load_long_term(self.user_id)
        # 时间距离感：必须在问候落盘前算，否则刚存的开场白会被当成"上次"。
        # 本通话内固定不变（通话中再算会把自己刚说的话算进去）。
        last_ts = await memory_store.last_turn_time(self.user_id)
        gap = (time.time() - last_ts) if last_ts else None
        if gap is not None:
            self.gap_text = _humanize_gap(gap)
            self.last_chat_text = f"{datetime.fromtimestamp(last_ts, _TZ):%m月%d日 %H:%M}"
        await self._init_mood(gap)

        self.asr = ParaformerAsr(self.cfg.dashscope_api_key)
        await self.asr.connect()
        await self.phone.send_json({
            "type": "ready", "character": self.character.name,
            "input": {"format": "pcm16", "sample_rate": self.cfg.input_sample_rate},
            "output": {"format": "pcm16", "sample_rate": self.cfg.output_sample_rate},
        })
        await self._state_to("listening")
        # 接通后 Eva 先开口（聊天伙伴不是客服：不等用户提问才说话）。
        # 走 _reply 同一条管线，用户随时开口即可打断/接管，和普通回复
        # 被打断的处理完全一致；问候失败只记日志，不影响通话。
        self._reply_task = asyncio.create_task(self._greet())

        tasks = [asyncio.create_task(self._phone_to_asr()),
                 asyncio.create_task(self._asr_events())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            # 把她现在的心情留下，下次开场时接着用（随时间自然变淡）
            try:
                await memory_store.save_mood(self.user_id, self.mood,
                                             self.mood_note)
            except Exception:
                pass
            for t in tasks:
                t.cancel()
            if self._reply_task is not None:
                self._reply_task.cancel()
            # ASR 的关闭握手可能卡住（代理/网络异常时）：限时 5 秒，
            # 否则主流程迟迟不退出、单用户通话名额不释放，挂断后立刻
            # 重拨会被当成"已在通话中"拒绝（2026-12-10 沙箱实测）。
            try:
                await asyncio.wait_for(self.asr.close(), timeout=5)
            except Exception:
                pass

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
        # 读他的情绪，并让她的情绪被他带动（回复生成前完成，
        # 这样 _system_prompt 里带的就是最新状态）
        self.user_mood = _infer_user_emotion(text)
        await self._update_mood_for_user()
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

    async def _init_mood(self, gap: float | None) -> None:
        """Eva 自己的心情：时段底色 + 上次留下的余温 + 太久没见的想念。"""
        mood, note = _base_mood(_now().hour)
        saved = await memory_store.load_mood(self.user_id)
        if saved:
            s_mood, s_note, s_ts = saved
            # 上次的心情只在几小时内还有余温，隔太久就翻篇回到时段底色
            if time.time() - s_ts < 6 * 3600 and s_mood not in ("", "calm"):
                mood, note = s_mood, s_note
        if gap is not None and gap >= 3 * 24 * 3600:
            mood, note = ("missing",
                          "好几天没见到他了，你有点想他，还有一点点小委屈，"
                          "但接到他电话还是很开心")
        elif gap is not None and gap >= 24 * 3600:
            note += "；已经一天多没聊天了，你有点想他"
        self.mood, self.mood_note = mood, note

    async def _update_mood_for_user(self) -> None:
        """他的情绪会感染她：他低落她担心，他开心她也跟着开心。"""
        new = None
        if self.user_mood in ("sad", "tired"):
            new = ("worried", "他好像状态不太好，你有点担心他，想温柔地陪陪他")
        elif self.user_mood == "angry":
            new = ("worried", "他有点上火，你有点担心，先顺着他，别火上浇油")
        elif self.user_mood == "anxious":
            new = ("worried", "他有点焦虑，你想让他安心一点、陪他慢慢说")
        elif self.user_mood == "lonely":
            new = ("warm", "他好像有点无聊、想找人说话，你很乐意陪他，多陪他聊会儿")
        elif self.user_mood == "happy":
            new = ("happy", "被他的好心情感染了，你也开心起来，想陪他一起乐")
        if new and new[0] != self.mood:
            self.mood, self.mood_note = new
            try:
                await memory_store.save_mood(self.user_id, self.mood,
                                             self.mood_note)
            except Exception:
                pass

    def _system_prompt(self) -> str:
        prompt = (persona_for(self.character, self.user_id,
                               self.cfg.owner_user_id) +
                  "你的回复会被语音合成朗读出来，必须像真人聊天一样口语化："
                  "每轮最多两三句、尽量不超过 60 个字；绝对不要分点、编号、"
                  "罗列（不要说“第一、第二”，不要说“有几个亮点”然后一条条"
                  "念），想说几个方面就先挑最重要的一个聊，他追问再说下一个；"
                  "被问到知识类问题，先用一两句人话给个结论，别背百科、别念"
                  "说明书；不确定、不知道的事就直说不确定，绝对不许编造。"
                  "不要用任何符号、列表或 Markdown。")
        now = _now()
        prompt += (f"\n现在是{now:%H}点{now:%M}分，聊天时可以自然地结合时间"
                   "（比如夜深了提醒他早点休息、饭点聊聊吃的），但别每句都提。")
        if self.gap_text:
            prompt += (f"\n距离上次聊天已经过去了{self.gap_text}"
                       f"（上次是{self.last_chat_text}），想提就自然地提一句"
                       "（比如“好几天没找我了”），别生硬地报时间，也别每次都提。")
        if self.mood_note:
            prompt += (f"\n你现在的心情：{self.mood_note}。把心情自然带进语气和"
                       "内容里（开心就轻快一点、困了就软一点、担心他就温柔一点），"
                       "不要直接宣布“我现在的心情是……”，也不要演过头。")
        if self.user_mood in _USER_MOOD_CN:
            prompt += (f"\n他刚才的话听起来{_USER_MOOD_CN[self.user_mood]}。"
                       "先接住他的情绪再往下聊：他累了、难过了，就先共情陪伴，"
                       "别讲大道理、别急着岔开话题；他开心，就陪他一起乐。")
        if self.long_term:
            prompt += ("\n以下是你对这位用户的长期记忆，自然地用上它们，"
                       "不要生硬地复述或说你查了记忆：\n" + self.long_term)
        return prompt

    async def _maybe_summarize(self) -> None:
        """把较旧的对话压缩进长期记忆（后台执行，不阻塞回复）。

        未总结轮次扣掉最近 keep_recent 轮（那部分以原文留在短期上下文）
        后攒够 memory_summary_every 轮才触发：旧摘要 + 这批对话交给
        GLM-4-Flash 合并成新摘要，冲突以新对话为准。失败只记日志，
        下一轮回复后会再试，不影响通话。
        """
        if self._summarizing:
            return
        self._summarizing = True
        try:
            summary, upto_id = await memory_store.load_long_term(self.user_id)
            rows = await memory_store.unsummarized_turns(
                self.user_id, upto_id, self.cfg.memory_keep_recent)
            if len(rows) < self.cfg.memory_summary_every:
                return
            convo = "\n".join(f"{role}: {text}" for _, role, text in rows)
            new_summary = await self.llm.complete([
                {"role": "system", "content": "你是一个记忆整理助手。"},
                {"role": "user", "content":
                 "请把【已有记忆】和【新的对话片段】合并成一份更新后的长期记忆。\n"
                 "要求：只保留长期有用的信息：用户的基本信息（名字、所在地等）、"
                 "喜好、宠物、重要的人和事、计划与约定、近况变化；丢弃寒暄和"
                 "一次性问答；新旧冲突时以新对话为准；用简洁的中文条目列出，"
                 "每条一行，总字数不超过 600 字；只输出记忆正文，不要解释。\n\n"
                 f"【已有记忆】\n{summary or '（暂无）'}\n\n"
                 f"【新的对话片段】\n{convo}"},
            ], max_tokens=800)  # 总结要写到 600 字，单独放大上限
            new_summary = (new_summary or "").strip()[:2000]
            if not new_summary:
                return
            await memory_store.save_long_term(self.user_id, new_summary, rows[-1][0])
            self.long_term = new_summary
            log.info("long-term memory updated for %s (upto turn %s, %s chars)",
                     self.user_id, rows[-1][0], len(new_summary))
        except Exception:
            log.exception("long-term summary failed")
        finally:
            self._summarizing = False

    async def _greet(self) -> None:
        """接通后的开场白：Eva 先开口，不等用户提问。

        用一条合成指令走 _reply 管线（synthetic=True：指令本身不存记忆、
        不进历史，只保存 Eva 说出的开场白）。结合 _system_prompt 里的时间
        与长期记忆，让她顺着近况开个头。失败只记日志，不影响通话；
        用户在她开口前先说话时，_handle_user_text 会取消这个任务接管。
        """
        try:
            await self._reply(
                "（电话刚接通，你先开口：自然地打个招呼，再顺手找个轻松的话题"
                "开个头，可以结合现在的时间、你记得的他的近况随便聊一句。"
                "不要问“有什么可以帮你的”。）",
                synthetic=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("greeting failed")

    async def _reply(self, user_text: str, *, synthetic: bool = False) -> None:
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
            self._seg_ok = 0
            self._seg_fail = 0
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
                        # 攒够 20 字再送合成：每段是独立合成的，模型对每段
                        # 的语速并不完全一致，段越碎"时快时慢"越明显，句间
                        # 还要重新起调（2026-12-10 用户先后反馈"机械"、
                        # "时快时慢"，门槛由 4 -> 10 -> 20）；整段回复很短
                        # 时靠结尾的兜底 flush 送出，不会丢话。
                        if len(held) >= 20:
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
            if self._seg_fail and not self._seg_ok:
                # 每段合成都失败了：明确告诉手机，别让用户干等无声
                await self.phone.send_json({"type": "error", "message": "回复生成失败"})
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
            if synthetic:
                # 开场白没有真实的用户输入：只记 Eva 这一句，不伪造用户轮次
                self.history += [{"role": "assistant", "content": text}]
            else:
                self.history += [{"role": "user", "content": user_text},
                                 {"role": "assistant", "content": text}]
            self.history = self.history[-10:]
            await memory_store.save_turn(self.user_id, "assistant", text)
            # 长期记忆总结放后台跑，不拖慢下一轮对话
            self._summary_task = asyncio.create_task(self._maybe_summarize())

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
        # 逗号切分只在大缓冲时兜底（首音别等太久），门槛抬高到 50 字：
        # 切得越碎，每段独立合成的语速差越明显（"时快时慢"的主因）。
        if len(buf) >= 50:
            idx = max(buf.rfind("，"), buf.rfind("、"), buf.rfind(","))
            if idx >= 30:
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
        """合成一段，返回 (文本, PCM)；空段/合成失败返回 None。

        单段失败只跳过这一句，别整轮报废（实测一段文本触发 TTS 400
        时旧版会把整条回复都杀掉）：计数留给 _reply 判断是否全军覆没。
        """
        text = _clean(sentence)
        if not text:
            return None
        try:
            pcm = await self.tts.synthesize(_TTS_NOISE.sub("", text).strip(),
                                            self.character.tts_voice)
        except Exception:
            self._seg_fail += 1
            log.warning("TTS segment failed, skipped: %s", text[:40])
            return None
        return text, pcm

    def _normalize_pace(self, text: str, pcm: bytes) -> bytes:
        """语速归一化：CosyVoice 每段独立合成、语速各不相同，这是
        "时快时慢"听感的根源。以本通话的语速参考（字/秒，随每段实测
        慢跟随更新）为准，把偏离的段落用 WSOLA 变速不变调拉回；单段
        修正封顶 ±14%，偏离 4% 以内不动，免得把本来均匀的段落也搅了。"""
        dur = len(pcm) / 2 / self.cfg.output_sample_rate
        n = _spoken_chars(text)
        if dur < 0.3 or n < 4:
            return pcm
        cps = n / dur
        ref = self._pace_ref
        if ref is None:
            self._pace_ref = cps
            return pcm
        self._pace_ref = ref * 0.75 + cps * 0.25
        ratio = max(0.88, min(1.14, cps / ref))
        if abs(ratio - 1.0) < 0.04:
            return pcm
        try:
            return _stretch_pcm(pcm, ratio)
        except Exception:
            log.warning("pace stretch failed, segment played as-is", exc_info=True)
            return pcm

    async def _play(self, item) -> None:
        if item is None:
            return
        self._seg_ok += 1
        text, pcm = item
        if self.cfg.pace_normalize:
            pcm = self._normalize_pace(text, pcm)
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
