import json
import logging
import re
import time
from contextlib import AsyncExitStack

import httpx

from app.config import settings

log = logging.getLogger(__name__)

ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")

# After the server rejects our key, stop calling it for a while instead of retrying every loop tick.
AUTH_BACKOFF_S = 3600
_auth_blocked_until = 0.0


class AlphaXivError(RuntimeError):
    pass


class AlphaXivAuthError(AlphaXivError):
    pass


def _find_http_error(exc: BaseException) -> httpx.HTTPStatusError | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            found = _find_http_error(sub)
            if found is not None:
                return found
    return None


def _translate(exc: BaseException) -> AlphaXivError | None:
    """Map transport failures (often wrapped in anyio ExceptionGroups) to AlphaXivError; None = re-raise as is."""
    global _auth_blocked_until
    http = _find_http_error(exc)
    if http is not None:
        status = http.response.status_code
        if status in (401, 403):
            if time.monotonic() >= _auth_blocked_until:
                log.error(
                    "alphaXiv rejected the API key (HTTP %d); pausing alphaXiv calls for %ds. "
                    "Check ALPHAXIV_API_KEY.", status, AUTH_BACKOFF_S,
                )
            _auth_blocked_until = time.monotonic() + AUTH_BACKOFF_S
            return AlphaXivAuthError(f"alphaXiv rejected the API key (HTTP {status})")
        return AlphaXivError(f"alphaXiv MCP HTTP {status}")
    if isinstance(exc, ExceptionGroup):
        leaf = exc
        while isinstance(leaf, BaseExceptionGroup):
            leaf = leaf.exceptions[0]
        return AlphaXivError(f"alphaXiv MCP transport failed: {leaf!r}")
    return None


async def _close_stack(stack: AsyncExitStack, exc: BaseException | None) -> bool:
    """Unwind the MCP transport in the task that opened it, passing the in-flight exception through.

    This must run in-task: if the stack is abandoned, anyio's cancel scope leaks a bare CancelledError
    into the caller (killing the worker) and the generator is later finalised in another task.
    """
    try:
        return bool(await stack.__aexit__(type(exc) if exc else None, exc, exc.__traceback__ if exc else None))
    except BaseException as close_exc:
        translated = _translate(close_exc)
        if translated is None:
            raise
        raise translated from close_exc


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
        return bool(settings.alphaxiv_api_key) and time.monotonic() >= _auth_blocked_until

    async def __aenter__(self) -> "AlphaXivClient":
        if not self.api_key:
            raise AlphaXivError("ALPHAXIV_API_KEY is not set")
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError as exc:
            raise AlphaXivError(f"mcp client library unavailable: {exc}") from exc
        stack = AsyncExitStack()
        await stack.__aenter__()
        try:
            read, write, _ = await stack.enter_async_context(
                streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self.api_key}"})
            )
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
        except BaseException as exc:
            # __aexit__ is never called when __aenter__ fails, so unwind here.
            if await _close_stack(stack, exc):
                raise AlphaXivError("alphaXiv MCP session closed during initialize") from exc
            raise
        self._stack, self._session = stack, session
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        stack, self._stack, self._session = self._stack, None, None
        if stack is None:
            return False
        return await _close_stack(stack, exc)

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


# import json
# import logging
# import re
# from contextlib import AsyncExitStack

# from app.config import settings

# log = logging.getLogger(__name__)

# ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")


# class AlphaXivError(RuntimeError):
#     pass


# class AlphaXivClient:
#     """Thin client over AlphaXiv's official MCP server (Streamable HTTP, Bearer API key).

#     Use as an async context manager so one MCP session serves a whole enrichment batch.
#     """

#     def __init__(self, url: str | None = None, api_key: str | None = None):
#         self.url = url or settings.alphaxiv_mcp_url
#         self.api_key = api_key or settings.alphaxiv_api_key
#         self._stack: AsyncExitStack | None = None
#         self._session = None

#     @staticmethod
#     def enabled() -> bool:
#         return bool(settings.alphaxiv_api_key)

#     async def __aenter__(self) -> "AlphaXivClient":
#         if not self.api_key:
#             raise AlphaXivError("ALPHAXIV_API_KEY is not set")
#         try:
#             from mcp import ClientSession
#             from mcp.client.streamable_http import streamablehttp_client
#         except ImportError as exc:
#             raise AlphaXivError(f"mcp client library unavailable: {exc}") from exc
#         self._stack = AsyncExitStack()
#         read, write, _ = await self._stack.enter_async_context(
#             streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self.api_key}"})
#         )
#         self._session = await self._stack.enter_async_context(ClientSession(read, write))
#         await self._session.initialize()
#         return self

#     async def __aexit__(self, *exc) -> None:
#         if self._stack is not None:
#             await self._stack.aclose()
#         self._stack = None
#         self._session = None

#     async def call(self, tool: str, arguments: dict) -> str:
#         if self._session is None:
#             raise AlphaXivError("Client not entered")
#         result = await self._session.call_tool(tool, arguments)
#         text = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "type", "") == "text")
#         if result.isError:
#             raise AlphaXivError(text[:500] or f"{tool} failed")
#         return text

#     async def paper_report(self, arxiv_id: str) -> str:
#         return await self.call("get_paper_content", {"url": f"https://arxiv.org/abs/{arxiv_id}"})

#     async def hot_arxiv_ids(self, limit: int = 200) -> list[str]:
#         raw = await self.call("get_hot_feed", {"limit": limit})
#         return extract_arxiv_ids(raw)


# def extract_arxiv_ids(raw: str) -> list[str]:
#     try:
#         data = json.loads(raw)
#         flat = json.dumps(data)
#     except json.JSONDecodeError:
#         flat = raw
#     return list(dict.fromkeys(m.group(1) for m in ARXIV_ID_RE.finditer(flat)))
