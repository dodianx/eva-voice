"""文本大模型客户端（级联模式的大脑）：智谱 GLM-4-Flash 对话。

2026-12-09 沙箱实测：POST https://open.bigmodel.cn/api/paas/v4/chat/completions。
用 requests 而非 httpx：沙箱/Termux 的代理环境下 requests 更稳；
回复按产品设定只有 1-3 句，非流式整段返回的延迟可接受（实测约 1-2 秒），
合成环节再逐句切分播报。同步调用放线程里执行，不阻塞事件循环。
"""
import asyncio
import logging

import requests

log = logging.getLogger("llm")

CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"


class GlmChat:
    def __init__(self, api_key: str, model: str = "glm-4-flash"):
        self.api_key = api_key
        self.model = model

    def _complete_sync(self, messages: list[dict]) -> str:
        resp = requests.post(
            CHAT_URL,
            json={"model": self.model, "messages": messages},
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    async def complete(self, messages: list[dict]) -> str:
        return await asyncio.to_thread(self._complete_sync, messages)
