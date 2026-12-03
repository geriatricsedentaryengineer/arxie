import asyncio
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from app.services.ratelimit import ARXIV_LIMITER
from app.services.text import clean_latex

log = logging.getLogger(__name__)

API_URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
ID_RE = re.compile(r"arxiv\.org/abs/(?P<id>.+?)(?:v(?P<v>\d+))?$")
RETRYABLE = {429, 500, 502, 503, 504}


@dataclass
class ArxivPaper:
    arxiv_id: str
    version: int
    title: str
    abstract: str
    authors: list[str]
    primary_category: str
    categories: list[str]
    comment: str | None
    published_at: datetime
    updated_at: datetime


@dataclass
class ArxivPage:
    total_results: int
    papers: list[ArxivPaper] = field(default_factory=list)


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def _parse_dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def parse_feed(xml_text: str) -> ArxivPage:
    root = ET.fromstring(xml_text)
    total_el = root.find(f"{OPENSEARCH}totalResults")
    total = int(total_el.text) if total_el is not None and total_el.text else 0
    papers: list[ArxivPaper] = []
    for entry in root.findall(f"{ATOM}entry"):
        raw_id = _clean(entry.findtext(f"{ATOM}id"))
        m = ID_RE.search(raw_id)
        if not m or "api/errors" in raw_id:
            continue
        primary_el = entry.find(f"{ARXIV}primary_category")
        cats = [c.get("term") for c in entry.findall(f"{ATOM}category") if c.get("term")]
        primary = primary_el.get("term") if primary_el is not None else (cats[0] if cats else "unknown")
        papers.append(
            ArxivPaper(
                arxiv_id=m.group("id"),
                version=int(m.group("v") or 1),
                title=clean_latex(_clean(entry.findtext(f"{ATOM}title"))),
                abstract=clean_latex(_clean(entry.findtext(f"{ATOM}summary"))),
                authors=[_clean(a.findtext(f"{ATOM}name")) for a in entry.findall(f"{ATOM}author")],
                primary_category=primary,
                categories=list(dict.fromkeys([primary, *cats])),
                comment=_clean(entry.findtext(f"{ARXIV}comment")) or None,
                published_at=_parse_dt(entry.findtext(f"{ATOM}published")),
                updated_at=_parse_dt(entry.findtext(f"{ATOM}updated")),
            )
        )
    return ArxivPage(total_results=total, papers=papers)


class ArxivClient:
    """All calls share ARXIV_LIMITER: one connection, >=3s between requests, per arXiv API terms."""

    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def _get(self, params: dict) -> str:
        for attempt in range(6):
            async with ARXIV_LIMITER.slot():
                resp = await self.http.get(API_URL, params=params, timeout=60)
            if resp.status_code == 200:
                return resp.text
            if resp.status_code in RETRYABLE:
                retry_after = resp.headers.get("Retry-After", "")
                wait = float(retry_after) if retry_after.isdigit() else min(120.0, 5.0 * 2**attempt)
                log.warning("arXiv %s, retrying in %.0fs", resp.status_code, wait)
                await asyncio.sleep(wait)
                continue
            resp.raise_for_status()
        raise RuntimeError("arXiv API kept failing")

    async def list_category(self, category: str, start: int, max_results: int) -> ArxivPage:
        params = {
            "search_query": f"cat:{category}",
            "start": start,
            "max_results": max_results,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
        page = parse_feed(await self._get(params))
        if not page.papers and page.total_results > start:
            await asyncio.sleep(10)
            page = parse_feed(await self._get(params))
        return page

    async def fetch_by_ids(self, arxiv_ids: list[str]) -> list[ArxivPaper]:
        out: list[ArxivPaper] = []
        for i in range(0, len(arxiv_ids), 50):
            chunk = arxiv_ids[i : i + 50]
            page = parse_feed(await self._get({"id_list": ",".join(chunk), "max_results": len(chunk)}))
            out.extend(page.papers)
        return out
