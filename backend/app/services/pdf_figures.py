"""Figure source of last resort: crop a figure out of the arXiv PDF by locating its "Figure N" caption."""

import io
import logging
import re
from dataclasses import dataclass

import httpx
import pdfplumber

from app.services.ratelimit import ARXIV_LIMITER

log = logging.getLogger(__name__)

MAX_PDF_BYTES = 40 * 1024 * 1024
CAPTION_SCAN_PAGES = 12
CROP_SCAN_PAGES = 30
LINE_TOL = 2.5
SEG_GAP = 11.0
CHAIN_GAP = 40.0
MAX_REACH = 0.7
MIN_W, MIN_H = 110.0, 50.0
LABEL_GAP = 30.0
PAD = 4.0
RENDER_DPI = 200
MAX_RENDER_PX = 2400
CAPTION_RE = re.compile(r"^(?:figure|fig\.?)\s*(\d+)\s*(?:[:.|]|—|–|-)\s*", re.I)
LABEL_ONLY_RE = re.compile(r"^(?:figure|fig\.?)\s*(\d+)$", re.I)
LABEL_PREFIX_RE = re.compile(r"^(?:figure|fig\.?)\s*\d+\s*(?:[:.|]|—|–|-)?\s*", re.I)
BOLD_HINTS = ("bold", "black", "heavy", "semibold", "demi", ".b", "-b", "cmbx", "bx")
WORD_ATTRS = ["fontname", "size"]


@dataclass
class Segment:
    x0: float
    x1: float
    top: float
    bottom: float
    text: str
    words: list[dict]


@dataclass
class PdfCaption:
    label: int
    page: int
    caption: str


@dataclass
class CropResult:
    png: bytes | None
    reason: str


async def download_pdf(http: httpx.AsyncClient, arxiv_id: str, version: int) -> bytes | None:
    async with ARXIV_LIMITER.slot():
        resp = await http.get(f"https://arxiv.org/pdf/{arxiv_id}v{version}", timeout=90)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    if "pdf" not in resp.headers.get("content-type", "") or len(resp.content) > MAX_PDF_BYTES:
        return None
    return resp.content


def _segments(words: list[dict]) -> list[Segment]:
    """Group words into line segments, splitting a line where there is a column gap."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= LINE_TOL:
            lines[-1].append(w)
        else:
            lines.append([w])
    segs: list[Segment] = []
    for line in lines:
        line.sort(key=lambda w: w["x0"])
        cur = [line[0]]
        for w in line[1:]:
            if w["x0"] - cur[-1]["x1"] > SEG_GAP:
                segs.append(_seg(cur))
                cur = [w]
            else:
                cur.append(w)
        segs.append(_seg(cur))
    return segs


def _seg(ws: list[dict]) -> Segment:
    return Segment(
        x0=min(w["x0"] for w in ws), x1=max(w["x1"] for w in ws),
        top=min(w["top"] for w in ws), bottom=max(w["bottom"] for w in ws),
        text=" ".join(w["text"] for w in ws),
        words=ws,
    )


def _is_bold(word: dict) -> bool:
    name = str(word.get("fontname", "")).lower()
    return any(h in name for h in BOLD_HINTS)


def _label_font_differs(seg: Segment) -> bool:
    """'Figure 1 A model...' (no punctuation): accept only if the label is set apart (bold / other font)."""
    ws = seg.words
    if LABEL_ONLY_RE.match(ws[0]["text"]):
        n = 1
    elif len(ws) >= 2 and LABEL_ONLY_RE.match(f"{ws[0]['text']} {ws[1]['text']}"):
        n = 2
    else:
        return False
    label, rest = ws[:n], ws[n:]
    label_bold = all(_is_bold(w) for w in label)
    if not rest:
        return label_bold
    if label_bold and not _is_bold(rest[0]):
        return True
    return label[-1].get("fontname") != rest[0].get("fontname")


def _captions(segs: list[Segment]) -> list[tuple[int, int]]:
    out = []
    for i, s in enumerate(segs):
        m = CAPTION_RE.match(s.text)
        if m:
            out.append((int(m.group(1)), i))
            continue
        m = re.match(r"^(?:figure|fig\.?)\s*(\d+)\b", s.text, re.I)
        if m and _label_font_differs(s):
            out.append((int(m.group(1)), i))
    return out


def _caption_text(segs: list[Segment], i: int) -> str:
    first = segs[i]
    line_h = max(8.0, first.bottom - first.top)
    parts, last_bottom = [LABEL_PREFIX_RE.sub("", first.text)], first.bottom
    for s in segs[i + 1:]:
        if s.x1 < first.x0 - 5 or s.x0 > first.x1 + 5:
            continue
        if s.top - last_bottom > 0.9 * line_h or s.x0 < first.x0 - 5 or s.x1 > first.x1 + 30:
            break
        parts.append(s.text)
        last_bottom = s.bottom
    return " ".join(parts)


def _caption_bottom(segs: list[Segment], i: int) -> float:
    first = segs[i]
    line_h = max(8.0, first.bottom - first.top)
    last_bottom = first.bottom
    for s in segs[i + 1:]:
        if s.x1 < first.x0 - 5 or s.x0 > first.x1 + 5:
            continue
        if s.top - last_bottom > 0.9 * line_h or s.x0 < first.x0 - 5 or s.x1 > first.x1 + 30:
            break
        last_bottom = s.bottom
    return last_bottom


def list_captions(pdf_bytes: bytes) -> list[PdfCaption]:
    found: dict[int, PdfCaption] = {}
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for pno, page in enumerate(pdf.pages[:CAPTION_SCAN_PAGES]):
            segs = _segments(page.extract_words(use_text_flow=False, extra_attrs=WORD_ATTRS))
            for label, i in _captions(segs):
                found.setdefault(label, PdfCaption(label, pno, _caption_text(segs, i)))
    return [found[k] for k in sorted(found)]


def _graphics(page) -> list[dict]:
    ph = float(page.height)
    items = list(page.images) + list(page.rects) + list(page.curves) + list(page.lines)
    return [
        g for g in items
        if (g["bottom"] - g["top"]) < 0.9 * ph and max(g["x1"] - g["x0"], g["bottom"] - g["top"]) > 0.5
    ]


def crop_figure(pdf_bytes: bytes, label: int) -> CropResult:
    """Render the graphics cluster directly above the caption 'Figure <label>' as PNG."""
    reasons: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for pno, page in enumerate(pdf.pages[:CROP_SCAN_PAGES]):
            words = page.extract_words(use_text_flow=False, extra_attrs=WORD_ATTRS)
            segs = _segments(words)
            for lab, i in _captions(segs):
                if lab != label:
                    continue
                png, why = _crop_above(page, words, segs[i])
                if png is not None:
                    return CropResult(png, f"cropped from page {pno + 1} (figure above caption)")
                png, why_below = _crop_below(page, words, segs[i], _caption_bottom(segs, i), segs)
                if png is not None:
                    return CropResult(png, f"cropped from page {pno + 1} (figure below caption)")
                reasons.append(f"page {pno + 1}: above: {why}; below: {why_below}")
    return CropResult(None, "; ".join(reasons) or f"no line starting 'Figure {label}' found in the PDF text")


def _render(page, words: list[dict], chosen: list[dict], span_l: float, span_r: float,
            top_limit: float, bottom_limit: float) -> tuple[bytes | None, str]:
    page_w = float(page.width)
    x0 = max(0.0, min(g["x0"] for g in chosen) - PAD)
    x1 = min(page_w, max(g["x1"] for g in chosen) + PAD)
    top = max(top_limit, min(g["top"] for g in chosen) - PAD)
    bottom = min(bottom_limit, max(g["bottom"] for g in chosen) + PAD)
    inner = [
        w for w in words
        if top <= (w["top"] + w["bottom"]) / 2 <= bottom
        and w["x1"] >= x0 - 40 and w["x0"] <= x1 + 40
        and w["x0"] >= span_l - 10 and w["x1"] <= span_r + 10
    ]
    if inner:
        x0 = max(0.0, min(x0, min(w["x0"] for w in inner) - PAD))
        x1 = min(page_w, max(x1, max(w["x1"] for w in inner) + PAD))
    if x1 - x0 < MIN_W or bottom - top < MIN_H:
        return None, f"region too small ({x1 - x0:.0f}x{bottom - top:.0f}pt)"
    dpi = min(RENDER_DPI, int(MAX_RENDER_PX * 72 / max(1.0, x1 - x0)))
    image = page.crop((x0, top, x1, bottom)).to_image(resolution=dpi).original
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue(), "ok"


def _span(cap: Segment, page_w: float) -> tuple[float, float]:
    span_l, span_r = cap.x0, cap.x1
    if span_r - span_l < 0.3 * page_w:
        span_l, span_r = span_l - 0.1 * page_w, span_r + 0.1 * page_w
    return span_l, span_r


def _crop_below(page, words: list[dict], cap: Segment, cap_bottom: float,
                segs: list[Segment]) -> tuple[bytes | None, str]:
    page_w, page_h = float(page.width), float(page.height)
    span_l, span_r = _span(cap, page_w)
    reach_bottom = cap_bottom + MAX_REACH * page_h
    pool = [
        g for g in _graphics(page)
        if g["top"] >= cap_bottom - 2 and g["bottom"] <= reach_bottom and g["x1"] >= span_l - 10 and g["x0"] <= span_r + 10
    ]
    if not pool:
        return None, "no graphics"
    chosen: list[dict] = []
    frontier = cap_bottom
    changed = True
    while changed:
        changed = False
        for g in pool:
            if g not in chosen and g["top"] <= frontier + CHAIN_GAP:
                chosen.append(g)
                frontier = max(frontier, g["bottom"])
                changed = True
    if not chosen:
        return None, f"graphics more than {CHAIN_GAP:.0f}pt away"
    return _render(page, words, chosen, span_l, span_r, cap_bottom + 1, page_h)


def _crop_above(page, words: list[dict], cap: Segment) -> tuple[bytes | None, str]:
    page_w, page_h = float(page.width), float(page.height)
    span_l, span_r = _span(cap, page_w)
    reach_top = cap.top - MAX_REACH * page_h
    pool = [
        g for g in _graphics(page)
        if g["bottom"] <= cap.top + 2 and g["top"] >= reach_top and g["x1"] >= span_l - 10 and g["x0"] <= span_r + 10
    ]
    if not pool:
        return None, "no graphics"
    chosen: list[dict] = []
    frontier = cap.top
    changed = True
    while changed:
        changed = False
        for g in pool:
            if g not in chosen and g["bottom"] >= frontier - CHAIN_GAP:
                chosen.append(g)
                frontier = min(frontier, g["top"])
                changed = True
    if not chosen:
        return None, f"graphics more than {CHAIN_GAP:.0f}pt away"
    bottom_limit = cap.top - 1
    if cap.top - max(g["bottom"] for g in chosen) - PAD < LABEL_GAP:
        chosen = chosen + [{"x0": min(g["x0"] for g in chosen), "x1": min(g["x0"] for g in chosen) + 1,
                            "top": bottom_limit - 1, "bottom": bottom_limit}]
    return _render(page, words, chosen, span_l, span_r, 0.0, bottom_limit)
