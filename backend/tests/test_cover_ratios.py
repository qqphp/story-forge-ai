import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from backend.integrations.cover import cover_dimensions, generate_cover
from backend.modules.contracts import IMAGE_SIZES


def image_bytes(width, height):
    output = io.BytesIO()
    Image.new("RGB", (width, height), "navy").save(output, "PNG")
    return output.getvalue()


class CoverRatioTests(unittest.IsolatedAsyncioTestCase):
    async def test_other_supported_ratios_use_aligned_prompt_dimensions(self):
        for ratio in sorted(IMAGE_SIZES - {"1:1", "16:9", "9:16"}):
            with self.subTest(ratio=ratio), tempfile.TemporaryDirectory() as directory:
                width, height = cover_dimensions(ratio)
                self.assertEqual(width % 16, 0)
                self.assertEqual(height % 16, 0)
                target = Path(directory) / "cover.png"
                self.assertTrue((await self.generate(target, ratio, image_bytes(width, height)))[0])
                prompt = json.loads(self.requests[0].content)["prompt"]
                self.assertIn(f"文件宽 {width} 像素、高 {height} 像素，图片比例：{ratio}", prompt)
                self.assertIn("横版" if width > height else "竖版", prompt)

    async def generate(self, target, ratio, raw, *, allow_fallback=True, use_url=False):
        self.requests, self.logs = [], []

        def respond(request):
            self.requests.append(request)
            if request.method == "GET":
                return httpx.Response(200, content=raw)
            item = {"url": "https://image.example/output.png"} if use_url else {"b64_json": base64.b64encode(raw).decode()}
            return httpx.Response(200, json={"data": [item]})

        settings = {"image_api_base": "https://image.example/v1/images/generations", "image_api_key": "secret", "image_model": "gpt-image-2.6-flare"}
        return await generate_cover(target, "测试书", "作者", "视觉参考简介", "按本次要求设计文学感画面", 0, ratio, settings,
                                    lambda kind, url, payload: self.logs.append((kind, url, payload)),
                                    lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs), allow_fallback=allow_fallback)

    async def test_prompt_only_dimensions_for_three_ratios_and_original_bytes_preserved(self):
        for ratio, size, shape in (("1:1", (1024, 1024), "正方形"), ("16:9", (1536, 864), "横版"), ("9:16", (864, 1536), "竖版")):
            with self.subTest(ratio=ratio), tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "cover.png"
                raw = image_bytes(*size)
                generated, resolution = await self.generate(target, ratio, raw)
                self.assertTrue(generated)
                self.assertEqual(resolution, f"{size[0]}×{size[1]}")
                self.assertEqual(target.read_bytes(), raw)
                payload = json.loads(self.requests[0].content)
                self.assertEqual(set(payload), {"model", "n", "prompt"})
                self.assertTrue(payload["prompt"].startswith("【封面提示词模板】\n按本次要求设计文学感画面"))
                self.assertLess(payload["prompt"].index("【封面提示词模板】"), payload["prompt"].index("【书籍信息】"))
                self.assertLess(payload["prompt"].index("【书籍信息】"), payload["prompt"].index("【本张图片的最终要求"))
                self.assertEqual(payload["prompt"].count(f"文件宽 {size[0]} 像素"), 1)
                self.assertEqual(payload["prompt"].count(f"图片比例：{ratio}"), 1)
                self.assertIn(f"宽 {size[0]} 像素", payload["prompt"])
                self.assertIn(f"高 {size[1]} 像素", payload["prompt"])
                self.assertIn(shape, payload["prompt"])
                self.assertIn(f"图片比例：{ratio}", payload["prompt"])
                self.assertIn("书名：测试书", payload["prompt"])
                self.assertIn("作者：作者", payload["prompt"])
                if ratio != "1:1":
                    self.assertIn("禁止出现任何文字", payload["prompt"])
                    self.assertNotIn("生成正方形书籍封面", payload["prompt"])
                else:
                    self.assertNotIn("横版", payload["prompt"])
                    self.assertNotIn("竖版", payload["prompt"])
                self.assertEqual(self.logs[-1][0], "封面生成结果")
                self.assertEqual(self.logs[-1][2]["status"], "ok")

    async def test_wrong_ratios_are_published_without_fallback_or_retry(self):
        for ratio, size in (("9:16", (1024, 1024)), ("9:16", (160, 90)), ("16:9", (90, 160)),
                            ("16:9", (1000, 600)), ("1:1", (90, 160))):
            raw = image_bytes(*size)
            for fallback in (True, False):
                with self.subTest(ratio=ratio, size=size, fallback=fallback), tempfile.TemporaryDirectory() as directory:
                    target = Path(directory) / "cover.png"
                    target.write_bytes(b"previous cover")
                    with patch("backend.integrations.local_covers.render_local_cover", Mock()) as local:
                        generated, resolution = await self.generate(target, ratio, raw, allow_fallback=fallback)
                    local.assert_not_called()
                    self.assertTrue(generated)
                    self.assertEqual(resolution, f"{size[0]}×{size[1]}")
                    self.assertEqual(target.read_bytes(), raw)
                    self.assertEqual(len(self.requests), 1)
                    self.assertEqual(self.logs[-1][2], {"requested_ratio": ratio,
                                     "target_size": "×".join(map(str, cover_dimensions(ratio))),
                                     "actual_resolution": resolution, "status": "ok"})
                    self.assertEqual(list(Path(directory).iterdir()), [target])

    async def test_invalid_image_preserves_old_file_without_fallback_or_retry(self):
        for use_url in (False, True):
            for fallback in (True, False):
                with self.subTest(use_url=use_url, fallback=fallback), tempfile.TemporaryDirectory() as directory:
                    target = Path(directory) / "cover.png"
                    target.write_bytes(b"previous cover")
                    with patch("backend.integrations.local_covers.render_local_cover", Mock()) as local:
                        with self.assertRaisesRegex(RuntimeError, "9:16.*864.*1536"):
                            await self.generate(target, "9:16", b"not an image", allow_fallback=fallback, use_url=use_url)
                    local.assert_not_called()
                    self.assertEqual(target.read_bytes(), b"previous cover")
                    self.assertEqual(len(self.requests), 2 if use_url else 1)
                    self.assertEqual(self.logs[-1][2]["status"], "invalid_image")
                    self.assertEqual(list(Path(directory).iterdir()), [target])

    async def test_wrong_ratio_url_download_preserves_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            raw = image_bytes(1000, 600)
            target = Path(directory) / "cover.png"
            generated, resolution = await self.generate(target, "16:9", raw, use_url=True)
            self.assertTrue(generated)
            self.assertEqual(resolution, "1000×600")
            self.assertEqual(target.read_bytes(), raw)
            self.assertEqual([request.method for request in self.requests], ["POST", "GET"])


if __name__ == "__main__":
    unittest.main()
