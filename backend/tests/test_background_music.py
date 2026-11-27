import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import backend.main as main
from backend.modules.media import music as catalog
from backend.modules.workflows import executor
from backend.integrations.subtitles import write_subtitle_files
from backend.tests.test_speech import pcm


class BackgroundMusicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for field, value in (("DB_PATH", root / "state.db"), ("MEDIA", root / "media"),
                             ("BACKGROUND_MUSIC", root / "music")):
            changer = patch.object(main, field, value)
            changer.start()
            self.addCleanup(changer.stop)
        main.MEDIA.mkdir()
        main.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.addCleanup(main.REGENERATING_AUDIO.clear)

    def upload(self, music_id=None, content=None, **params):
        endpoint = f"/api/background-music/{music_id}/upload" if music_id else "/api/background-music/upload"
        request = self.client.put if music_id else self.client.post
        return request(endpoint, params={"name": "本地夜读", "category": "安静", "filename": "夜读.wav", **params},
                       content=pcm(.2, 2000) if content is None else content,
                       headers={"Content-Type": "application/octet-stream"})

    def create(self, **options):
        with patch.object(main, "process_workflow", AsyncMock()):
            response = self.client.post("/api/workflows", json={"book_title": "测试书", **options})
        self.assertEqual(response.status_code, 202, response.text)
        return self.client.get(f"/api/workflows/{response.json()['id']}").json()

    def test_legacy_migration_preserves_remote_music_and_default(self):
        with main.db() as conn:
            conn.execute("DROP TABLE background_music")
            conn.execute("CREATE TABLE background_music (id TEXT PRIMARY KEY, name TEXT, url TEXT, category TEXT, created_at INTEGER, is_default INTEGER)")
            conn.execute("INSERT INTO background_music VALUES('old','旧音乐','https://example.com/a.mp3','阅读',1,1)")
        main.init_db()
        main.init_db()
        saved = self.client.get("/api/background-music").json()["default_item"]
        self.assertEqual((saved["id"], saved["source_type"], saved["original_filename"]), ("old", "https", ""))
        self.assertEqual(saved["url"], "https://example.com/a.mp3")

    def test_upload_preview_range_edit_replace_and_delete_preserve_files(self):
        uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        item = uploaded.json()
        self.assertEqual((item["source_type"], item["original_filename"]), ("local", "夜读.wav"))
        self.assertEqual(self.client.get(item["url"]).content, pcm(.2, 2000))
        response = self.client.get(item["url"], headers={"Range": "bytes=0-15"})
        self.assertEqual((response.status_code, response.content), (206, pcm(.2, 2000)[:16]))
        endpoint = f"/api/background-music/{item['id']}"
        self.client.put(endpoint + "/default", json={"is_default": True})
        edited = self.client.put(endpoint, json={**item, "name": "新名称", "category": "治愈"})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["original_filename"], "夜读.wav")
        self.assertTrue(edited.json()["is_default"])
        listing = self.client.get("/api/background-music", params={"q": "治愈", "page_size": 1}).json()
        self.assertEqual(listing["items"][0]["id"], item["id"])
        replacement = self.upload(item["id"], content=pcm(.3, 1000), filename="更换.wav").json()
        self.assertEqual(replacement["id"], item["id"])
        self.assertTrue(replacement["is_default"])
        self.assertNotEqual(replacement["url"], item["url"])
        remote = self.client.put(endpoint, json={"name": "在线音乐", "url": "https://example.com/music.mp3"})
        self.assertEqual(remote.status_code, 200)
        self.assertEqual(remote.json()["source_type"], "https")
        self.assertEqual(remote.json()["original_filename"], "")
        self.assertTrue(remote.json()["is_default"])
        local = self.upload(item["id"]).json()
        self.assertTrue(local["is_default"])
        self.assertEqual(self.client.delete(endpoint).status_code, 204)
        for old in (item, replacement, local):
            self.assertEqual(self.client.get(old["url"]).status_code, 200)

    def test_invalid_uploads_and_forbidden_file_references(self):
        for content, filename in ((b"", "a.wav"), (b"not audio", "a.mp3"), (pcm(.1), "a.exe")):
            self.assertEqual(self.upload(content=content, filename=filename).status_code, 422)
        with patch.object(catalog, "MAX_MUSIC_BYTES", 100):
            self.assertEqual(self.upload().status_code, 413)
        with patch.object(catalog, "_validate_music", side_effect=FileNotFoundError("ffprobe")):
            self.assertEqual(self.upload().status_code, 503)
        self.assertEqual(self.upload(name="   ").status_code, 422)
        self.assertEqual(self.upload(music_id="missing").status_code, 404)
        with patch.object(catalog, "create_music", side_effect=sqlite3.OperationalError("write failed")):
            with self.assertRaises(sqlite3.OperationalError):
                self.upload()
        self.assertEqual(list(main.BACKGROUND_MUSIC.iterdir()), [])
        self.assertEqual(self.client.get("/api/background-music").json()["total"], 0)
        item = self.upload().json()
        for source_type in ("local", "https"):
            response = self.client.post("/api/background-music", json={"name": "引用", "source_type": source_type, "url": item["url"]})
            self.assertEqual(response.status_code, 422)
        other = self.upload().json()
        self.assertEqual(self.client.put(f"/api/background-music/{other['id']}", json={**item}).status_code, 422)
        for filename in ("state.db", "missing.wav", "..%2Fstate.db", "a" * 32 + ".exe"):
            self.assertEqual(self.client.get(catalog.MUSIC_FILE_PREFIX + filename).status_code, 404)
        with self.assertRaisesRegex(RuntimeError, "本地背景音乐"):
            asyncio.run(main.fetch_workflow_music(catalog.MUSIC_FILE_PREFIX + "../state.db", main.MEDIA, "test"))

    def test_single_batch_default_and_snapshots_use_local_music(self):
        item = self.upload().json()
        self.client.put(f"/api/background-music/{item['id']}/default", json={"is_default": True})
        for options in ({}, {"background_music_id": item["id"]}):
            workflow = self.create(**options)
            self.assertEqual(workflow["background_music"]["source_type"], "local")
            self.assertEqual(workflow["creation_params"]["background_music"]["url"], item["url"])
        self.assertIsNone(self.create(background_music_id=None)["background_music"])
        with patch.object(main, "process_workflow", AsyncMock()):
            batch = self.client.post("/api/workflows/batch", json={"books": [{"book_title": "甲"}, {"book_title": "乙"}], "background_music_id": item["id"]})
        self.assertEqual(batch.status_code, 202, batch.text)
        for entry in batch.json()["workflows"]:
            task = self.client.get(f"/api/workflows/{entry['id']}").json()
            folder = main.MEDIA / task["output_dir"]
            with patch.object(main, "download_background_music", AsyncMock(side_effect=AssertionError("local music must not use HTTP"))):
                path = asyncio.run(executor.prepare_background_music(task["id"], task, folder, main.fetch_workflow_music, main.save_workflow))
            self.assertEqual(path.read_bytes(), pcm(.2, 2000))
            self.assertEqual(path.parent, folder)
        # An old URL-only workflow still uses the remote downloader.
        with patch.object(main, "download_background_music", AsyncMock(return_value=main.MEDIA / "remote.wav")) as download:
            asyncio.run(main.fetch_workflow_music("https://example.com/a.wav", main.MEDIA, "legacy"))
        download.assert_awaited_once()

    def test_missing_local_music_retry_refreshes_source_and_preserves_mix_options(self):
        item = self.upload().json()
        task = self.create(background_music_id=item["id"], background_music_volume=.35, background_music_fade_in=1, background_music_fade_out=3)
        folder = main.MEDIA / task["output_dir"]
        catalog.local_music_path(main.BACKGROUND_MUSIC, item["url"].split("/")[-1]).unlink()
        with self.assertRaisesRegex(RuntimeError, "本地背景音乐"):
            asyncio.run(executor.prepare_background_music(task["id"], task, folder, main.fetch_workflow_music, main.save_workflow))
        main.save_workflow(task["id"], status="failed", step=3)
        self.client.put(f"/api/background-music/{item['id']}", json={"name": "远程替换", "url": "https://example.com/replaced.wav"})
        with patch.object(main, "process_workflow", AsyncMock()):
            self.assertEqual(self.client.post(f"/api/workflows/{task['id']}/retry").status_code, 202)
        updated = self.client.get(f"/api/workflows/{task['id']}").json()
        self.assertEqual(updated["background_music"]["source_type"], "https")
        self.assertEqual(updated["background_music"]["url"], "https://example.com/replaced.wav")
        self.assertEqual((updated["background_music_volume"], updated["background_music_fade_in"], updated["background_music_fade_out"]), (.35, 1, 3))
        main.save_workflow(task["id"], status="failed", step=3)
        replacement = self.upload(item["id"]).json()
        with patch.object(main, "process_workflow", AsyncMock()):
            self.client.post(f"/api/workflows/{task['id']}/retry")
        updated = self.client.get(f"/api/workflows/{task['id']}").json()
        self.assertEqual(updated["background_music"]["source_type"], "local")
        self.assertEqual(updated["background_music"]["url"], replacement["url"])

    def test_real_local_mix_regeneration_replace_and_rollback(self):
        item = self.upload().json()
        task = self.create(background_music_id=item["id"])
        endpoint = f"/api/workflows/{task['id']}"
        folder = main.MEDIA / task["output_dir"]
        main.save_workflow(task["id"], status="completed", payload_update={"polished_drafts": [{"id": "draft", "text": "本地音乐配音测试"}]})
        subtitle_inputs = []

        async def speech(_text, _voice, _rate, _settings, target):
            target.write_bytes(pcm(1))
            return target

        def subtitles(path, text, _language):
            subtitle_inputs.append(path)
            return write_subtitle_files(path, [{"start": 0, "end": .8, "text": text}])

        settings = {**main.DEFAULT_SETTINGS, "voice_format": "riff-24khz-16bit-mono-pcm"}
        with patch.object(main, "get_settings", return_value=settings), patch.object(main, "speech", side_effect=speech), \
             patch.object(main, "generate_subtitles", side_effect=subtitles):
            def regenerate(**options):
                response = self.client.post(endpoint + "/regenerate-audio", json={"voice": "zh-CN-XiaoxiaoNeural", "background_music_id": item["id"], **options})
                self.assertEqual(response.status_code, 202)
                return self.client.get(endpoint).json()

            initial = regenerate()
            self.assertEqual(initial["audio_error"], "")
            audio = initial["audio"][0]
            original = folder / Path(audio["original_url"]).name
            mixed = folder / Path(audio["url"]).name
            self.assertEqual(subtitle_inputs, [original])
            self.assertEqual(original.read_bytes(), pcm(1))
            self.assertNotEqual(original.read_bytes(), mixed.read_bytes())
            with patch.object(executor, "mix_background_music", side_effect=RuntimeError("混音失败")):
                failed = regenerate(background_music_volume=.6)
            self.assertIn("混音失败", failed["audio_error"])
            for key in ("audio", "subtitles", "background_music", "background_music_file", "creation_params"):
                self.assertEqual(failed[key], initial[key])
            self.assertTrue(mixed.is_file())
            replacement = self.upload(item["id"], content=pcm(.3, 4000)).json()
            updated = regenerate(background_music_volume=.3)
            self.assertEqual(updated["audio_error"], "")
            self.assertEqual(updated["background_music"]["url"], replacement["url"])
            self.assertNotEqual(updated["background_music_file"], initial["background_music_file"])
            self.assertEqual((folder / updated["background_music_file"]).read_bytes(), pcm(.3, 4000))
            self.assertEqual(updated["creation_params"]["background_music_volume"], .3)
            # Deleted catalog entries keep the immutable source available for old snapshots.
            self.client.delete(f"/api/background-music/{item['id']}")
            (folder / updated["background_music_file"]).unlink()
            restored = regenerate()
            self.assertEqual(restored["audio_error"], "")
            self.assertEqual(restored["background_music"], updated["background_music"])
            removed = regenerate(background_music_id=None)
            self.assertIsNone(removed["background_music_file"])
            self.assertEqual(removed["audio"][0]["url"], removed["audio"][0]["original_url"])


if __name__ == "__main__":
    unittest.main()
