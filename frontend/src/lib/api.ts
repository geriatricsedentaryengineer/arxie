import type { Category, FeedPage, PaperCard } from "../types";

const BASE = import.meta.env.VITE_API_BASE ?? "";
const USER_KEY = "arxie.user_id";

export class UnknownUserError extends Error {}

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, init);
  if (res.status === 404 && path.startsWith("/api/feed")) throw new UnknownUserError();
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* storage unavailable: identity lives for this tab only */
  }
}

let pendingUser: Promise<string> | null = null;

export function getUserId(): Promise<string> {
  const existing = readStorage(USER_KEY);
  if (existing) return Promise.resolve(existing);
  if (!pendingUser) {
    pendingUser = getJson<{ user_id: string }>("/api/users", { method: "POST" }).then(({ user_id }) => {
      writeStorage(USER_KEY, user_id);
      return user_id;
    });
  }
  return pendingUser;
}

export function forgetUser(): void {
  writeStorage(USER_KEY, null);
  pendingUser = null;
}

export function newId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
  });
}

export function fetchFeed(params: {
  userId: string;
  sessionId: string;
  category: string | null;
  limit?: number;
}): Promise<FeedPage> {
  const qs = new URLSearchParams({
    user_id: params.userId,
    session_id: params.sessionId,
    limit: String(params.limit ?? 8),
  });
  if (params.category) qs.set("category", params.category);
  return getJson<FeedPage>(`/api/feed?${qs}`);
}

export function searchPapers(q: string, category: string | null): Promise<PaperCard[]> {
  const qs = new URLSearchParams({ q });
  if (category) qs.set("category", category);
  return getJson<PaperCard[]>(`/api/search?${qs}`);
}

export function fetchCategories(): Promise<Category[]> {
  return getJson<Category[]>("/api/categories");
}

export function postEvents(body: string): void {
  fetch(`${BASE}/api/events`, {
    method: "POST",
    body,
    keepalive: true,
    headers: { "Content-Type": "text/plain" },
  }).catch(() => undefined);
}
