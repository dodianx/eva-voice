"""GLM 文本对话（智谱 chat completions）。

实测记录（2026-12-09）：沙箱环境 httpx 走代理会报 Invalid port，
requests 正常，故用 requests + asyncio.to_thread / 异步迭代桥接。

两种模式：
- complete()：非流式，等全文（保留作回退）。
- stream()：流式 SSE，逐段 yield 文本增量；级联会话用它实现
  「LLM 边生成、TTS 边合成」，首句音频不必等全文生成完。
"""
import asyncio
import json

import requests


class GlmChat:
    """OpenAI 兼容 chat completions 客户端（类名沿用历史）。

    供应商由 config 的 llm_base_url / llm_api_key / llm_model 决定：
    智谱 GLM-4-Flash（默认）或 DeepSeek deepseek-chat（2026-12-11 切换）。
    两家请求/流式 SSE 格式一致，故同一套代码通用。
    """

    def __init__(self, api_key: str, model: str = "glm-4-flash",
                 url: str = "https://open.bigmodel.cn/api/paas/v4/chat/completions"):
        self.api_key = api_key
        self.model = model
        self.url = url
        self.session = requests.Session()  # 连接复用，省去每次 TLS 握手

    async def complete(self, messages: list[dict], max_tokens: int = 160) -> str:
        """非流式整段生成。同步 requests 放到线程里跑，避免阻塞事件循环。

        2026-12-10 教训：此前 complete 是同步方法，cascade 里两处
        `await self.llm.complete(...)`（流式失败回退、长期记忆总结）
        都会 TypeError，只是回退路径很少触发才一直没暴露。
        """
        return await asyncio.to_thread(self._complete_sync, messages, max_tokens)

    def _complete_sync(self, messages: list[dict], max_tokens: int = 160) -> str:
        resp = self.session.post(
            self.url,
            json={"model": self.model, "messages": messages,
                  "temperature": 0.8, "max_tokens": max_tokens},
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()

    async def stream(self, messages: list[dict], max_tokens: int = 160):
        """异步生成器：逐段产出回复文本增量。"""
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def _produce():
            try:
                with self.session.post(
                    self.url,
                    json={"model": self.model, "messages": messages,
                          "temperature": 0.8, "max_tokens": max_tokens,
                          "stream": True},
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=30, stream=True,
                ) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines(decode_unicode=True):
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = (json.loads(data)["choices"][0]
                                     .get("delta", {}).get("content") or "")
                        except Exception:
                            continue
                        if delta:
                            loop.call_soon_threadsafe(queue.put_nowait, delta)
            except Exception as exc:  # noqa: BLE001
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        fut = loop.run_in_executor(None, _produce)
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            await asyncio.gather(fut, return_exceptions=True)
