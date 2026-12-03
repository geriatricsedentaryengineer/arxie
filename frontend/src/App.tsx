import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Feed } from "./components/Feed";
import { TopBar } from "./components/TopBar";
import { getUserId } from "./lib/api";
import type { FeedSource } from "./types";

export default function App() {
  const [category, setCategory] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState<string | null>(null);
  const user = useQuery({ queryKey: ["user"], queryFn: getUserId, staleTime: Infinity, retry: 3 });

  const source: FeedSource = useMemo(
    () => (searchQuery ? { kind: "search", q: searchQuery, category } : { kind: "feed", category }),
    [searchQuery, category],
  );
  const sourceKey = JSON.stringify(source);

  return (
    <div className="app">
      <TopBar category={category} onCategory={setCategory} searchQuery={searchQuery} onSearch={setSearchQuery} />
      {user.data ? (
        <Feed key={sourceKey} source={source} userId={user.data} />
      ) : (
        <main className="feed">
          <section className="slide">
            <div className="state">{user.isError ? <p>Can't reach the server.</p> : <div className="spinner" />}</div>
          </section>
        </main>
      )}
    </div>
  );
}
