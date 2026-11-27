import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

import backend.main as main
from backend.integrations.subtitles import write_subtitle_files
from backend.tests.test_speech import pcm


class SpeechPreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, path in (("DB_PATH", root / "state.db"), ("VOICE_SAMPLES", root / "samples"), ("MEDIA", root / "media")):
            changer = patch.object(main, name, path)
            changer.start()
            self.addCleanup(changer.stop)
        main.VOICE_SAMPLES.mkdir()
        main.MEDIA.mkdir()
        main.init_db()
        self.settings = {**main.DEFAULT_SETTINGS, "azure_speech_key": "stored-secret", "azure_speech_base": "https://saved.example"}
        changer = patch.object(main, "get_settings", return_value=self.settings)
        changer.start()
        self.addCleanup(changer.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.addCleanup(main.REGENERATING_AUDIO.clear)
        self.voice = "zh-CN-XiaomoNeural"
        self.body = {"text": "测试第一段。\n\n测试第二段。", "voice": self.voice,
                     "speech_style": "calm", "speech_role": "YoungAdultFemale", "speech_rate": -5,
                     "voice_format": "riff-24khz-16bit-mono-pcm", "azure_speech_key": "••••••••",
                     "azure_speech_base": "https://draft.example"}

    def provider(self, request):
        self.assertEqual(request.url.host, "draft.example")
        self.assertEqual(request.headers["Ocp-Apim-Subscription-Key"], "stored-secret")
        if request.method == "GET":
            return httpx.Response(200, json=[{"ShortName": self.voice, "StyleList": ["calm"], "RolePlayList": ["YoungAdultFemale"]}])
        root = ET.fromstring(request.content)
        expressions = root.findall(".//{https://www.w3.org/2001/mstts}express-as")
        self.assertEqual([node.attrib for node in expressions], [{"style": "calm", "role": "YoungAdultFemale"}] * 2)
        self.assertEqual([node.text for node in expressions], ["测试第一段。", "测试第二段。"])
        self.assertEqual(root.find(".//{http://www.w3.org/2001/10/synthesis}prosody").attrib["rate"], "-5%")
        return httpx.Response(200, content=pcm(1))

    def mock_client(self, respond):
        factory = httpx.AsyncClient
        return patch.object(main.httpx, "AsyncClient", side_effect=lambda **kwargs: factory(transport=httpx.MockTransport(respond), **kwargs))

    def test_unsaved_settings_preview_uses_real_ssml_and_preserves_state_and_files(self):
        saved = main.VOICE_SAMPLES / "existing.mp3"
        saved.write_bytes(b"existing preview")
        with main.db() as conn:
            before = conn.execute("SELECT payload FROM settings").fetchall()
        with self.mock_client(self.provider):
            response = self.client.post("/api/speech/preview", json=self.body)
        self.assertEqual(response.status_code, 200, response.text[:200])
        self.assertEqual(response.content, pcm(1))
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(list(main.VOICE_SAMPLES.iterdir()), [saved])
        with main.db() as conn:
            self.assertEqual(conn.execute("SELECT payload FROM settings").fetchall(), before)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0], 0)
            logs = [dict(row) for row in conn.execute("SELECT * FROM request_logs")]
        self.assertNotIn("stored-secret", json.dumps(logs))

    def test_role_or_style_rejected_before_synthesis_and_failed_preview_is_cleaned(self):
        for replacement in ({"speech_style": ""}, {"speech_role": "SeniorMale"}, {"speech_style": "chat"}):
            with self.mock_client(self.provider):
                response = self.client.post("/api/speech/preview", json={**self.body, **replacement})
            self.assertEqual(response.status_code, 422, response.text)
        with self.mock_client(lambda _request: httpx.Response(401)):
            response = self.client.post("/api/speech/preview", json=self.body)
        self.assertEqual(response.status_code, 502)
        self.assertIn("鉴权失败", response.json()["detail"])
        self.assertEqual(list(main.VOICE_SAMPLES.iterdir()), [])

    def test_text_limits_missing_key_and_non_playable_format(self):
        for text in ("   ", "测" * 1001):
            self.assertEqual(self.client.post("/api/speech/preview", json={**self.body, "text": text}).status_code, 422)
        self.assertEqual(self.client.post("/api/speech/preview", json={**self.body, "azure_speech_key": ""}).status_code, 503)
        self.assertEqual(self.client.post("/api/speech/preview", json={**self.body, "azure_speech_base": "https://example.com?key=secret"}).status_code, 422)
        async def synthesize(_text, _voice, _rate, settings, output):
            self.assertEqual(settings["voice_format"], "riff-24khz-16bit-mono-pcm")
            output.write_bytes(pcm(1))
            return output
        with patch.object(main, "speech", side_effect=synthesize):
            response = self.client.post("/api/speech/preview", json={**self.body, "voice_format": "raw-24khz-16bit-mono-pcm"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")

    def test_refresh_voices_with_draft_key_does_not_save_connection(self):
        with patch.object(main, "fetch_voice_items", AsyncMock(return_value=([{"short_name": self.voice}], False))) as fetch:
            response = self.client.post("/api/voices", json={"azure_speech_base": "https://new.example/", "azure_speech_key": "new-secret"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["voices"], [self.voice])
        passed = fetch.call_args.args[0]
        self.assertEqual(passed["azure_speech_base"], "https://new.example")
        self.assertEqual(passed["azure_speech_key"], "new-secret")
        self.assertEqual(self.settings["azure_speech_key"], "stored-secret")
        with patch.object(main, "fetch_voice_items", AsyncMock(return_value=([], False))) as fetch:
            self.client.post("/api/voices", json={})
        self.assertEqual(fetch.call_args.args[0]["azure_speech_key"], "stored-secret")

    def test_role_settings_and_single_batch_snapshots_and_atomic_regeneration(self):
        filters = {"language": "zh", "locale": "zh-CN", "scenario": "narration", "personality": "warm"}
        saved = self.client.put("/api/settings", json={"speech_role": "YoungAdultFemale", "speech_style": "calm", "voice_filters": filters})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["voice_filters"], filters)
        # Older settings clients must not erase newly introduced filters or roles.
        self.settings.update(speech_role="YoungAdultFemale", voice_filters=filters)
        legacy = self.client.put("/api/settings", json={"speech_style": "calm"}).json()
        self.assertEqual(legacy["speech_role"], "YoungAdultFemale")
        self.assertEqual(legacy["voice_filters"], filters)
        options = {"voice": self.voice, "speech_style": "calm", "speech_role": "YoungAdultFemale"}
        with patch.object(main, "process_workflow", AsyncMock()), patch.object(main, "process_workflows_parallel", AsyncMock()):
            single = self.client.post("/api/workflows", json={"book_title": "角色测试", **options}).json()
            batch = self.client.post("/api/workflows/batch", json={"books": [{"book_title": "甲"}, {"book_title": "乙"}], **options}).json()
        for item in [single, *batch["workflows"]]:
            task = self.client.get(f"/api/workflows/{item['id']}").json()
            self.assertEqual(task["speech_role"], "YoungAdultFemale")
            self.assertEqual(task["creation_params"]["speech_role"], "YoungAdultFemale")
            self.assertNotIn("voice_filters", task["creation_params"])
        endpoint = f"/api/workflows/{single['id']}"
        main.save_workflow(single["id"], status="completed", payload_update={"polished_drafts": [{"id": "draft", "text": "角色测试"}]})
        before = self.client.get(endpoint).json()
        with patch.object(main, "speech", AsyncMock(side_effect=ValueError("不支持角色"))):
            self.client.post(endpoint + "/regenerate-audio", json={"voice": self.voice, "speech_role": "OlderAdultFemale"})
        failed = self.client.get(endpoint).json()
        self.assertIn("不支持角色", failed["audio_error"])
        self.assertEqual(failed["speech_role"], before["speech_role"])
        self.assertEqual(failed["creation_params"], before["creation_params"])

        async def speech(_text, _voice, _rate, settings, output):
            self.assertEqual(settings["speech_role"], "OlderAdultFemale")
            output.write_bytes(pcm(1))
            return output

        def subtitles(path, text, _locale):
            return write_subtitle_files(path, [{"start": 0, "end": 1, "text": text}])

        self.settings["voice_format"] = "riff-24khz-16bit-mono-pcm"
        with patch.object(main, "speech", side_effect=speech), patch.object(main, "generate_subtitles", side_effect=subtitles):
            response = self.client.post(endpoint + "/regenerate-audio", json={"voice": self.voice, "speech_role": "OlderAdultFemale"})
        self.assertEqual(response.status_code, 202)
        updated = self.client.get(endpoint).json()
        self.assertEqual(updated["audio_error"], "")
        self.assertEqual(updated["speech_role"], "OlderAdultFemale")
        self.assertEqual(updated["creation_params"]["speech_role"], "OlderAdultFemale")
        self.assertEqual(updated["audio"][0]["speech_role"], "OlderAdultFemale")


if __name__ == "__main__":
    unittest.main()
