import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
import backend.main as main
from backend.modules.workflows.broadcast import BroadcastWriter
from backend.modules.media.storage import with_video_paths
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for name, path in (("DB_PATH", root / "state.db"), ("MEDIA", root / "media")):
            patcher = patch.object(main, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        main.MEDIA.mkdir()
        main.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def create(self):
        with patch.object(main, "process_workflow", AsyncMock()):
            result = self.client.post("/api/workflows", json={"book_title": "测试书", "voice": "original"})
        self.assertEqual(result.status_code, 202)
        return self.client.get(f"/api/workflows/{result.json()['id']}").json()

    def test_singletons_persist_and_validate(self):
        endpoint = "/api/prompts/singletons"
        self.assertEqual(len(self.client.get(endpoint).json()), 4)
        self.assertEqual(self.client.put(endpoint + "/book_description", json={"text": "  新简介要求  "}).json()["text"], "新简介要求")
        main.init_db()
        prompts = {p["kind"]: p["text"] for p in self.client.get(endpoint).json()}
        self.assertEqual(prompts["book_description"], "新简介要求")
        self.assertTrue(prompts["video_title"])
        self.assertEqual(self.client.put(endpoint + "/video_title", json={"text": "  "}).status_code, 422)
        self.assertEqual(self.client.put(endpoint + "/other", json={"text": "text"}).status_code, 400)
        self.assertEqual(len(self.client.get("/api/prompts").json()), 4)

    def test_creation_snapshot_and_batch(self):
        before = self.create()
        main.save_workflow(before["id"], payload_update={"voices": ["replacement"]})
        self.client.put("/api/prompts/singletons/video_title", json={"text": "新标题要求"})
        self.client.put("/api/prompts/singletons/chapter_generation", json={"text": "批量章节规则"})
        after = self.client.get(f"/api/workflows/{before['id']}").json()
        self.assertEqual(after["creation_params"]["voices"], ["original"])
        self.assertEqual(after["singleton_prompts"], before["singleton_prompts"])
        with patch.object(main, "process_workflows_parallel", AsyncMock()):
            batch = self.client.post("/api/workflows/batch", json={"books": [{"book_title": "甲"}, {"book_title": "乙"}]}).json()
        for item in batch["workflows"]:
            task = self.client.get(f"/api/workflows/{item['id']}").json()
            self.assertEqual(task["singleton_prompts"]["video_title"], "新标题要求")
            self.assertEqual(task["singleton_prompts"]["chapter_generation"], "批量章节规则")
            self.assertEqual(task["creation_params"]["book_title"], item["book_title"])

    def test_legacy_general_prompt_table_migrates_without_changing_saved_values(self):
        task = self.create()
        with main.db() as conn:
            conn.execute("DROP TABLE singleton_prompts")
            conn.execute("CREATE TABLE singleton_prompts (kind TEXT PRIMARY KEY CHECK(kind IN ('book_description','video_title')), text TEXT NOT NULL)")
            conn.executemany("INSERT INTO singleton_prompts VALUES(?,?)", [("book_description", "我的简介要求"), ("video_title", "我的标题要求")])
        main.init_db()
        main.init_db()
        values = {item["kind"]: item["text"] for item in self.client.get("/api/prompts/singletons").json()}
        self.assertEqual(values, {"book_description": "我的简介要求", "video_title": "我的标题要求",
                                  "subtitle_refinement": DEFAULT_SINGLETONS["subtitle_refinement"],
                                  "chapter_generation": DEFAULT_SINGLETONS["chapter_generation"]})
        self.assertEqual(self.client.get(f"/api/workflows/{task['id']}").json()["singleton_prompts"], task["singleton_prompts"])

    def test_previous_three_prompt_schema_preserves_custom_values_and_workflow_snapshots(self):
        stored = {kind:f'自定义 {kind}' for kind in DEFAULT_SINGLETONS if kind != 'chapter_generation'}
        with main.db() as conn:
            conn.execute('DROP TABLE singleton_prompts')
            conn.execute("CREATE TABLE singleton_prompts (kind TEXT PRIMARY KEY CHECK(kind IN ('book_description','video_title','subtitle_refinement')), text TEXT NOT NULL)")
            conn.executemany('INSERT INTO singleton_prompts VALUES(?,?)',stored.items())
        before = self.create()
        main.init_db()
        main.init_db()
        saved = {item['kind']:item['text'] for item in self.client.get('/api/prompts/singletons').json()}
        self.assertEqual(saved,{**stored,'chapter_generation':DEFAULT_SINGLETONS['chapter_generation']})
        self.assertEqual(self.client.get(f"/api/workflows/{before['id']}").json()['singleton_prompts'],stored)
        self.assertEqual(self.client.put('/api/prompts/singletons/chapter_generation',json={'text':' 新章节要求 '}).status_code,200)
        main.init_db()
        self.assertEqual(self.create()['singleton_prompts']['chapter_generation'],'新章节要求')

    def test_four_general_prompts_save_atomically_and_new_workflows_snapshot_them(self):
        endpoint = "/api/prompts/singletons"
        before = self.create()
        value = {kind: {"text": f"我的 {kind} 提示词"} for kind in DEFAULT_SINGLETONS}
        for kind in ('subtitle_refinement','chapter_generation'):
            failed = self.client.put(endpoint, json={**value, kind: {"text": "  "}})
            self.assertEqual(failed.status_code, 422)
            self.assertEqual({item["kind"]: item["text"] for item in self.client.get(endpoint).json()}, DEFAULT_SINGLETONS)
        response = self.client.put(endpoint, json=value)
        self.assertEqual(response.status_code, 200)
        saved = {item["kind"]: item["text"] for item in response.json()}
        self.assertEqual(saved, {kind: item["text"] for kind, item in value.items()})
        self.assertEqual(self.create()["singleton_prompts"], saved)
        self.assertEqual(self.client.get(f"/api/workflows/{before['id']}").json()["singleton_prompts"], before["singleton_prompts"])
        legacy = {kind: value[kind] for kind in ("book_description", "video_title")}
        self.assertEqual(self.client.put(endpoint, json=legacy).status_code, 200)
        self.assertEqual({item["kind"]: item["text"] for item in self.client.get(endpoint).json()}, saved)

    def test_research_uses_snapshots_and_requires_metadata(self):
        response = {"match_status": "identified", "author": "作者", "description": "简介", "video_title": "标题", "evidence": [], "interpretations": [], "unknowns": []}
        llm = AsyncMock(return_value=json.dumps(response))
        writer = BroadcastWriter(llm, {}, {"book_title": "书"}, lambda: False,
                                 singleton_prompts={"video_title": "指定标题要求", "subtitle_refinement": "字幕专用规则不用于书籍研究"})
        self.assertEqual(asyncio.run(writer.research())["video_title"], "标题")
        self.assertIn("指定标题要求", llm.call_args.args[0][1]["content"])
        self.assertNotIn("字幕专用规则", llm.call_args.args[0][1]["content"])
        for key in ("description", "video_title"):
            llm.return_value = json.dumps({**response, key: " "})
            with self.assertRaises(ValueError):
                asyncio.run(writer.research())
        llm.return_value = None
        self.assertEqual(asyncio.run(writer.research()), {})

    def test_video_paths_include_only_current_existing_workflow_files(self):
        task = self.create()
        folder = main.MEDIA / task["output_dir"]
        (folder / "horizontal.mp4").write_bytes(b"video")
        videos = [{"url": f"/media/{task['output_dir']}/horizontal.mp4"},
                  {"url": f"/media/{task['output_dir']}/missing.mp4"},
                  {"url": f"/media/{task['output_dir']}/../outside.mp4"},
                  {"url": "/media/another/video.mp4"}]
        main.save_workflow(task["id"], status="completed", payload_update={"videos": videos})
        for result in (self.client.get(f"/api/workflows/{task['id']}").json(), self.client.get("/api/workflows").json()[0]):
            self.assertEqual(result["videos"][0]["absolute_path"], str((folder / "horizontal.mp4").resolve()))
            self.assertTrue(all(v["absolute_path"] is None for v in result["videos"][1:]))
        (folder / "horizontal.mp4").unlink()
        self.assertIsNone(with_video_paths({**task, "videos": videos}, main.MEDIA)["videos"][0]["absolute_path"])

if __name__ == "__main__":
    unittest.main()
