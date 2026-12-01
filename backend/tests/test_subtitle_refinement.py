import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.integrations.subtitle_refinement import optimize_subtitles, regroup_cues
from backend.integrations.subtitles import write_subtitle_files
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS


class SubtitleRefinementTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audio = Path(self.temp.name) / "narration.wav"
        self.text = "今天我们一起聊聊这本书它值得认真阅读"
        self.lines = ["今天我们一起聊聊这本书", "它值得认真阅读"]
        words = [{"word": char, "start": round(index * .18, 3), "end": round(index * .18 + .15, 3)}
                 for index, char in enumerate(self.text)]
        cues = [{"start": group[0]["start"], "end": group[-1]["end"], "text": "".join(word["word"] for word in group), "words": group}
                for group in (words[:2], words[2:])]
        self.paths = write_subtitle_files(self.audio, cues)
        self.original = {kind: path.read_bytes() for kind, path in self.paths.items()}
        self.cues = json.loads(self.paths["json"].read_text(encoding="utf-8"))["segments"]
        self.settings = {"text_api_key": "test", "model": "test-model"}

    async def test_natural_phrases_retain_all_text_and_exact_word_timestamps(self):
        llm = AsyncMock(return_value=json.dumps({"lines": self.lines}, ensure_ascii=False))
        self.assertTrue(await optimize_subtitles(self.audio, self.text, self.settings, llm))
        llm.assert_awaited_once()
        self.assertEqual(llm.await_args.args[2], "字幕断句优化")
        result = json.loads(self.paths["json"].read_text(encoding="utf-8"))
        self.assertEqual(result["text"], self.text)
        self.assertEqual([cue["text"] for cue in result["segments"]], self.lines)
        before = [word for cue in self.cues for word in cue["words"]]
        after = [word for cue in result["segments"] for word in cue["words"]]
        self.assertEqual(after, before)
        for cue in result["segments"]:
            self.assertEqual(cue["start"], cue["words"][0]["start"])
            self.assertEqual(cue["end"], cue["words"][-1]["end"])
        staged = write_subtitle_files(self.audio.with_name("video-staged.wav"), result["segments"], prepared=True)
        self.assertEqual(staged["srt"].read_bytes(), self.paths["srt"].read_bytes())

    async def test_invalid_model_results_leave_all_original_files_unchanged(self):
        for response in ("not JSON", "{}", '{"lines":null}', '{"lines":[]}', '{"lines":[123]}',
                         json.dumps({"lines": [self.text]}),
                         json.dumps({"lines": ["AI改写了文稿"]}),
                         json.dumps({"lines": list(reversed(self.lines))})):
            with self.subTest(response=response):
                self.assertFalse(await optimize_subtitles(self.audio, self.text, self.settings, AsyncMock(return_value=response)))
                self.assertEqual({kind: path.read_bytes() for kind, path in self.paths.items()}, self.original)

    async def test_custom_subtitle_prompt_is_sent_to_the_model(self):
        llm = AsyncMock(return_value=json.dumps({"lines": self.lines}, ensure_ascii=False))
        self.assertTrue(await optimize_subtitles(self.audio, self.text, self.settings, llm, prompt="按照用户指定的语义规则断句"))
        self.assertEqual(llm.await_args.args[0][0]["content"], "按照用户指定的语义规则断句")

    async def test_timeout_falls_back_but_disk_errors_are_not_hidden(self):
        self.assertFalse(await optimize_subtitles(self.audio, self.text, self.settings, AsyncMock(side_effect=TimeoutError())))
        self.assertEqual({kind: path.read_bytes() for kind, path in self.paths.items()}, self.original)
        with patch("backend.integrations.subtitle_refinement.write_subtitle_files", side_effect=OSError("磁盘写入失败")):
            with self.assertRaises(OSError):
                await optimize_subtitles(self.audio, self.text, self.settings, AsyncMock(return_value=json.dumps({"lines": self.lines})))

    async def test_no_model_or_no_word_alignment_skips_the_request(self):
        llm = AsyncMock()
        self.assertFalse(await optimize_subtitles(self.audio, self.text, {}, llm))
        write_subtitle_files(self.audio, [{"start": 0, "end": 1, "text": "旧字幕"}])
        self.assertFalse(await optimize_subtitles(self.audio, "旧字幕", self.settings, llm))
        llm.assert_not_awaited()

    def test_long_silences_overlong_duration_and_splitting_words_are_rejected(self):
        for words, lines in (
            ([{"word": "罗辑", "start": 0, "end": 1}, {"word": "来了", "start": 1, "end": 2}], ["罗", "辑来了"]),
            ([{"word": "今天", "start": 0, "end": .5}, {"word": "读书", "start": 2, "end": 3}], ["今天读书"]),
            ([{"word": "缓慢", "start": 0, "end": 7}], ["缓慢"]),
        ):
            cue = {"start": 0, "end": words[-1]["end"], "text": "".join(word["word"] for word in words), "words": words}
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                regroup_cues([cue], lines)

    def test_english_spaces_and_numeric_tokens_are_preserved(self):
        words = [{"word": "We", "start": 0, "end": .3}, {"word": "trust", "start": .3, "end": .6},
                 {"word": "AI", "start": .6, "end": 1}]
        cue = {"start": 0, "end": 1, "text": "We trust AI", "words": words}
        result = regroup_cues([cue], ["We trust AI"])
        paths = write_subtitle_files(self.audio, result, prepared=True)
        self.assertEqual(paths["txt"].read_text(encoding="utf-8"), "We trust AI\n")
        cue = {"start": 0, "end": 1, "text": "3.14元", "words": [{"word": "3.14", "start": 0, "end": .5}, {"word": "元", "start": .5, "end": 1}]}
        self.assertEqual(regroup_cues([cue], ["3.14元"])[0]["text"], "3.14元")
        with self.assertRaises(ValueError):
            regroup_cues([cue], ["3.", "14元"])


class WorkflowSubtitleIntegrationTests(unittest.TestCase):
    def setUp(self):
        import backend.main as main
        from fastapi.testclient import TestClient
        self.main = main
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

    def test_creation_snapshots_and_audio_regeneration_uses_latest_general_prompts(self):
        from backend.modules.workflows import executor
        main = self.main
        with patch.object(main, "process_workflow", AsyncMock()):
            wid = self.client.post("/api/workflows", json={"book_title": "测试书", "background_music_id": None, "generate_chapters": True}).json()["id"]
        self.client.put('/api/prompts/singletons/chapter_generation',json={'text':'重新生成时使用最新章节要求'})

        async def speech(text, voice, rate, settings, target):
            target.write_bytes(b"audio")
            return target

        def subtitles(path, text, language):
            self.assertNotIn("<break", text)
            return write_subtitle_files(path, [{"start": 0, "end": 1, "text": "字幕"}])

        with patch.object(main, "get_settings", return_value=main.DEFAULT_SETTINGS), \
             patch.object(main, "llm", AsyncMock(return_value=None)), \
             patch.object(main, "search_book", AsyncMock(return_value=[])), \
             patch.object(main, "speech", side_effect=speech), \
             patch.object(main, "generate_subtitles", side_effect=subtitles), \
             patch.object(main, "generate_cover", AsyncMock(side_effect=RuntimeError("已验证字幕阶段"))), \
             patch.object(executor, "demo_copy", return_value='之前。<break time="350ms"/>之后。'), \
             patch.object(executor, "optimize_subtitles", AsyncMock(return_value=True)) as optimize, \
             patch.object(executor, "generate_chapters", AsyncMock(return_value=[{'title':'开篇','start':0}])) as chapters:
            asyncio.run(main.process_workflow(wid))
            optimize.assert_awaited_once()
            task = self.client.get(f"/api/workflows/{wid}").json()
            self.assertEqual(optimize.await_args.args[0].name, Path(task["audio"][0]["original_url"]).name)
            self.assertIs(optimize.await_args.args[3], main.llm)
            self.assertEqual(optimize.await_args.kwargs["prompt"], DEFAULT_SINGLETONS["subtitle_refinement"])
            self.assertEqual(optimize.await_args.args[1], "之前。之后。")
            chapters.assert_awaited_once()
            self.assertEqual(chapters.await_args.kwargs['prompt'],DEFAULT_SINGLETONS['chapter_generation'])
            self.client.put("/api/prompts/singletons/subtitle_refinement", json={"text": "重新生成时使用最新断句要求"})
            main.save_workflow(wid, status="completed")
            optimize.reset_mock()
            chapters.reset_mock()
            response = self.client.post(f"/api/workflows/{wid}/regenerate-audio", json={"voice": "en-US-JennyNeural"})
            self.assertEqual(response.status_code, 202)
            optimize.assert_awaited_once()
            updated = self.client.get(f"/api/workflows/{wid}").json()
            self.assertEqual(updated["audio_error"], "")
            self.assertEqual(optimize.await_args.args[0].name, Path(updated["audio"][0]["original_url"]).name)
            self.assertEqual(optimize.await_args.kwargs["prompt"], "重新生成时使用最新断句要求")
            self.assertEqual(optimize.await_args.args[1], "之前。之后。")
            self.assertEqual(updated["singleton_prompts"]["subtitle_refinement"], DEFAULT_SINGLETONS["subtitle_refinement"])
            chapters.assert_awaited_once()
            self.assertEqual(chapters.await_args.kwargs['prompt'],'重新生成时使用最新章节要求')
            self.assertEqual(updated['singleton_prompts']['chapter_generation'],DEFAULT_SINGLETONS['chapter_generation'])
