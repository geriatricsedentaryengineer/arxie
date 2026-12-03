import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { fetchCategories } from "../lib/api";

interface Props {
  category: string | null;
  onCategory: (code: string | null) => void;
  searchQuery: string | null;
  onSearch: (q: string | null) => void;
}

export function TopBar({ category, onCategory, searchQuery, onSearch }: Props) {
  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: fetchCategories,
    staleTime: 10 * 60 * 1000,
  });
  const [searchOpen, setSearchOpen] = useState(false);
  const [draft, setDraft] = useState(searchQuery ?? "");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    onSearch(q.length >= 2 ? q : null);
  };

  const closeSearch = () => {
    setSearchOpen(false);
    setDraft("");
    onSearch(null);
  };

  return (
    <nav className="topbar">
      {searchOpen ? (
        <form className="search" onSubmit={submit} role="search">
          <svg className="search__icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            autoFocus
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Search papers, methods, ideas"
            aria-label="Search papers"
            enterKeyHint="search"
          />
          <button type="button" className="search__cancel" onClick={closeSearch}>
            Cancel
          </button>
        </form>
      ) : (
        <>
          <button className="brand" onClick={() => onCategory(null)} aria-label="arxie home">
            a<span>v</span>
          </button>
          <div className="tabs" role="tablist">
            <button
              role="tab"
              aria-selected={category === null}
              className={`tab${category === null ? " tab--on" : ""}`}
              onClick={() => onCategory(null)}
            >
              For You
            </button>
            {categories.map((c) => (
              <button
                key={c.code}
                role="tab"
                aria-selected={category === c.code}
                className={`tab${category === c.code ? " tab--on" : ""}`}
                onClick={() => onCategory(c.code)}
                title={c.code}
              >
                {c.label}
              </button>
            ))}
          </div>
          <button className="icon-btn" onClick={() => setSearchOpen(true)} aria-label="Search">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
          </button>
        </>
      )}
    </nav>
  );
}
