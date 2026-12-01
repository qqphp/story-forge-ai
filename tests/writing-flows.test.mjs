import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import test from "node:test";
import { createServer } from "vite";

test("video ratio picker supports multiple ratios and validates matching covers", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom", optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { VideoRatioPicker, videoRatioError } = await server.ssrLoadModule("/app/features/workflows/VideoRatioPicker.tsx");
    const cover = { image_sizes: ["1:1", "16:9", "9:16"] };
    const html = renderToStaticMarkup(createElement(VideoRatioPicker, { value: ["16:9", "9:16"], onChange() {}, cover, localCover: false }));
    assert.equal((html.match(/type="checkbox"/g) || []).length, 4);
    assert.equal((html.match(/checked=""/g) || []).length, 2);
    assert.match(html, /3:4/);
    assert.match(html, /4:3/);
    assert.equal(videoRatioError(["16:9", "9:16"], cover, false), "");
    assert.match(videoRatioError(["3:4", "4:3"], cover, false), /缺少比例：3:4、4:3/);
    assert.equal(videoRatioError(["3:4", "4:3"], undefined, true), "");
    assert.match(videoRatioError([], cover, true), /至少选择/);
    assert.match(videoRatioError(["3:4"], undefined, false), /请选择封面/);
  } finally { await server.close(); }
});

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
    assert.equal((editor.match(/<textarea/g) || []).length, 4);
    assert.equal((editor.match(/type="submit"/g) || []).length, 1);
    assert.match(editor, /字幕短句优化提示词/);
    assert.match(editor, /章节生成提示词/);
    const { WorkflowDetails } = await server.ssrLoadModule("/app/features/workflows/WorkflowDetails.tsx");
    const snapshot = renderToStaticMarkup(createElement(WorkflowDetails, { task: { book_title: "测试书", creation_params: { writing_prompts: [{ id: "a", name: "快照流程", text: "旧要求", steps: [{ id: "s", name: "快照步骤", text: "创建时的提示词" }] }] } } }));
    assert.match(snapshot, /快照步骤/);
    assert.match(snapshot, /创建时的提示词/);
  } finally { await server.close(); }
});

test("chapter option is optional and workflow details retain its saved value", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom", optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { ChapterOption } = await server.ssrLoadModule("/app/features/workflows/ChapterOption.tsx");
    const { WorkflowDetails } = await server.ssrLoadModule("/app/features/workflows/WorkflowDetails.tsx");
    for (const value of [false, true]) {
      const html = renderToStaticMarkup(createElement(ChapterOption, { value, onChange() {} }));
      assert.match(html, /生成章节/);
      assert.match(html, /视频顶部/);
      assert.equal(html.includes('checked=""'), value);
      const details = renderToStaticMarkup(createElement(WorkflowDetails, { task: { book_title: "书", generate_chapters: !value, creation_params: { generate_chapters: value } } }));
      assert.match(details, new RegExp(`<dt>生成章节</dt><dd>${value ? "已启用" : "未启用"}</dd>`));
    }
  } finally { await server.close(); }
});
