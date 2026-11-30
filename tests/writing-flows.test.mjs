import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import test from "node:test";
import { createServer } from "vite";

test("creation uses radios, publishing uses one save, and details show flow snapshots", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom", optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { TemplatePicker } = await server.ssrLoadModule("/app/features/prompts/TemplatePicker.tsx");
    const templates = [{ id: "a", kind: "writing", name: "甲" }, { id: "b", kind: "writing", name: "乙" }, { id: "cover", kind: "cover", name: "封面" }];
    const html = renderToStaticMarkup(createElement(TemplatePicker, { title: "流程", hint: "单选", kind: "writing", templates, selected: ["b", "cover"], setSelected() {} }));
    assert.equal((html.match(/type="radio"/g) || []).length, 2);
    assert.equal((html.match(/checked=""/g) || []).length, 1);
    const groups = [...html.matchAll(/name="([^"]+)"/g)].map(match => match[1]);
    assert.equal(new Set(groups).size, 1);
    assert.doesNotMatch(html, /type="checkbox"/);
    const { SingletonPromptEditor } = await server.ssrLoadModule("/app/features/prompts/SingletonPromptEditor.tsx");
    const editor = renderToStaticMarkup(createElement(SingletonPromptEditor, { connected: false, onSaved() {} }));
    assert.equal((editor.match(/<textarea/g) || []).length, 3);
    assert.equal((editor.match(/type="submit"/g) || []).length, 1);
    assert.match(editor, /字幕短句优化提示词/);
    const { WorkflowDetails } = await server.ssrLoadModule("/app/features/workflows/WorkflowDetails.tsx");
    const snapshot = renderToStaticMarkup(createElement(WorkflowDetails, { task: { book_title: "测试书", creation_params: { writing_prompts: [{ id: "a", name: "快照流程", text: "旧要求", steps: [{ id: "s", name: "快照步骤", text: "创建时的提示词" }] }] } } }));
    assert.match(snapshot, /快照步骤/);
    assert.match(snapshot, /创建时的提示词/);
  } finally { await server.close(); }
});
