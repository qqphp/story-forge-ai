import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { API_BASE as API } from "@/app/lib/api";
import type { SingletonPromptKind } from "@/app/features/shared/types";

type SingletonPrompt = { kind: SingletonPromptKind; text: string };

const promptTitles = {
  book_description: "书籍简介提示词",
  video_title: "视频标题提示词",
  subtitle_refinement: "字幕短句优化提示词",
  chapter_generation: "章节生成提示词",
} as const;

export function SingletonPromptEditor({ connected, onSaved }: { connected: boolean; onSaved: () => void }) {
  const [items, setItems] = useState<SingletonPrompt[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    fetch(`${API}/api/prompts/singletons`, { signal: controller.signal })
      .then(response => { if (!response.ok) throw new Error(); return response.json(); })
      .then(setItems)
      .catch(() => { if (!controller.signal.aborted) setError("提示词加载失败，请重新打开页面。"); });
    return () => controller.abort();
  }, [connected]);
  const disabled = !connected || saving || items.length !== 4;
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (disabled || items.some(item => !item.text.trim())) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetch(`${API}/api/prompts/singletons`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(items.map(item => [item.kind, { text: item.text }]))),
      });
      if (!response.ok) throw new Error();
      setItems(await response.json());
      onSaved();
    } catch { setError("保存失败，请检查提示词内容和本地服务后重试。"); }
    finally { setSaving(false); }
  };
  return <form className="singleton-editor settings-pane" onSubmit={save}>
    <p>保存后用于新建作品；字幕短句优化和章节生成提示词也会用于重新生成配音。</p>
    {error && <p className="settings-error" role="alert">{error}</p>}
    {connected && !items.length && !error && <p role="status">正在加载提示词…</p>}
    <div className="singleton-fields">
      {(["book_description", "video_title", "subtitle_refinement", "chapter_generation"] as const).map(kind => <label key={kind}>{promptTitles[kind]}
        <textarea required maxLength={100000} disabled={disabled} value={items.find(item => item.kind === kind)?.text ?? ""}
          onChange={event => setItems(values => values.map(item => item.kind === kind ? { ...item, text: event.target.value } : item))}/>
        {kind === "subtitle_refinement" && <small>只调整断句，保留原文和 JSON 输出格式；程序仍会校验每条最多 16 字、最多 6 秒。</small>}
        {kind === "chapter_generation" && <small>勾选生成章节时使用。保留 chapters、title、start_index 的 JSON 格式；程序仍会校验最多 5 章、标题 2～6 字及字幕编号顺序。</small>}
      </label>)}
    </div>
    <button type="submit" className="primary" disabled={disabled || items.some(item => !item.text.trim())}>{saving ? "保存中…" : "保存提示词"}</button>
  </form>;
}
