import { useId } from "react";
import type { PromptTemplate } from "@/app/features/shared/types";

export function TemplatePicker({ title, hint, kind, templates, selected, setSelected }: {
  title: string; hint: string; kind: "writing" | "cover"; templates: PromptTemplate[]; selected: string[]; setSelected: (value: string[]) => void;
}) {
  const group = useId();
  const items = templates.filter(item => item.kind === kind);
  return <section className="prompt-editor"><div><h3>{title}</h3><p>{hint}</p></div>
    <div className="template-picker title-only">{items.map(item => <label key={item.id} className={selected.includes(item.id) ? "picked" : ""}>
      <input type="radio" name={group} checked={selected.includes(item.id)} onChange={() => setSelected([...selected.filter(id => !items.some(option => option.id === id)), item.id])}/>
      <b>{item.name}</b><span className="check-mark">✓</span>
    </label>)}</div>
    {!items.length && <p className="empty-hint">请先到提示词库添加配置</p>}
  </section>;
}
