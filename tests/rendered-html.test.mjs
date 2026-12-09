import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import test from "node:test";
import { createServer } from "vite";

test("build produces a Chinese static HTML entry with local assets", () => {
  const html = readFileSync(new URL("../dist/index.html", import.meta.url), "utf8");
  assert.match(html, /<html lang="zh-CN">/);
  assert.match(html, /<title>零花 · StoryForge AI<\/title>/);
  assert.match(html, /从一本书到分享文案、配音、封面与视频/);
  assert.match(html, /id="root"/);
  const scripts = [...html.matchAll(/<script[^>]+src="([^"]+)"/g)];
  assert.ok(scripts.length > 0);
  for (const [, src] of scripts) {
    assert.match(src, /^\/assets\/[^/]+\.js$/);
    assert.ok(existsSync(new URL(`../dist${src}`, import.meta.url)));
  }
  assert.ok(existsSync(new URL("../dist/favicon.svg", import.meta.url)));
});

test("renders the StoryForge product shell", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom" });
  try {
    const { default: Home } = await server.ssrLoadModule("/app/page.tsx");
    const html = renderToStaticMarkup(createElement(Home));
    assert.match(html, /把一本书，讲给更多人听/);
    assert.match(html, /<b>零花<\/b>/);
    assert.match(html, /class="brand-mark">零<\/span>/);
    assert.match(html, /开始新制作/);
    assert.match(html, /我的作品/);
    assert.doesNotMatch(html, /codex-preview|loading-skeleton/i);
  } finally {
    await server.close();
  }
});

test("speech controls reflect HD rate limits and only advertise supported styles", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom" });
  try {
    const { SpeechRateControl, SpeechStyleControl } = await server.ssrLoadModule("/app/features/settings/SelectionControls.tsx");
    const hd = renderToStaticMarkup(createElement(SpeechRateControl, { voice: "zh-CN-Xiaoxiao:DragonHDFlashLatestNeural", value: -20, onChange() {} }));
    assert.match(hd, /音色自动控制/);
    assert.doesNotMatch(hd, /type="range"|-20%/);
    const normal = renderToStaticMarkup(createElement(SpeechRateControl, { voice: "zh-CN-XiaoxiaoNeural", value: -20, onChange() {} }));
    assert.match(normal, /type="range"/);
    const styled = renderToStaticMarkup(createElement(SpeechStyleControl, { voices: [{ short_name: "test", styles: ["chat"] }], voice: "test", value: "chat", onChange() {} }));
    assert.match(styled, /value="chat" selected/);
    assert.doesNotMatch(styled, /value="story"/);
    const automatic = renderToStaticMarkup(createElement(SpeechStyleControl, { voices: [], voice: "unknown", value: "chat", onChange() {} }));
    assert.match(automatic, /select[^>]+disabled/);
    assert.match(automatic, /自动（由音色判断）/);
  } finally {
    await server.close();
  }
});

test("narration controls distinguish voice filtering from supported role parameters", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: "custom" });
  try {
    const { NarrationControls } = await server.ssrLoadModule("/app/features/settings/NarrationControls.tsx");
    const { normalizeVoiceItem } = await server.ssrLoadModule("/app/features/voices/voice-catalog.ts");
    const voices = [normalizeVoiceItem({ short_name: "zh-CN-XiaomoNeural", locale: "zh-CN", styles: ["calm"], roles: ["YoungAdultFemale"], scenarios: ["narration"], personalities: ["warm"] })];
    const props = { voices, voice: voices[0].short_name, rate: 0, style: "calm", role: "YoungAdultFemale", filters: { language: "en", locale: "", scenario: "", personality: "" }, onFilters() {}, onVoice() {}, onRate() {}, onStyle() {}, onRole() {} };
    const html = renderToStaticMarkup(createElement(NarrationControls, props));
    for (const title of ["语言", "地区", "场景", "性格", "角色"]) assert.match(html, new RegExp(title));
    assert.match(html, /当前音色不符合筛选条件，已保留选中值/);
    assert.match(html, /value="YoungAdultFemale" selected/);
    const automatic = renderToStaticMarkup(createElement(NarrationControls, { ...props, style: "", role: "" }));
    assert.match(automatic, /角色<select[^>]*disabled/);
    assert.match(automatic, /请先选择说话风格/);
    const bilingual = [...voices, normalizeVoiceItem({ short_name: "en-US-JennyNeural", locale: "en-US", scenarios: ["narration"], personalities: ["warm"] })];
    const selectedRegion = renderToStaticMarkup(createElement(NarrationControls, { ...props, voices: bilingual, filters: { ...props.filters, language: "zh", locale: "zh-CN" } }));
    assert.match(selectedRegion, /value="en"/);
  } finally {
    await server.close();
  }
});
