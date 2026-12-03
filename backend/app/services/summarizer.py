import logging
import re

from anthropic import AsyncAnthropic

from app.config import settings

log = logging.getLogger(__name__)

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")
CUE_WORDS = ("we propose", "we introduce", "we present", "our method", "our approach", "outperform",
             "achieve", "state-of-the-art", "improv", "novel", "framework", "architecture")

SYSTEM = (
    "You write the short blurb shown on a full-screen research-paper card in a scrolling feed. "
    "Write 2-3 plain sentences, at most 70 words total: the problem, the key method or architectural idea, "
    "and the headline result with numbers if the source states them. No hype, no markdown, "
    "do not start with 'This paper'. Output only the blurb."
)

_client: AsyncAnthropic | None = None


def word_count(text: str) -> int:
    return len(text.split())


def needs_summary(abstract: str) -> bool:
    return word_count(abstract) > settings.summary_word_threshold


def extractive_summary(text: str, max_words: int = 75) -> str:
    sentences = [s.strip() for s in SENT_SPLIT.split(text) if s.strip()]
    if not sentences:
        return text
    scored = []
    for i, s in enumerate(sentences):
        low = s.lower()
        score = (2.0 if i == 0 else 0.0) + sum(1.0 for c in CUE_WORDS if c in low) - 0.05 * i
        scored.append((score, i, s))
    chosen, words = [], 0
    for _, i, s in sorted(scored, key=lambda t: (-t[0], t[1])):
        w = word_count(s)
        if chosen and words + w > max_words:
            continue
        chosen.append((i, s))
        words += w
        if words >= max_words * 0.8:
            break
    return " ".join(s for _, s in sorted(chosen))


MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
MD_BULLET = re.compile(r"^(?:[-*\u2022]|\d+[.)])\s+")
MD_EMPHASIS = re.compile(r"[*_`]+")
REPORT_SKIP_PREFIXES = ("#", "|", "```", ">", "<")


def report_prose(report: str, max_words: int = 260) -> str:
    """Strip an alphaXiv markdown report down to its opening prose paragraphs."""
    kept: list[str] = []
    words = 0
    for raw in report.splitlines():
        line = raw.strip()
        if not line or line.startswith(REPORT_SKIP_PREFIXES):
            continue
        line = MD_IMAGE.sub("", line)
        line = MD_LINK.sub(r"\1", line)
        line = MD_BULLET.sub("", line)
        line = MD_EMPHASIS.sub("", line).strip()
        if word_count(line) < 8:
            continue
        kept.append(line)
        words += word_count(line)
        if words >= max_words:
            break
    return " ".join(kept)


HYPHEN_BREAK = re.compile(r"[a-z]- [a-z]")


def looks_like_report(report: str, title: str) -> bool:
    """alphaXiv sometimes returns the paper's raw extracted text instead of an AI report; reject that."""
    head = report[:4000]
    has_heading = any(line.lstrip().startswith("#") for line in head.splitlines())
    hyphen_breaks = len(HYPHEN_BREAK.findall(head))
    starts_with_title = " ".join(head.split()[:12]).lower().startswith(" ".join(title.split()[:6]).lower())
    return has_heading and hyphen_breaks < 2 and not starts_with_title


def summary_from_report(report: str, title: str = "") -> str | None:
    if not looks_like_report(report, title):
        return None
    prose = report_prose(report)
    if word_count(prose) < 40 or len(HYPHEN_BREAK.findall(prose)) >= 2:
        return None
    if title and title.lower()[:40] in prose.lower()[:200]:
        return None
    return extractive_summary(prose, max_words=70)


def _llm() -> AsyncAnthropic | None:
    global _client
    if _client is None and settings.anthropic_api_key:
        _client = AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=40.0, max_retries=2)
    return _client


async def summarize(title: str, abstract: str, report: str | None) -> tuple[str, str]:
    """Return (summary_text, source). Called once per paper by the enrichment worker."""
    client = _llm()
    if client is not None:
        context = f"Title: {title}\n\nAbstract:\n{abstract}"
        if report:
            context += f"\n\nAI report on the full paper (from alphaXiv):\n{report[:12000]}"
        try:
            resp = await client.messages.create(
                model=settings.summary_model,
                max_tokens=300,
                system=SYSTEM,
                messages=[{"role": "user", "content": context}],
            )
            text = " ".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
            if text:
                return text, ("alphaxiv+llm" if report else "llm")
        except Exception as exc:
            log.warning("LLM summary failed for %r: %s", title[:60], exc)
    if report:
        text = summary_from_report(report, title)
        if text:
            return text, "alphaxiv"
    return extractive_summary(abstract), "extractive"
