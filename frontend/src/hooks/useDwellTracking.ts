import { useEffect } from "react";
import type { EventQueue } from "../lib/events";
import type { PaperCard } from "../types";

const MAX_DWELL_MS = 10 * 60 * 1000;
const MIN_FOLLOWUP_DWELL_MS = 1500;

export function useDwellTracking(paper: PaperCard | undefined, position: number, queue: EventQueue): void {
  useEffect(() => {
    if (!paper) return;
    queue.push({ paper_id: paper.id, kind: "impression", position });

    let visibleSince: number | null = document.visibilityState === "visible" ? performance.now() : null;
    let accumulated = 0;
    let reported = false;

    const report = () => {
      const dwell = Math.min(Math.round(accumulated), MAX_DWELL_MS);
      queue.push({ paper_id: paper.id, kind: "dwell", dwell_ms: dwell, position });
      accumulated = 0;
      reported = true;
    };

    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        if (visibleSince !== null) accumulated += performance.now() - visibleSince;
        visibleSince = null;
        report();
        queue.flush();
      } else {
        visibleSince = performance.now();
      }
    };

    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (visibleSince !== null) accumulated += performance.now() - visibleSince;
      if (!reported || accumulated >= MIN_FOLLOWUP_DWELL_MS) report();
    };
  }, [paper?.id, position, queue]);
}
