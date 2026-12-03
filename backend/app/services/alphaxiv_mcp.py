import json
import logging
import re
from contextlib import AsyncExitStack

from app.config import settings

log = logging.getLogger(__name__)

ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")


class AlphaXivError(RuntimeError):
    pass


class AlphaXivClient:
    """Thin client over AlphaXiv's official MCP server (Streamable HTTP, Bearer API key).

    Use as an async context manager so one MCP session serves a whole enrichment batch.
    """

    def __init__(self, url: str | None = None, api_key: str | None = None):
        self.url = url or settings.alphaxiv_mcp_url
        self.api_key = api_key or settings.alphaxiv_api_key
        self._stack: AsyncExitStack | None = None
        self._session = None

    @staticmethod
    def enabled() -> bool:
        return bool(settings.alphaxiv_api_key)

    async def __aenter__(self) -> "AlphaXivClient":
        if not self.api_key:
            raise AlphaXivError("ALPHAXIV_API_KEY is not set")
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError as exc:
            raise AlphaXivError(f"mcp client library unavailable: {exc}") from exc
        self._stack = AsyncExitStack()
        read, write, _ = await self._stack.enter_async_context(
            streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self.api_key}"})
        )
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = None
        self._session = None

    async def call(self, tool: str, arguments: dict) -> str:
        if self._session is None:
            raise AlphaXivError("Client not entered")
        result = await self._session.call_tool(tool, arguments)
        text = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "type", "") == "text")
        if result.isError:
            raise AlphaXivError(text[:500] or f"{tool} failed")
        return text

    async def paper_report(self, arxiv_id: str) -> str:
        return await self.call("get_paper_content", {"url": f"https://arxiv.org/abs/{arxiv_id}"})

    async def hot_arxiv_ids(self, limit: int = 200) -> list[str]:
        raw = await self.call("get_hot_feed", {"limit": limit})
        return extract_arxiv_ids(raw)


def extract_arxiv_ids(raw: str) -> list[str]:
    try:
        data = json.loads(raw)
        flat = json.dumps(data)
    except json.JSONDecodeError:
        flat = raw
    return list(dict.fromkeys(m.group(1) for m in ARXIV_ID_RE.finditer(flat)))
