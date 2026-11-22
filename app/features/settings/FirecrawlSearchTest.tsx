import { useState } from "react";
import type { FormEvent } from "react";
import { API_BASE as API } from "@/app/lib/api";

type SearchResult = { http_status?: number; response?: unknown; message?: string };

export function FirecrawlSearchTest({ connected, apiKey }: { connected: boolean; apiKey: string }) {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<SearchResult | null>(null);

  const search = async (event: FormEvent) => {
    event.preventDefault();
    if (!connected || !query.trim() || loading) return;
    setLoading(true);
    setResult(null);
    try {
      const response = await fetch(`${API}/api/settings/firecrawl/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: query.trim(), api_key: apiKey }),
      });
      const data = await response.json();
      if (response.ok) setResult(data);
      else if (data.detail?.message) setResult(data.detail);
      else setResult({ message: typeof data.detail === "string" ? data.detail : "Firecrawl 搜索失败，请检查输入后重试。" });
    } catch {
      setResult({ message: "搜索请求失败，请检查本地服务后重试。" });
    } finally {
      setLoading(false);
    }
  };

  return <form className="firecrawl-search-test" onSubmit={search} aria-busy={loading}>
    <label htmlFor="firecrawl-test-query">搜索测试</label>
    <div className="firecrawl-search-controls">
      <input id="firecrawl-test-query" value={query} maxLength={500} onChange={event => setQuery(event.target.value)} placeholder="输入搜索内容" disabled={loading}/>
      <button type="submit" className="secondary" disabled={!connected || loading || !query.trim()}>{loading ? "搜索中…" : "搜索"}</button>
    </div>
    {result?.message && <p className="settings-error" role="alert">{result.message}</p>}
    {result?.http_status !== undefined && <p className="firecrawl-hint" role="status">Firecrawl 返回 HTTP {result.http_status}</p>}
    {result?.response != null && <pre aria-label="Firecrawl JSON 响应">{JSON.stringify(result.response, null, 2)}</pre>}
  </form>;
}
