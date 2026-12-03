import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from app.config import settings
from app.services.pdf_figures import crop_figure, download_pdf, list_captions
from app.services.ratelimit import ARXIV_LIMITER

log = logging.getLogger(__name__)

POSITIVE = {
    "architecture": 5.0,
    "overview": 3.5,
    "framework": 3.0,
    "pipeline": 3.0,
    "schematic": 2.5,
    "workflow": 2.5,
    "diagram": 2.0,
    "overall": 2.0,
    "our method": 2.0,
    "our approach": 2.0,
    "proposed": 1.5,
    "illustration": 1.5,
    "method": 1.5,
    "approach": 1.0,
    "how ": 1.0,
    "process": 1.0,
    "procedure": 1.0,
    "flow": 1.0,
    "stage": 1.0,
    "model": 1.0,
    "network": 1.0,
    "system": 1.0,
    "module": 1.0,
}
NEGATIVE = {
    "ablation": -3.0,
    "results": -2.5,
    "accuracy": -2.5,
    "curve": -2.5,
    "prompt": -2.5,
    "comparison": -2.0,
    "performance": -2.0,
    "qualitative": -2.0,
    "plot": -2.0,
    "loss": -1.5,
    "versus": -1.5,
    " vs": -1.5,
    "distribution": -1.5,
    "attention map": -1.5,
    "benchmark": -1.5,
    "case study": -1.5,
    "table": -1.5,
    "visualization": -1.0,
    "examples": -1.0,
    "cases": -1.0,
    "scaling": -1.0,
}
MIN_SCORE = 3.0
MAX_FIRST_TRIES = 6
FALLBACK_MIN_SCORE = 0.5
FALLBACK_WINDOW = 4
MAX_BYTES = 6 * 1024 * 1024
MIN_SVG_CHARS = 400
EXT_BY_TYPE = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/svg+xml": "svg", "image/webp": "webp"}
CAPTION_PREFIX = re.compile(r"^(?:figure|fig\.)\s*(\d+)[a-z]?\s*[:.|]?\s*", re.I)
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XHTML_NS = "http://www.w3.org/1999/xhtml"
MATHML_NS = "http://www.w3.org/1998/Math/MathML"


@dataclass
class FigureResult:
    path: str
    caption: str
    score: float


@dataclass
class FigureCandidate:
    number: int
    score: float
    kind: str
    caption: str
    label: int | None = None
    src: str = ""
    urls: list[str] = field(default_factory=list)
    svg: str | None = None
    skip: str | None = None


def score_caption(caption: str, number: int) -> float:
    text = caption.lower()
    score = sum(w for k, w in POSITIVE.items() if k in text) + sum(w for k, w in NEGATIVE.items() if k in text)
    return score + max(0.0, 2.0 - 0.5 * number)


def _safe_name(arxiv_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", arxiv_id)


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _resolve(page_url: str, base_href: str | None, src: str) -> list[str]:
    """arXiv HTML uses two relative-path conventions; try the browser-correct one first, then the other."""
    page = urljoin(page_url, base_href) if base_href else page_url
    return list(dict.fromkeys([urljoin(page, src), urljoin(page.rstrip("/") + "/", src)]))


def _standalone_svg(svg: Tag) -> str:
    """Turn an inline LaTeXML/TikZ <svg> into a self-contained file an <img> can render."""
    svg = BeautifulSoup(str(svg), "html5lib").find("svg")
    svg["xmlns"] = SVG_NS
    svg["xmlns:xlink"] = XLINK_NS
    for fo in svg.find_all("foreignObject"):
        for child in fo.find_all(recursive=False):
            child["xmlns"] = XHTML_NS
    for math in svg.find_all("math"):
        math["xmlns"] = MATHML_NS
    if not svg.get("viewBox") and _int(svg.get("width")) and _int(svg.get("height")):
        svg["viewBox"] = f"0 0 {svg['width']} {svg['height']}"
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + str(svg)


async def fetch_candidates(http: httpx.AsyncClient, arxiv_id: str, version: int) -> list[FigureCandidate] | None:
    async with ARXIV_LIMITER.slot():
        resp = await http.get(f"https://arxiv.org/html/{arxiv_id}v{version}", timeout=45)
    if resp.status_code == 404 or "text/html" not in resp.headers.get("content-type", ""):
        return None
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html5lib")
    base_tag = soup.find("base", href=True)
    base_href = base_tag["href"] if base_tag else None

    out: list[FigureCandidate] = []
    number = 0
    for fig in soup.find_all("figure"):
        if fig.find_parent("figure") is not None:
            continue
        is_table = "ltx_table" in (fig.get("class") or [])
        cap_el = fig.find("figcaption")
        raw = " ".join(cap_el.get_text(" ").split()) if cap_el else ""
        m = CAPTION_PREFIX.match(raw)
        label = int(m.group(1)) if m else None
        caption = CAPTION_PREFIX.sub("", raw)
        pos = label - 1 if label else number
        cand = FigureCandidate(number=number, score=score_caption(caption, pos), kind="none", caption=caption, label=label)
        number += 1

        img = next((i for i in fig.find_all("img") if i.get("src") and not i["src"].startswith("data:")), None)
        svg = next((s for s in fig.find_all("svg") if s.find_parent("figcaption") is None), None)
        if img is not None:
            width = _int(img.get("width"))
            cand.kind, cand.src = "img", img["src"]
            cand.urls = _resolve(str(resp.url), base_href, img["src"])
            if width is not None and width < 120:
                cand.skip = f"image too small ({width}px)"
        elif svg is not None:
            markup = _standalone_svg(svg)
            cand.kind, cand.svg = "svg", markup
            if len(markup) < MIN_SVG_CHARS:
                cand.skip = "svg too small"
            elif len(markup.encode()) > MAX_BYTES:
                cand.skip = "svg too large"
        elif is_table:
            cand.skip = "text table (HTML markup, not an image)"
        elif label is not None:
            cand.kind = "pdf"
        else:
            cand.skip = "no image in HTML and no 'Figure N' label (algorithm/listing)"
        out.append(cand)
    return out


def choose_order(candidates: list[FigureCandidate]) -> list[FigureCandidate]:
    """FIGURE_STRATEGY=first: figures in page order. =architecture: best architecture-like caption first."""
    usable = [c for c in candidates if c.skip is None]
    if settings.figure_strategy != "architecture":
        return usable[:MAX_FIRST_TRIES]
    strong = sorted((c for c in usable if c.score >= MIN_SCORE), key=lambda c: (-c.score, c.number))
    if strong:
        return strong[:3]
    early = [
        c for c in usable
        if ((c.label - 1) if c.label else c.number) < FALLBACK_WINDOW and c.score >= FALLBACK_MIN_SCORE
    ]
    return sorted(early, key=lambda c: (-c.score, c.number))[:2]


async def _download(http: httpx.AsyncClient, url: str) -> tuple[bytes, str] | None:
    async with ARXIV_LIMITER.slot():
        resp = await http.get(url, timeout=45)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    ext = EXT_BY_TYPE.get(resp.headers.get("content-type", "").split(";")[0].strip())
    if ext is None or len(resp.content) > MAX_BYTES:
        return None
    return resp.content, ext


def _store(arxiv_id: str, data: bytes, ext: str) -> str:
    rel = f"figures/{_safe_name(arxiv_id)}.{ext}"
    dest = Path(settings.media_dir) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    for stale in dest.parent.glob(f"{_safe_name(arxiv_id)}.*"):
        if stale != dest:
            stale.unlink(missing_ok=True)
    dest.write_bytes(data)
    return rel


def pdf_candidates(pdf_bytes: bytes) -> list[FigureCandidate]:
    return [
        FigureCandidate(number=c.label - 1, score=score_caption(c.caption, c.label - 1), kind="pdf",
                        caption=c.caption, label=c.label)
        for c in list_captions(pdf_bytes)
    ]


class _LazyPdf:
    def __init__(self, http: httpx.AsyncClient, arxiv_id: str, version: int):
        self.http, self.arxiv_id, self.version = http, arxiv_id, version
        self._data: bytes | None = None
        self._tried = False

    async def get(self) -> bytes | None:
        if not self._tried:
            self._tried = True
            self._data = await download_pdf(self.http, self.arxiv_id, self.version)
        return self._data


async def extract_architecture_figure(http: httpx.AsyncClient, arxiv_id: str, version: int) -> FigureResult | None:
    """HTML figures first (images, inline SVG); figures missing from the HTML are cropped from the PDF."""
    pdf = _LazyPdf(http, arxiv_id, version)
    candidates = await fetch_candidates(http, arxiv_id, version)
    if candidates is None:
        data = await pdf.get()
        if data is None:
            return None
        candidates = await asyncio.to_thread(pdf_candidates, data)

    for cand in choose_order(candidates):
        if cand.kind == "svg" and cand.svg:
            rel = _store(arxiv_id, cand.svg.encode(), "svg")
            return FigureResult(path=rel, caption=cand.caption[:400], score=cand.score)
        if cand.kind == "pdf" and cand.label is not None:
            data = await pdf.get()
            if data is None:
                continue
            crop = await asyncio.to_thread(crop_figure, data, cand.label)
            if crop.png is None:
                log.info("could not crop Figure %s from PDF of %s: %s", cand.label, arxiv_id, crop.reason)
                continue
            rel = _store(arxiv_id, crop.png, "png")
            return FigureResult(path=rel, caption=cand.caption[:400], score=cand.score)
        for url in cand.urls:
            got = await _download(http, url)
            if got is None:
                log.info("figure image unavailable for %s: %s", arxiv_id, url)
                continue
            rel = _store(arxiv_id, *got)
            return FigureResult(path=rel, caption=cand.caption[:400], score=cand.score)
    return None
