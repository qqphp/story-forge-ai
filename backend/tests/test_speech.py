import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock
import wave
import xml.etree.ElementTree as ET

import httpx

from backend.integrations.speech import build_ssml, mix_background_music, speech_api_url, split_narration, synthesize, narration_segments, narration_text
from backend.integrations.video import probe_audio_duration


SSML = "{http://www.w3.org/2001/10/synthesis}"


def chinese_ssml(text, voice, rate):
    return build_ssml(text, voice, rate, lambda _: "zh-CN")


def pcm(seconds, sample=0):
    data = io.BytesIO()
    with wave.open(data, "wb") as track:
        track.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        track.writeframes(sample.to_bytes(2, "little", signed=True) * round(seconds * 24000))
    return data.getvalue()


class SpeechApiAddressTests(unittest.TestCase):
    def test_inline_break_is_markup_while_other_text_stays_escaped(self):
        text = '甲 < 乙 & 丙。<break time="350ms"/>接着读。'
        root = ET.fromstring(chinese_ssml(text, "zh-CN-Xiaochen:DragonHDLatestNeural", 0))
        self.assertEqual(root.find(f".//{SSML}break").attrib, {"time": "350ms"})
        self.assertEqual("".join(root.itertext()), "甲 < 乙 & 丙。接着读。")
        self.assertIsNone(root.find(f".//{SSML}audio"))
        escaped = chinese_ssml('<audio src="https://example.com/a.wav"/>', "zh-CN-XiaoxiaoNeural", 0)
        self.assertIn("&lt;audio", escaped)
        self.assertEqual(narration_text(text), "甲 < 乙 & 丙。接着读。")
        self.assertEqual(narration_text("甲<break time='0.35s' />乙"), "甲乙")
        with self.assertRaisesRegex(ValueError, "Omni"):
            chinese_ssml(text, "zh-CN-Xiaochen:DragonHDOmniLatestNeural", 0)

    def test_invalid_breaks_are_rejected_instead_of_read_aloud(self):
        for marker in ('<break time="20001ms"/>', '<break time="-1s"/>',
                       '<break time="1s" extra="value"/>', '<break time="1s">', '<break'):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                chinese_ssml("之前" + marker + "之后", "zh-CN-XiaoxiaoNeural", 0)

    def test_segmentation_keeps_break_tags_whole_and_budgets_pause_duration(self):
        marker = '<break time="20s"/>'
        text = "之前" + marker + "之后。"
        for limit in range(3, len(marker) + 2):
            chunks = split_narration(text, limit)
            self.assertEqual("".join(chunks), text)
            self.assertEqual(sum(marker in chunk for chunk in chunks), 1)
        long = ("读" + marker) * 50
        self.assertGreater(len(narration_segments(long, "zh-CN-XiaoxiaoNeural", 0)), 2)

    def test_natural_default_and_hd_omit_prosody_and_keep_semantic_paragraphs(self):
        for voice, rate in (("zh-CN-XiaoxiaoNeural", 0), ("zh-CN-Xiaoxiao:DragonHDFlashLatestNeural", -20)):
            root = ET.fromstring(chinese_ssml("这是一句\n连续的话。\n\nHello\nworld & friends。", voice, rate))
            self.assertIsNone(root.find(f".//{SSML}prosody"))
            self.assertEqual([p.text for p in root.iter(f"{SSML}p")], ["这是一句连续的话。", "Hello world & friends。"])
        self.assertEqual(ET.fromstring(chinese_ssml("保留 原有空格。", "zh-CN-XiaoxiaoNeural", 0)).find(f".//{SSML}p").text, "保留 原有空格。")

    def test_duration_budget_keeps_medium_program_whole_and_splits_long_program(self):
        medium = "这一段是完整的阅读分享。\n\n" * 90
        hd = "zh-CN-Xiaoxiao:DragonHDFlashLatestNeural"
        self.assertEqual(narration_segments(medium, hd, -20), [medium])
        self.assertEqual(narration_segments(medium, hd, -20), narration_segments(medium, hd, 0))
        long = medium * 4
        segments = narration_segments(long, hd, 0)
        self.assertGreater(len(segments), 1)
        self.assertEqual("".join(segments), long)
        self.assertTrue(all(segment.endswith("\n\n") for segment in segments))
        self.assertGreater(len(narration_segments(medium, "zh-CN-XiaoxiaoNeural", -50)), 1)

    def test_synthesis_and_voice_list_append_paths_to_configured_base(self):
        base = "https://speech.example/custom/"
        self.assertEqual(speech_api_url(base, "/cognitiveservices/v1"), "https://speech.example/custom/cognitiveservices/v1")
        self.assertEqual(speech_api_url(base, "/cognitiveservices/voices/list"), "https://speech.example/custom/cognitiveservices/voices/list")

    def test_preserves_paragraphs_and_punctuation_in_ssml(self):
        root = ET.fromstring(chinese_ssml("慢一点，好吗？\n\n甲 < 乙 & 丙。", "zh-CN-XiaoxiaoNeural", -5))
        prosody = root.find(f".//{SSML}prosody")
        self.assertEqual(prosody.attrib["rate"], "-5%")
        self.assertEqual([p.text for p in prosody], ["慢一点，好吗？", "甲 < 乙 & 丙。"])

    def test_splits_at_paragraph_and_sentence_boundaries_without_losing_text(self):
        text = "读" * 899 + "。\r\n\r\n" + "想" * 799 + "？”再想一想。" + "看" * 500
        chunks = split_narration(text, 1200)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(chunks[0].endswith("\r\n\r\n"))
        self.assertTrue(chunks[1].endswith("。"))
        self.assertTrue(all(len(chunk) <= 1200 for chunk in chunks))


class LongNarrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_pause_marker_reaches_provider_without_being_spoken(self):
        def respond(request):
            root = ET.fromstring(request.content)
            self.assertEqual(root.find(f".//{SSML}break").attrib, {"time": "350ms"})
            self.assertEqual("".join(root.itertext()), "之前。之后。")
            return httpx.Response(200, content=pcm(1))

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "pause.wav"
            await self.run_speech('之前。<break time="350ms"/>之后。', output, respond, "riff-24khz-16bit-mono-pcm")

    async def test_role_is_applied_to_every_duration_segment(self):
        calls = []
        voice = "zh-CN-XiaomoNeural"

        def respond(request):
            if request.method == "GET":
                return httpx.Response(200, json=[{"ShortName": voice, "StyleList": ["calm"], "RolePlayList": ["YoungAdultFemale"]}])
            root = ET.fromstring(request.content)
            expressions = root.findall(".//{https://www.w3.org/2001/mstts}express-as")
            self.assertTrue(expressions)
            self.assertTrue(all(node.attrib == {"style": "calm", "role": "YoungAdultFemale"} for node in expressions))
            calls.append("".join(node.text for node in expressions))
            return httpx.Response(200, content=pcm(1))

        def builder(text, voice, rate, **options):
            return build_ssml(text, voice, rate, lambda _: "zh-CN", **options)

        text = "阅读的意义，在于理解生活。\n\n" * 220
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "roles.wav"
            await synthesize(text, voice, 0, {"azure_speech_key": "test", "voice_format": "riff-24khz-16bit-mono-pcm", "speech_style": "calm", "speech_role": "YoungAdultFemale"},
                             output, builder, Mock(), Mock(), lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs))
            self.assertGreater(len(calls), 1)
            self.assertEqual("".join(calls), text.replace("\n", ""))

    async def test_style_is_validated_and_written_into_each_paragraph(self):
        calls, logs = [], []
        voice = "zh-CN-Xiaoxiao:DragonHDFlashLatestNeural"

        def respond(request):
            calls.append(request)
            if request.method == "GET":
                return httpx.Response(200, json=[{"ShortName": voice, "StyleList": ["chat"]}])
            root = ET.fromstring(request.content)
            self.assertIsNone(root.find(f".//{SSML}prosody"))
            styles = root.findall(".//{https://www.w3.org/2001/mstts}express-as")
            self.assertEqual([item.attrib["style"] for item in styles], ["chat", "chat"])
            return httpx.Response(200, content=pcm(1))

        def builder(text, voice, rate, *, style=""):
            return build_ssml(text, voice, rate, lambda _: "zh-CN", style=style)

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "styled.wav"
            settings = {"azure_speech_key": "test", "voice_format": "riff-24khz-16bit-mono-pcm", "speech_style": "chat"}
            factory = lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs)
            await synthesize("第一段。\n\n第二段。", voice, -20, settings, output, builder, Mock(), lambda *args: logs.append(args), factory)
            self.assertEqual([request.method for request in calls], ["GET", "POST"])
            self.assertEqual((logs[0][2]["rate"], logs[0][2]["requested_rate"], logs[0][2]["style"]), (0, -20, "chat"))
            original = output.read_bytes()
            calls.clear()
            settings["speech_style"] = "unsupported"
            with self.assertRaisesRegex(ValueError, "不支持风格"):
                await synthesize("第一段。", voice, 0, settings, output, builder, Mock(), Mock(), factory)
            self.assertEqual([request.method for request in calls], ["GET"])
            self.assertEqual(output.read_bytes(), original)

    async def run_speech(self, text, output, on_request, fmt, rate=-5):
        return await synthesize(text, "zh-CN-XiaoxiaoNeural", rate, {"azure_speech_key": "test", "voice_format": fmt},
                                output, chinese_ssml, Mock(), Mock(),
                                lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(on_request), **kwargs))

    async def test_near_limit_segment_is_split_and_full_twelve_minutes_are_delivered(self):
        paragraph = "读" * 900 + "。"
        text = paragraph + "\n\n" + paragraph.replace("读", "想")
        truncated, usable = pcm(600), pcm(240)
        calls = []

        def respond(request):
            self.assertEqual(request.headers["X-Microsoft-OutputFormat"], "riff-24khz-16bit-mono-pcm")
            paragraphs = ET.fromstring(request.content).iter(f"{SSML}p")
            calls.append("".join(p.text for p in paragraphs))
            return httpx.Response(200, content=truncated if len(calls) == 1 else usable)

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "episode.wav"
            self.assertEqual(await self.run_speech(text, output, respond, "riff-24khz-16bit-mono-pcm"), output)
            self.assertEqual(calls[0], paragraph)
            self.assertEqual("".join(calls[1:]), text.replace("\n", ""))
            with wave.open(str(output), "rb") as track:
                self.assertEqual(track.getnframes() / track.getframerate(), 720)
            self.assertEqual(list(output.parent.iterdir()), [output])

    async def test_failed_segment_keeps_previous_audio_and_removes_staging_files(self):
        calls = []

        def respond(request):
            calls.append(request)
            return httpx.Response(200, content=pcm(1)) if len(calls) == 1 else httpx.Response(503)

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "episode.wav"
            output.write_bytes(b"previous")
            with self.assertRaises(httpx.HTTPStatusError):
                await self.run_speech("读" * 3000, output, respond, "riff-24khz-16bit-mono-pcm")
            self.assertEqual(output.read_bytes(), b"previous")
            self.assertEqual(list(output.parent.iterdir()), [output])

    @unittest.skipUnless(shutil.which(os.getenv("FFMPEG_PATH", "ffmpeg")) and shutil.which(os.getenv("FFPROBE_PATH", "ffprobe")), "FFmpeg and ffprobe are required")
    async def test_short_and_segmented_audio_keep_original_and_mix_at_full_length(self):
        calls = []

        def respond(request):
            self.assertEqual(request.method, "POST")
            self.assertNotIn(b"background", request.content)
            calls.append(request)
            return httpx.Response(200, content=pcm(2))

        for text, segments in (("短稿", 1), ("读" * 1200, 1), ("读" * 3000, 2)):
            with self.subTest(segments=segments), tempfile.TemporaryDirectory() as temporary:
                calls.clear()
                root = Path(temporary)
                output, music = root / "original.wav", root / "background-music.wav"
                fmt = "riff-24khz-16bit-mono-pcm"
                result = await self.run_speech(text, output, respond, fmt)
                original = output.read_bytes()
                self.assertEqual(result, output)
                self.assertEqual(len(calls), segments)
                music.write_bytes(pcm(.4, 4000))
                mixed = mix_background_music(output, root / "mixed.wav", fmt, music, .25, .5, .5)
                self.assertEqual(output.read_bytes(), original)
                self.assertAlmostEqual(probe_audio_duration(mixed), 2 * segments, delta=.05)
                with wave.open(str(mixed), "rb") as track:
                    samples = memoryview(track.readframes(track.getnframes())).cast("h")
                self.assertLess(abs(samples[100]), 100)
                self.assertAlmostEqual(samples[24000], 1000, delta=50)
                self.assertLess(abs(samples[-100]), 100)
