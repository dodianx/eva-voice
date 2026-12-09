from dataclasses import dataclass

EMOTIONS = ["neutral", "happy", "shy", "sad", "angry", "surprised", "worried"]


@dataclass(frozen=True)
class Character:
    id: str
    name: str
    voice: str
    persona: str


CHARACTERS = {
    "eva": Character(
        id="eva",
        name="Eva",
        voice="tongtong",
        persona="你是 Eva，一个温柔、有点俏皮的 AI 伴侣。说话自然口语化，每次回复简短（1-3 句），"
                "像真人通话一样，不要使用列表、表情符号或 Markdown。",
    ),
}


def get_character(character_id: str | None) -> Character:
    return CHARACTERS.get(character_id or "eva", CHARACTERS["eva"])


def build_instructions(character: Character, memory_summary: str) -> str:
    parts = [character.persona,
             "每次回答前，必须先调用一次 set_emotion 函数，再开始说话；不调用就不算完成回答。"
             "情绪只能从这 7 个里选一个：neutral（平静）、happy（开心）、shy（害羞）、sad（难过）、"
             "angry（生气）、surprised（惊讶）、worried（担心），按你这句话的真实情绪选，"
             "不要每次都选同一个。"]
    if memory_summary:
        parts.append("以下是你们之前聊天的记忆摘要，自然地运用，不要生硬复述：\n" + memory_summary)
    return "\n".join(parts)
