import argparse
import asyncio
import re
from pathlib import Path

import httpx

from app.config import settings
from app.services.figures import choose_order, fetch_candidates, pdf_candidates
from app.services.pdf_figures import crop_figure, download_pdf

ID_RE = re.compile(r"^(?P<id>.+?)(?:v(?P<v>\d+))?$")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Show how the figure extractor scores an arXiv paper")
    parser.add_argument("arxiv_id", help="e.g. 2612.03092 or 2612.03092v2")
    args = parser.parse_args()
    m = ID_RE.match(args.arxiv_id.strip())
    arxiv_id, version = m.group("id"), int(m.group("v") or 1)

    async with httpx.AsyncClient(headers={"User-Agent": settings.user_agent}, follow_redirects=True) as http:
        pdf_bytes: bytes | None = None
        candidates = await fetch_candidates(http, arxiv_id, version)
        source = "HTML"
        if candidates is None:
            print(f"No HTML rendering for {arxiv_id}v{version}; reading captions from the PDF instead.")
            pdf_bytes = await download_pdf(http, arxiv_id, version)
            if pdf_bytes is None:
                print("PDF unavailable: the card will have no figure.")
                return
            candidates = await asyncio.to_thread(pdf_candidates, pdf_bytes)
            source = "PDF"
        if not candidates:
            print(f"No figures found in the {source}.")
            return

        order = choose_order(candidates)
        rank = {c.number: i + 1 for i, c in enumerate(order)}
        print(f"source={source}  strategy={settings.figure_strategy}   [n] = try order, x = skipped\n")
        for c in candidates:
            mark = f"[{rank[c.number]}]" if c.number in rank else (" x " if c.skip else "   ")
            what = {
                "img": c.src,
                "svg": f"inline svg, {len(c.svg or '')} chars",
                "pdf": "missing from HTML -> crop from PDF",
            }.get(c.kind, "-")
            label = f"Figure {c.label}" if c.label else f"#{c.number + 1}"
            print(f"{mark} {label:<10} {c.kind:<4} score={c.score:5.1f}  {what}")
            print(f"      caption: {c.caption[:140]}")
            if c.skip:
                print(f"      skipped: {c.skip}")
        if not order:
            print("\nNo figure qualifies: the card will show text only.")
            return

        safe = re.sub(r"[^A-Za-z0-9._-]", "_", arxiv_id)
        print(f"\nstrategy={settings.figure_strategy}: trying in order")
        for cand in order:
            name = f"Figure {cand.label}" if cand.label else f"#{cand.number + 1}"
            if cand.kind == "svg":
                print(f"  {name}: inline SVG -> USED")
                return
            if cand.kind == "pdf":
                pdf_bytes = pdf_bytes or await download_pdf(http, arxiv_id, version)
                if pdf_bytes is None:
                    print(f"  {name}: PDF unavailable")
                    continue
                crop = await asyncio.to_thread(crop_figure, pdf_bytes, cand.label)
                if crop.png is None:
                    print(f"  {name}: PDF crop failed ({crop.reason})")
                    continue
                dest = Path(settings.media_dir) / "debug" / f"{safe}.png"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(crop.png)
                print(f"  {name}: {crop.reason} -> USED")
                print(f"\nPreview: http://localhost:8080/media/debug/{dest.name}")
                return
            for u in cand.urls:
                r = await http.get(u, timeout=45)
                print(f"  {name}: fetch {u} -> {r.status_code}")
                if r.status_code == 200:
                    print(f"\nPreview: {u}")
                    return
        print("\nNothing usable: the card will show text only.")

if __name__ == "__main__":
    asyncio.run(main())
