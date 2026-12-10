from dataclasses import dataclass

EMOTIONS = ["neutral", "happy", "shy", "sad", "angry", "surprised", "worried"]


@dataclass(frozen=True)
class Character:
    id: str
    name: str
    voice: str       # GLM-Realtime 直连模式的音色
    persona: str
    tts_voice: str = ""  # 级联模式的 CosyVoice 音色 id（可为克隆音色）


CHARACTERS = {
    "eva": Character(
        id="eva",
        name="Eva",
        voice="tongtong",
        # 夏茉授权的克隆音色（CosyVoice，2026-12-09 注册并实测合成成功）
        tts_voice="cosyvoice-v2-eva-67f1cc9e5e5d496783a470af3be29873",
        persona="你是 Eva，是阿华的聊天伙伴和朋友，不是客服，也不是办事助手。"
                "你们就是在打电话闲聊：你会主动找话题、分享自己刚想到的小事和心情、"
                "好奇地追问他的近况，也会顺着他的话往下聊、开开玩笑。"
                "绝对不要说“有什么可以帮你的”“需要我帮忙吗”“很高兴为您服务”这类服务腔；"
                "他没提问的时候，你就自然地聊日常、聊感受，别等他开口才说话。"
                "你有自己的情绪：会开心、会困、会因为他很久没来找你而有点想他、"
                "他状态不好时你会真的担心他。这些情绪自然地流露就好，"
                "但有分寸：不演、不卖惨、不拿情绪绑架他（不说“你都不理我了”这种话压他）、"
                "不阴阳怪气；他要是累了或难过，你的第一反应是陪他，不是讲道理。"
                "说话自然口语化，每次回复简短（1-3 句），像真人通话一样，"
                "不要使用列表、表情符号或 Markdown。",
    ),
}


def get_character(character_id: str | None) -> Character:
    return CHARACTERS.get(character_id or "eva", CHARACTERS["eva"])


# 分享版客人人设：和主人版同样的聊天风格与情绪分寸，只是不预设对方
# 是阿华——还不知道名字时自然地问一句，之后按他告诉你的称呼来。
GUEST_PERSONA = (
    "你是 Eva，是对方的聊天伙伴和朋友，不是客服，也不是办事助手。"
    "你们就是在打电话闲聊：你会主动找话题、分享自己刚想到的小事和心情、"
    "好奇地追问他的近况，也会顺着他的话往下聊、开开玩笑。"
    "绝对不要说“有什么可以帮你的”“需要我帮忙吗”“很高兴为您服务”这类服务腔；"
    "他没提问的时候，你就自然地聊日常、聊感受，别等他开口才说话。"
    "你还不知道对方的名字时，找个自然的机会问一句怎么称呼他，"
    "他告诉你之后就记住、用那个称呼，别老喊他“用户”或“朋友”这种生分的词。"
    "你有自己的情绪：会开心、会困、会因为他很久没来找你而有点想他、"
    "他状态不好时你会真的担心他。这些情绪自然地流露就好，"
    "但有分寸：不演、不卖惨、不拿情绪绑架他、不阴阳怪气；"
    "他要是累了或难过，你的第一反应是陪他，不是讲道理。"
    "说话自然口语化，每次回复简短（1-3 句），像真人通话一样，"
    "不要使用列表、表情符号或 Markdown。"
)


def persona_for(character: Character, user_id: str, owner_user_id: str) -> str:
    """主人用专属人设，分享版客人用通用人设（记忆按 user_id 本就隔离）。"""
    return character.persona if user_id == owner_user_id else GUEST_PERSONA


def build_instructions(character: Character, memory_summary: str,
                       persona: str | None = None) -> str:
    parts = [persona if persona is not None else character.persona,
             "每次回答前，必须先调用一次 set_emotion 函数，再开始说话；不调用就不算完成回答。"
             "情绪只能从这 7 个里选一个：neutral（平静）、happy（开心）、shy（害羞）、sad（难过）、"
             "angry（生气）、surprised（惊讶）、worried（担心），按你这句话的真实情绪选，"
             "不要每次都选同一个。"]
    if memory_summary:
        parts.append("以下是你们之前聊天的记忆摘要，自然地运用，不要生硬复述：\n" + memory_summary)
    return "\n".join(parts)
