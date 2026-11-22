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
        self.assertEqual(len(self.client.get(endpoint).json()), 2)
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
        after = self.client.get(f"/api/workflows/{before['id']}").json()
        self.assertEqual(after["creation_params"]["voices"], ["original"])
        self.assertEqual(after["singleton_prompts"], before["singleton_prompts"])
        with patch.object(main, "process_workflows_parallel", AsyncMock()):
            batch = self.client.post("/api/workflows/batch", json={"books": [{"book_title": "甲"}, {"book_title": "乙"}]}).json()
        for item in batch["workflows"]:
            task = self.client.get(f"/api/workflows/{item['id']}").json()
            self.assertEqual(task["singleton_prompts"]["video_title"], "新标题要求")
            self.assertEqual(task["creation_params"]["book_title"], item["book_title"])

    def test_research_uses_snapshots_and_requires_metadata(self):
        response = {"match_status": "identified", "author": "作者", "description": "简介", "video_title": "标题", "evidence": [], "interpretations": [], "unknowns": []}
        llm = AsyncMock(return_value=json.dumps(response))
        writer = BroadcastWriter(llm, {}, {"book_title": "书"}, lambda: False, singleton_prompts={"video_title": "指定标题要求"})
        self.assertEqual(asyncio.run(writer.research())["video_title"], "标题")
        self.assertIn("指定标题要求", llm.call_args.args[0][1]["content"])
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
