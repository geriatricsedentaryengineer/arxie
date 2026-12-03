import { useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent } from "react";
import type { EventKind, PaperCard as Paper } from "../types";

const TEXT_LABEL: Record<Paper["text_kind"], string> = {
  abstract: "Abstract",
  ai_summary: "AI summary",
  tldr: "TL;DR",
};

const dateFmt = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" });

function hueFor(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h) % 360;
}

interface Props {
  paper: Paper;
  eager: boolean;
  onOpen: (kind: Extract<EventKind, "open_abs" | "open_pdf">) => void;
}

export function PaperCard({ paper, eager, onOpen }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [truncated, setTruncated] = useState(false);
  const [figureOk, setFigureOk] = useState(true);
  const textRef = useRef<HTMLParagraphElement>(null);
  const hasFigure = Boolean(paper.figure_url) && figureOk;
  const style = useMemo(() => ({ "--hue": hueFor(paper.arxiv_id) }) as CSSProperties, [paper.arxiv_id]);

  useLayoutEffect(() => {
    const el = textRef.current;
    if (el && !expanded) setTruncated(el.scrollHeight > el.clientHeight + 2);
  }, [paper.text, expanded, hasFigure]);

  const openAbs = () => {
    onOpen("open_abs");
    window.open(paper.abs_url, "_blank", "noopener,noreferrer");
  };

  const onClick = (e: MouseEvent<HTMLElement>) => {
    const target = e.target as HTMLElement;
    if (target.closest("a, button")) return;
    if (window.getSelection()?.toString()) return;
    if (target.closest(".reel__text") && (truncated || expanded)) {
      setExpanded((v) => !v);
      return;
    }
    if (expanded) {
      setExpanded(false);
      return;
    }
    openAbs();
  };

  return (
    <article
      className={`reel ${hasFigure ? "reel--figure" : "reel--text"}${expanded ? " reel--expanded" : ""}`}
      style={style}
      onClick={onClick}
      onKeyDown={(e) => e.key === "Enter" && openAbs()}
      tabIndex={0}
      aria-label={paper.title}
    >
      <div className="reel__bg" aria-hidden>
        {hasFigure ? (
          <img src={paper.figure_url!} alt="" loading={eager ? "eager" : "lazy"} decoding="async" />
        ) : (
          <span className="reel__watermark">{paper.primary_category}</span>
        )}
      </div>

      {hasFigure && (
        <figure className="reel__figure">
          <img
            src={paper.figure_url!}
            alt={paper.figure_caption ?? `Architecture figure from ${paper.title}`}
            loading={eager ? "eager" : "lazy"}
            decoding="async"
            onError={() => setFigureOk(false)}
          />
          {paper.figure_caption && <figcaption>{paper.figure_caption}</figcaption>}
        </figure>
      )}

      <div className="reel__shade" aria-hidden />

      <div className="reel__content">
        <div className="reel__meta">
          <span className="pill">{paper.category_label}</span>
          <time dateTime={paper.published_at}>{dateFmt.format(new Date(paper.published_at))}</time>
        </div>
        <h2 className="reel__title">
          <a href={paper.abs_url} target="_blank" rel="noopener noreferrer" onClick={() => onOpen("open_abs")}>
            {paper.title}
          </a>
        </h2>
        <div className={`reel__label reel__label--${paper.text_kind}`}>
          {paper.text_kind === "ai_summary" && <span aria-hidden>✦</span>}
          {TEXT_LABEL[paper.text_kind]}
        </div>
        <p ref={textRef} className="reel__text">
          {paper.text}
        </p>
        {truncated && !expanded && (
          <button className="reel__more" onClick={() => setExpanded(true)}>
            more
          </button>
        )}
      </div>

      <aside className="reel__rail">
        <a
          className="rail-btn"
          href={paper.abs_url}
          target="_blank"
          rel="noopener noreferrer"
          onClick={() => onOpen("open_abs")}
          aria-label="Open on arXiv"
        >
          <span className="rail-btn__icon">
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M7 17 17 7" />
              <path d="M8 7h9v9" />
            </svg>
          </span>
          <span className="rail-btn__label">arXiv</span>
        </a>
        <a
          className="rail-btn"
          href={paper.pdf_url}
          target="_blank"
          rel="noopener noreferrer"
          onClick={() => onOpen("open_pdf")}
          aria-label="Open PDF"
        >
          <span className="rail-btn__icon">
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
              <path d="M14 3v5h5" />
              <path d="M9 13h6M9 17h4" />
            </svg>
          </span>
          <span className="rail-btn__label">PDF</span>
        </a>
      </aside>
    </article>
  );
}
