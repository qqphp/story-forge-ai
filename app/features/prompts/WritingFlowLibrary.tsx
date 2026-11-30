import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { API_BASE as API } from "@/app/lib/api";
import type { PromptTemplate, WritingStep } from "@/app/features/shared/types";

export function WritingFlowLibrary({ items, connected, onSaved }: { items: PromptTemplate[]; connected: boolean; onSaved: () => void }) {
  const [defaults, setDefaults] = useState<WritingStep[]>([]);
  const [steps, setSteps] = useState<WritingStep[] | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [duration, setDuration] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const currentSteps = steps ?? defaults;
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    fetch(`${API}/api/prompts/writing-pipeline`, { signal: controller.signal })
      .then(response => { if (!response.ok) throw new Error(); return response.json(); })
      .then(value => setDefaults(value.stages))
      .catch(() => { if (!controller.signal.aborted) setError("无法读取默认流程，请检查本地服务。"); });
    return () => controller.abort();
  }, [connected]);
  const reset = () => { setEditingId(null); setName(""); setText(""); setDuration(""); setSteps(null); setError(""); };
  const edit = (item: PromptTemplate) => {
    setEditingId(item.id); setName(item.name); setText(item.text); setDuration(item.duration_minutes?.toString() ?? "");
    setSteps(item.steps ?? defaults); setError("");
  };
  const updateStep = (index: number, field: "name" | "text", value: string) =>
    setSteps(currentSteps.map((step, position) => position === index ? { ...step, [field]: value } : step));
  const move = (index: number, offset: number) => {
    const reordered = [...currentSteps];
    [reordered[index], reordered[index + offset]] = [reordered[index + offset], reordered[index]];
    setSteps(reordered);
  };
  const add = () => {
    const next = [...currentSteps];
    const review = next.findIndex(step => step.id === "review");
    next.splice(review < 0 ? next.length : review, 0, { id: crypto.randomUUID(), name: "新增步骤", text: "" });
    setSteps(next);
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true); setError("");
    try {
      const response = await fetch(`${API}/api/prompts${editingId ? `/${editingId}` : ""}`, {
        method: editingId ? "PUT" : "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "writing", name, text, duration_minutes: duration ? Number(duration) : null, steps: currentSteps }),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(typeof data.detail === "string" ? data.detail : "保存失败，请检查流程名称、步骤和提示词。");
      }
      edit(await response.json()); onSaved();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "保存失败，请重试。"); }
    finally { setSaving(false); }
  };
  const remove = async (item: PromptTemplate) => {
    setSaving(true); setError("");
    try {
      const response = await fetch(`${API}/api/prompts/${item.id}`, { method: "DELETE" });
      if (!response.ok) throw new Error("删除失败，请重试。");
      if (editingId === item.id) reset();
      onSaved();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "删除失败，请重试。"); }
    finally { setSaving(false); }
  };
  return <section className="writing-flow-library" aria-label="文稿生成流程">
    <header className="flow-heading"><div><h2>文稿生成流程</h2><p>每个流程独立保存步骤和提示词；工作流按所选流程从上到下执行，生成一篇分享稿。</p></div>
      <button className="secondary" disabled={saving} onClick={reset}>＋ 新建流程</button></header>
    <div className="library-layout writing-library">
      <section className="template-list" aria-label="已保存流程">
        <div className="list-caption"><span>已保存流程</span><small>{items.length} 个</small></div>
        {items.map(item => <article key={item.id} className={editingId === item.id ? "editing" : ""}>
          <div className="template-copy"><b>{item.name}</b><small>{item.steps?.length ?? 6} 个步骤{item.duration_minutes ? ` · 约 ${item.duration_minutes} 分钟` : ""}</small><p>{item.text}</p></div>
          <div className="template-actions"><button disabled={saving} onClick={() => edit(item)}>查看 / 编辑</button><button disabled={!connected || saving} className="danger-link" onClick={() => remove(item)}>删除</button></div>
        </article>)}
        {!items.length && <p className="empty-hint">还没有流程，请添加第一个文稿生成流程。</p>}
      </section>
      <form className="template-composer" onSubmit={save}>
        <fieldset className="flow-fields" disabled={!connected || saving}>
          <h3>{editingId ? "编辑流程" : "新建流程"}</h3>
          <label>流程名称<input required maxLength={80} value={name} onChange={event => setName(event.target.value)} placeholder="例如：小说阅读分享"/></label>
          <label>目标时长（分钟）<input type="number" min={1} max={60} step={1} value={duration} onChange={event => setDuration(event.target.value)} placeholder="默认 10～15 分钟"/></label>
          <label>整体创作要求<textarea required maxLength={100000} value={text} onChange={event => setText(event.target.value)} placeholder="设置本流程的受众、选题与表达偏好"/></label>
          <p className="flow-note">展开步骤可查看和修改提示词。研究、策划与审核步骤需保留提示词中的 JSON 输出格式；新增步骤输出正文。最后一个正文步骤的结果用于配音，质量审核需放在末尾。</p>
          <ol className="flow-step-list">{currentSteps.map((step, index) => <li key={step.id}>
            <details open>
              <summary>{index + 1}. {step.name || "未命名步骤"}</summary>
              <label>步骤名称<input required maxLength={80} value={step.name} onChange={event => updateStep(index, "name", event.target.value)}/></label>
              <label>步骤提示词<textarea required maxLength={100000} value={step.text} onChange={event => updateStep(index, "text", event.target.value)}/></label>
            </details>
            <div className="flow-step-actions">
              <button type="button" disabled={index === 0 || step.id === "review"} onClick={() => move(index, -1)} aria-label={`上移${step.name}`}>上移</button>
              <button type="button" disabled={index === currentSteps.length - 1 || currentSteps[index + 1]?.id === "review"} onClick={() => move(index, 1)} aria-label={`下移${step.name}`}>下移</button>
              <button type="button" className="danger-link" onClick={() => setSteps(currentSteps.filter((_, position) => position !== index))} aria-label={`删除${step.name}`}>删除步骤</button>
            </div>
          </li>)}</ol>
          <button type="button" className="secondary compact-button flow-add-step" disabled={currentSteps.length >= 30} onClick={add}>＋ 添加步骤</button>
          {error && <p className="settings-error" role="alert">{error}</p>}
          <div className="composer-actions"><button className="primary" disabled={!name.trim() || !text.trim() || !currentSteps.length || currentSteps.some(step => !step.name.trim() || !step.text.trim())}>{saving ? "保存中…" : "保存流程"}</button></div>
        </fieldset>
      </form>
    </div>
  </section>;
}
