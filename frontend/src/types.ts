export type TextKind = "abstract" | "ai_summary" | "tldr";

export interface PaperCard {
  id: number;
  arxiv_id: string;
  title: string;
  text: string;
  text_kind: TextKind;
  figure_url: string | null;
  figure_caption: string | null;
  primary_category: string;
  category_label: string;
  published_at: string;
  abs_url: string;
  pdf_url: string;
}

export interface FeedPage {
  session_id: string;
  items: PaperCard[];
  has_more: boolean;
}

export interface Category {
  code: string;
  label: string;
  count: number;
}

export type EventKind = "impression" | "dwell" | "open_abs" | "open_pdf" | "like" | "unlike" | "save" | "unsave";

export interface FeedEvent {
  paper_id: number;
  kind: EventKind;
  dwell_ms?: number;
  position?: number;
}

export type FeedSource =
  | { kind: "feed"; category: string | null }
  | { kind: "search"; q: string; category: string | null };
