import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { API_BASE as API } from "@/app/lib/api";
import type { SingletonPromptKind } from "@/app/features/shared/types";

type SingletonPrompt = { kind: SingletonPromptKind; text: string };

const promptTitles = {
  book_description: "书籍简介提示词",
  video_title: "视频标题提示词",
} as const;

export function SingletonPromptEditor({ connected, onSaved }: { connected: boolean; onSaved: () => void }) {
  const [items, setItems] = useState<SingletonPrompt[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    fetch(`${API}/api/prompts/singletons`, { signal: controller.signal })
      .then(response => {
        if (!response.ok) throw new Error();
        return response.json();
      })
      .then(setItems)
      .catch(() => {
        if (!controller.signal.aborted) setError("提示词加载失败，请重新打开页面。");
      });
    return () => controller.abort();
  }, [connected]);

  return <section className="singleton-editor settings-pane">
    <p>保存后用于新建作品，已创建作品继续使用创建时的提示词。</p>
    {error && <p className="settings-error" role="alert">{error}</p>}
    {connected && !items.length && !error && <p role="status">正在加载提示词…</p>}
    <div className="singleton-fields">
      {(["book_description", "video_title"] as const).map(kind => <PromptField
        key={kind}
        kind={kind}
        savedText={connected ? items.find(prompt => prompt.kind === kind)?.text : undefined}
        onSaved={onSaved}
      />)}
    </div>
  </section>;
}

function PromptField({ kind, savedText, onSaved }: { kind: SingletonPromptKind; savedText?: string; onSaved: () => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const title = promptTitles[kind];
  const text = draft ?? savedText ?? "";
  const disabled = saving || savedText === undefined;
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim() || disabled) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetch(`${API}/api/prompts/singletons/${kind}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!response.ok) throw new Error();
      setDraft((await response.json()).text);
      onSaved();
    } catch {
      setError("保存失败，请检查提示词内容和本地服务后重试。");
    } finally {
      setSaving(false);
    }
  };

  return <form onSubmit={save}>
    <label>{title}<textarea maxLength={100000} value={text} disabled={disabled} onChange={event => setDraft(event.target.value)}/></label>
    {error && <p className="settings-error" role="alert">{error}</p>}
    <button type="submit" className="primary" disabled={disabled || !text.trim()}>{saving ? "保存中…" : `保存${title}`}</button>
  </form>;
}
