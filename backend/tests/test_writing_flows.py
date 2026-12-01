import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import backend.main as main
from backend.modules.workflows.broadcast import BroadcastWriter, STAGES, WorkflowDeleted, writing_pipeline
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS


class WritingFlowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, path in (("DB_PATH", Path(temp.name) / "test.db"), ("MEDIA", Path(temp.name) / "media")):
            patcher = patch.object(main, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        main.MEDIA.mkdir()
        main.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def flow(self, **changes):
        value = {"kind": "writing", "name": "阅读分享", "text": "面向普通读者",
                 "steps": [{"id": "first", "name": "初稿", "text": "生成初稿"},
                           {"id": "second", "name": "定稿", "text": "整理上一环节的正文"}], **changes}
        response = self.client.post("/api/prompts", json=value)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_flow_crud_snapshot_and_idempotent_migration(self):
        flow = self.flow()
        with patch.object(main, "process_workflow", AsyncMock()):
            created = self.client.post("/api/workflows", json={"book_title": "测试书", "writing_prompt_ids": [flow["id"]]})
        self.assertEqual(created.status_code, 202)
        wid = created.json()["id"]
        changed = {**flow, "steps": [flow["steps"][1]], "name": "更新后的流程"}
        self.assertEqual(self.client.put(f"/api/prompts/{flow['id']}", json=changed).json()["steps"], changed["steps"])
        main.init_db()
        main.init_db()
        saved = next(item for item in self.client.get("/api/prompts").json() if item["id"] == flow["id"])
        self.assertEqual(saved["steps"], changed["steps"])
        self.assertEqual(self.client.delete(f"/api/prompts/{flow['id']}").status_code, 204)
        snapshot = self.client.get(f"/api/workflows/{wid}").json()
        self.assertEqual(snapshot["writing_prompts"][0]["steps"], flow["steps"])
        self.assertEqual(snapshot["creation_params"]["writing_prompts"][0]["steps"], flow["steps"])
        self.assertEqual(self.client.post("/api/workflows", json={"book_title": "测试书", "writing_prompt_ids": [flow["id"]]}).status_code, 422)

    def test_single_selection_is_enforced_for_single_and_batch(self):
        for key in ("writing_prompt_ids", "cover_prompt_ids"):
            options = {key: ["one", "two"]}
            self.assertEqual(self.client.post("/api/workflows", json={"book_title": "书", **options}).status_code, 422)
            self.assertEqual(self.client.post("/api/workflows/batch", json={"books": [{"book_title": "书"}], **options}).status_code, 422)
        flow = self.flow()
        with patch.object(main, "process_workflows_parallel", AsyncMock()):
            batch = self.client.post("/api/workflows/batch", json={"books": [{"book_title": "甲"}, {"book_title": "乙"}], "writing_prompt_ids": [flow["id"]]})
        self.assertEqual(batch.status_code, 202)
        for item in batch.json()["workflows"]:
            snapshot = self.client.get(f"/api/workflows/{item['id']}").json()
            self.assertEqual(snapshot["writing_prompts"][0]["steps"], flow["steps"])
            self.assertEqual(len(snapshot["writing_prompts"]), 1)
            self.assertEqual(len(snapshot["voices"]), 1)

    def test_chapter_option_defaults_off_and_is_snapshotted_for_single_and_batch(self):
        with patch.object(main, 'process_workflow', AsyncMock()), patch.object(main, 'process_workflows_parallel', AsyncMock()):
            for enabled in (None, False, True):
                options = {} if enabled is None else {'generate_chapters': enabled}
                single = self.client.post('/api/workflows', json={'book_title': '甲', **options})
                batch = self.client.post('/api/workflows/batch', json={'books': [{'book_title':'乙'}, {'book_title':'丙'}], **options})
                self.assertEqual(single.status_code, 202, single.text)
                self.assertEqual(batch.status_code, 202, batch.text)
                for item in [single.json(), *batch.json()['workflows']]:
                    task = self.client.get(f"/api/workflows/{item['id']}").json()
                    self.assertEqual(task['generate_chapters'], bool(enabled))
                    self.assertEqual(task['creation_params']['generate_chapters'], bool(enabled))

    def test_video_ratios_cover_validation_defaults_and_batch_snapshot(self):
        cover = self.client.post('/api/prompts', json={'kind':'cover','name':'仅方形','text':'方形封面','image_sizes':['1:1']})
        self.assertEqual(cover.status_code, 201)
        cover_id = cover.json()['id']
        options = {'cover_prompt_ids':[cover_id], 'video_ratios':['3:4','4:3']}
        for endpoint, books in (('/api/workflows', {'book_title':'测试'}), ('/api/workflows/batch', {'books':[{'book_title':'甲'},{'book_title':'乙'}]})):
            for ratios in ([], ['1:1'], ['bad']):
                self.assertEqual(self.client.post(endpoint, json={**books, **options, 'video_ratios':ratios}).status_code, 422)
            response = self.client.post(endpoint, json={**books, **options})
            self.assertEqual(response.status_code, 422)
            self.assertIn('3:4、4:3', response.json()['detail'])
        self.assertEqual(self.client.get('/api/workflows').json(), [])
        self.assertEqual(self.client.put(f'/api/prompts/{cover_id}', json={'name':'四三封面','text':'封面','image_sizes':['1:1','3:4','4:3']}).status_code, 200)
        main.init_db()
        saved = next(t for t in self.client.get('/api/prompts').json() if t['id']==cover_id)
        self.assertEqual(saved['image_sizes'], ['1:1','3:4','4:3'])
        with patch.object(main, 'process_workflow', AsyncMock()), patch.object(main, 'process_workflows_parallel', AsyncMock()):
            single = self.client.post('/api/workflows', json={'book_title':'单本', **options})
            batch = self.client.post('/api/workflows/batch', json={'books':[{'book_title':'甲'},{'book_title':'乙'}], **options})
            local = self.client.post('/api/workflows', json={'book_title':'本地', 'local_cover':True, 'video_ratios':['3:4']})
        self.assertEqual(single.status_code, 202)
        self.assertEqual(batch.status_code, 202)
        self.assertEqual(local.status_code, 202)
        for wid in [single.json()['id'], *[w['id'] for w in batch.json()['workflows']]]:
            task = self.client.get(f'/api/workflows/{wid}').json()
            self.assertEqual(task['video_ratios'], ['3:4','4:3'])
            self.assertEqual(task['creation_params']['video_ratios'], ['3:4','4:3'])
            self.assertEqual([task[k] for k in ('background_music_volume','background_music_fade_in','background_music_fade_out')], [.2,0,5])
        self.assertEqual(self.client.get(f"/api/workflows/{local.json()['id']}").json()['video_ratios'], ['3:4'])

    def test_invalid_steps_cannot_replace_saved_flow(self):
        flow = self.flow()
        invalid = [[], [flow["steps"][0]] * 2,
                   [{"id": "plan", "name": "策划", "text": "仅策划"}],
                   [{"id": "review", "name": "审核", "text": "审核"}, flow["steps"][0]],
                   [{"id": "new", "name": "  ", "text": "提示"}],
                   [{"id": "new", "name": "步骤", "text": "  "}]]
        for steps in invalid:
            with self.subTest(steps=steps):
                response = self.client.put(f"/api/prompts/{flow['id']}", json={**flow, "steps": steps})
                self.assertEqual(response.status_code, 422)
        saved = next(item for item in self.client.get("/api/prompts").json() if item["id"] == flow["id"])
        self.assertEqual(saved["steps"], flow["steps"])
        self.assertEqual(self.client.put(f"/api/prompts/{flow['id']}", json={"name": "改名", "text": "新偏好"}).json()["steps"], flow["steps"])

    def test_old_templates_gain_all_six_editable_prompts(self):
        items = self.client.get("/api/prompts").json()
        for item in items:
            if item["kind"] == "writing":
                self.assertEqual([step["id"] for step in item["steps"]], list(STAGES))
                self.assertTrue(all(step["text"].endswith(STAGES[step["id"]][2]) for step in item["steps"]))
        with main.db() as conn:
            conn.execute("UPDATE prompt_templates SET steps=NULL WHERE kind='writing'")
        main.init_db()
        self.assertEqual(self.client.get("/api/prompts").json(), items)

    def test_singleton_save_validates_both_before_writing(self):
        endpoint = "/api/prompts/singletons"
        before = self.client.get(endpoint).json()
        result = self.client.put(endpoint, json={"book_description": {"text": " 新简介 "}, "video_title": {"text": " "}})
        self.assertEqual(result.status_code, 422)
        self.assertEqual(self.client.get(endpoint).json(), before)
        result = self.client.put(endpoint, json={"book_description": {"text": " 新简介 "}, "video_title": {"text": " 新标题 "}})
        self.assertEqual(result.status_code, 200)
        self.assertEqual({item["kind"]: item["text"] for item in result.json()}, {**DEFAULT_SINGLETONS, "book_description": "新简介", "video_title": "新标题"})

    def test_custom_steps_run_in_saved_order_and_receive_previous_output(self):
        flow = self.flow()
        for steps in (flow["steps"], list(reversed(flow["steps"])), [flow["steps"][1]]):
            calls = []

            async def llm(messages, _settings):
                data = json.loads(messages[1]["content"])
                self.assertEqual(list(data["previous_steps"]), [step["id"] for step in steps[:len(calls)]])
                if calls:
                    self.assertIn("正文1", data["previous_steps"].values())
                calls.append(messages[0]["content"])
                return f"正文{len(calls)}"

            writer = BroadcastWriter(llm, {}, {"book_title": "书"}, lambda: False)
            original, final, score = asyncio.run(writer.write({}, {**flow, "steps": steps}))
            self.assertEqual(calls, [step["text"] for step in steps])
            self.assertEqual((original, final, score), ("正文1", f"正文{len(steps)}", None))

    def test_modified_research_and_review_prompts_are_used(self):
        steps = writing_pipeline()["stages"]
        steps = [{**step, "text": "我的要求：" + step["text"]} for step in steps if step["id"] in ("research", "draft", "review")]
        calls = []

        async def llm(messages, _settings):
            calls.append(messages[0]["content"])
            if len(calls) == 1:
                data = json.loads(messages[1]["content"])
                self.assertEqual(data["generation_preferences"]["video_title"], "指定标题风格")
                return json.dumps({"match_status": "identified", "author": "作者", "description": "简介", "video_title": "标题", "evidence": [], "interpretations": [], "unknowns": []})
            if len(calls) == 2:
                return "实际文稿"
            return '{"score":95,"critical_issues":[],"suggestions":[],"revision_stage":"none"}'

        writer = BroadcastWriter(llm, {}, {"book_title": "书"}, lambda: False, singleton_prompts={"video_title": "指定标题风格"})
        result = asyncio.run(writer.write({}, {"text": "流程要求", "steps": steps}))
        self.assertEqual(calls, [step["text"] for step in steps])
        self.assertEqual(result, ("实际文稿", "实际文稿", 95))
        self.assertEqual(writer.analysis["video_title"], "标题")

    def test_deleted_workflow_stops_before_next_step(self):
        llm = AsyncMock(return_value="正文")
        writer = BroadcastWriter(llm, {}, {"book_title": "书"}, lambda: True)
        with self.assertRaises(WorkflowDeleted):
            asyncio.run(writer.write({}, self.flow()))
        llm.assert_not_awaited()

    def test_executor_uses_custom_flow_and_singleton_prompts_without_research_step(self):
        flow = self.flow()
        self.client.put("/api/prompts/singletons", json={"book_description": {"text": "简短简介"}, "video_title": {"text": "中性标题"}})
        with patch.object(main, "process_workflow", AsyncMock()):
            created = self.client.post("/api/workflows", json={"book_title": "测试书", "writing_prompt_ids": [flow["id"]]})
        calls = []

        async def llm(messages, _settings):
            calls.append(messages)
            if len(calls) < 3:
                return f"文稿{len(calls)}"
            data = json.loads(messages[1]["content"])
            self.assertEqual(data["script"], "文稿2")
            self.assertEqual(data["generation_preferences"], {"book_description": "简短简介", "video_title": "中性标题"})
            return '{"description":"模型简介","video_title":"模型标题"}'

        with patch.object(main, "llm", side_effect=llm), patch.object(main, "search_book", AsyncMock(return_value=[])), \
             patch.object(main, "speech", AsyncMock(side_effect=RuntimeError("已捕获配音输入"))) as speech:
            asyncio.run(main.process_workflow(created.json()["id"]))
        speech.assert_awaited_once()
        self.assertEqual(speech.await_args.args[0], "文稿2")
        task = self.client.get(f"/api/workflows/{created.json()['id']}").json()
        self.assertEqual(task["description"], "模型简介")
        self.assertEqual(task["video_title"], "模型标题")
        self.assertEqual(len(task["original_drafts"]), 1)
        self.assertEqual(len(task["polished_drafts"]), 1)
        self.assertEqual(task["original_drafts"][0]["text"], "文稿1")
