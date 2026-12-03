import { useInfiniteQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useActiveSlide } from "../hooks/useActiveSlide";
import { useDwellTracking } from "../hooks/useDwellTracking";
import { fetchFeed, forgetUser, newId, searchPapers, UnknownUserError } from "../lib/api";
import { EventQueue } from "../lib/events";
import type { EventKind, FeedSource, PaperCard as Paper } from "../types";
import { PaperCard } from "./PaperCard";

const PAGE_SIZE = 8;
const PREFETCH_DISTANCE = 3;
const RENDER_WINDOW = 4;
const FLUSH_INTERVAL_MS = 8000;
const EMPTY_RETRY_MS = 15000;

interface Props {
  source: FeedSource;
  userId: string;
}

export function Feed({ source, userId }: Props) {
  const containerRef = useRef<HTMLElement>(null);
  const sessionId = useMemo(() => newId(), []);
  const queue = useMemo(() => new EventQueue(userId, sessionId), [userId, sessionId]);

  const query = useInfiniteQuery({
    queryKey: ["feed", source, sessionId],
    initialPageParam: 0,
    queryFn: async ({ pageParam }): Promise<Paper[]> => {
      if (source.kind === "search") return pageParam === 0 ? searchPapers(source.q, source.category) : [];
      try {
        const page = await fetchFeed({ userId, sessionId, category: source.category, limit: PAGE_SIZE });
        return page.items;
      } catch (err) {
        if (err instanceof UnknownUserError) {
          forgetUser();
          window.location.reload();
        }
        throw err;
      }
    },
    getNextPageParam: (last, all) => (source.kind === "feed" && last.length > 0 ? all.length : undefined),
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    retry: 2,
  });

  const items = useMemo(() => {
    const seen = new Set<number>();
    const out: Paper[] = [];
    for (const page of query.data?.pages ?? []) {
      for (const p of page) {
        if (!seen.has(p.id)) {
          seen.add(p.id);
          out.push(p);
        }
      }
    }
    return out;
  }, [query.data]);

  const active = useActiveSlide(containerRef, items.length + 1);
  useDwellTracking(items[active], active, queue);

  const { hasNextPage, isFetchingNextPage, fetchNextPage } = query;
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage && active >= items.length - PREFETCH_DISTANCE) {
      void fetchNextPage();
    }
  }, [active, items.length, hasNextPage, isFetchingNextPage, fetchNextPage]);

  const isEmptyFeed = source.kind === "feed" && query.isSuccess && items.length === 0;
  const { refetch } = query;
  useEffect(() => {
    if (!isEmptyFeed) return;
    const timer = window.setInterval(() => void refetch(), EMPTY_RETRY_MS);
    return () => window.clearInterval(timer);
  }, [isEmptyFeed, refetch]);

  useEffect(() => {
    const timer = window.setInterval(() => queue.flush(), FLUSH_INTERVAL_MS);
    const onHide = () => queue.flush();
    window.addEventListener("pagehide", onHide);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("pagehide", onHide);
      queue.flush();
    };
  }, [queue]);

  const scrollTo = useCallback((idx: number) => {
    const el = containerRef.current?.querySelector<HTMLElement>(`[data-index="${idx}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, textarea")) return;
      if (e.key === "ArrowDown" || e.key === "j" || e.key === "PageDown") {
        e.preventDefault();
        scrollTo(Math.min(active + 1, items.length));
      } else if (e.key === "ArrowUp" || e.key === "k" || e.key === "PageUp") {
        e.preventDefault();
        scrollTo(Math.max(active - 1, 0));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, items.length, scrollTo]);

  const onOpen = useCallback(
    (paper: Paper, position: number) => (kind: Extract<EventKind, "open_abs" | "open_pdf">) => {
      queue.push({ paper_id: paper.id, kind, position });
      queue.flush();
    },
    [queue],
  );

  if (query.isPending) {
    return (
      <main className="feed">
        <section className="slide">
          <div className="reel reel--skeleton" aria-busy="true">
            <div className="sk sk--figure" />
            <div className="reel__content">
              <div className="sk sk--pill" />
              <div className="sk sk--title" />
              <div className="sk sk--title sk--short" />
              <div className="sk sk--line" />
              <div className="sk sk--line" />
              <div className="sk sk--line sk--short" />
            </div>
          </div>
        </section>
      </main>
    );
  }

  if (query.isError && items.length === 0) {
    return (
      <main className="feed">
        <section className="slide">
          <div className="state">
            <p>Couldn't load papers.</p>
            <button className="btn" onClick={() => void query.refetch()}>
              Try again
            </button>
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="feed" ref={containerRef}>
      {items.map((paper, i) => (
        <section className="slide" data-index={i} key={paper.id}>
          {Math.abs(i - active) <= RENDER_WINDOW ? (
            <PaperCard paper={paper} eager={Math.abs(i - active) <= 2} onOpen={onOpen(paper, i)} />
          ) : null}
          {i === 0 && active === 0 && items.length > 1 && <div className="hint" aria-hidden>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
                <path d="m6 15 6-6 6 6" />
              </svg>
              Swipe up
            </div>}
        </section>
      ))}
      <section className="slide" data-index={items.length}>
        <div className="state">
          {isFetchingNextPage || hasNextPage ? (
            <div className="spinner" aria-label="Loading more papers" />
          ) : source.kind === "search" ? (
            <p>{items.length ? "That's every match." : "No papers matched that search."}</p>
          ) : (
            <>
              <p>Papers for this feed are still being fetched and processed.</p>
              <p className="state__sub">This refreshes automatically.</p>
              <button className="btn" onClick={() => void query.refetch()}>
                Refresh
              </button>
            </>
          )}
        </div>
      </section>
    </main>
  );
}
