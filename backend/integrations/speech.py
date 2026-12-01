"""Azure Speech synthesis and its local/offline fallbacks."""

import asyncio
import html
import io
import json
import math
import mimetypes
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import wave

import httpx

from backend.integrations.video import probe_audio_duration


MAX_SEGMENT_CHARS = 6000
TARGET_SEGMENT_SECONDS = 420
VERIFY_DURATION_AFTER_CHARS = 350
NEAR_AZURE_LIMIT_SECONDS = 570
PARAGRAPH_END = re.compile(r"\r?\n(?:[ \t]*\r?\n)+")
SENTENCE_END = re.compile(r"[。！？!?…]+[”’」』）)]*|\.(?=\s|$)|\n")
CLAUSE_END = re.compile(r"[，、；：,;:]|\s+")
INLINE_BREAK = re.compile(r'''<break[ \t]+time[ \t]*=[ \t]*(["'])([0-9]+(?:\.[0-9]+)?)(ms|s)\1[ \t]*/>''')


def narration_breaks(text: str) -> list[re.Match[str]]:
    breaks = list(INLINE_BREAK.finditer(text))
    if re.search(r"</?break\b", INLINE_BREAK.sub("", text), re.IGNORECASE | re.ASCII):
        raise ValueError('停顿标记须为单行 <break time="350ms"/>，仅支持 time 属性')
    if any(break_seconds(marker) > 20 for marker in breaks):
        raise ValueError("单次停顿必须在 0～20000 毫秒之间")
    return breaks


def break_seconds(marker: re.Match[str]) -> float:
    return float(marker[2]) / (1000 if marker[3] == "ms" else 1)


def narration_text(text: str) -> str:
    """Strip only validated pause markers from the alignment transcript."""
    narration_breaks(text)
    return INLINE_BREAK.sub("", text)


def _safe_rate(rate: int) -> int:
    return max(-50, min(100, int(rate)))


def supports_ssml_rate(voice: str) -> bool:
    # Dragon HD/Omni do not support prosody; Flash uses the same conservative policy.
    return ":dragon" not in voice.lower()


def effective_speech_rate(voice: str, rate: int) -> int:
    return _safe_rate(rate) if supports_ssml_rate(voice) else 0


def narration_segments(text: str, voice: str, rate: int) -> list[str]:
    """Budget seven minutes conservatively; retain the ten-minute truncation guard."""
    breaks = narration_breaks(text)
    spoken = INLINE_BREAK.sub("", text)
    cjk = len(re.findall(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", spoken))
    remaining = re.sub(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", " ", spoken)
    words = len(re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", remaining))
    punctuation = len(re.findall(r"[。！？!?，,；;：:]", spoken))
    seconds = (cjk * .25 + words * .5 + punctuation * .15) / (1 + effective_speech_rate(voice, rate) / 100)
    seconds += sum(break_seconds(marker) for marker in breaks)
    limit = min(MAX_SEGMENT_CHARS, max(1, int(len(text) * TARGET_SEGMENT_SECONDS / max(1, seconds))))
    return [part for part in split_narration(text, limit) if part.strip()]


def split_narration(text: str, limit: int) -> list[str]:
    """Choose a paragraph or sentence boundary near each limit, preserving the full script."""
    narration_breaks(text)
    parts = []
    while len(text) > limit:
        window = text[:limit]
        cut = limit
        for boundary in (PARAGRAPH_END, SENTENCE_END, CLAUSE_END):
            end = max((match.end() for match in boundary.finditer(window)), default=0)
            if end >= limit * .35:
                cut = end
                break
        for marker in INLINE_BREAK.finditer(text):
            if marker.start() < cut < marker.end():
                cut = marker.start() or marker.end()
                break
        parts.append(text[:cut])
        text = text[cut:]
    if text:
        parts.append(text)
    return parts


def speech_api_url(base: str, endpoint: str) -> str:
    return f"{base.rstrip('/')}/{endpoint.lstrip('/')}"


def make_demo_wav(path: Path, seconds: float = 3.0) -> None:
    rate = 24000
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * seconds)):
            envelope = min(1, i / 1000, (rate * seconds - i) / 1000)
            sample = int(2600 * envelope * math.sin(2 * math.pi * (190 + 40 * math.sin(i / rate)) * i / rate))
            frames += sample.to_bytes(2, "little", signed=True)
        out.writeframes(frames)


def build_ssml(
    text: str,
    voice: str,
    rate: int,
    voice_locale: Callable[[str], str],
    *, style: str = "", role: str = "",
) -> str:
    if role and not style:
        raise ValueError("选择角色时请同时选择说话风格")
    breaks = narration_breaks(text)
    if breaks and ":dragonhdomni" in voice.lower():
        raise ValueError("当前 Omni 音色不支持 break 停顿标记，请使用标点分段或更换音色")
    safe_rate = effective_speech_rate(voice, rate)
    blocks = PARAGRAPH_END.split(text.strip())
    paragraphs = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        # Remove layout line breaks without joining adjacent English words.
        joined = ""
        for line in lines:
            separator = "" if not joined or re.fullmatch(r"[\u3400-\u9fff]{2}", joined[-1:] + line[:1]) else " "
            joined += separator + line
        if joined:
            pieces, cursor = [], 0
            for marker in INLINE_BREAK.finditer(joined):
                pieces.extend((html.escape(joined[cursor:marker.start()]), marker[0]))
                cursor = marker.end()
            pieces.append(html.escape(joined[cursor:]))
            content = "".join(pieces)
            if style:
                role_attribute = f' role="{html.escape(role, quote=True)}"' if role else ""
                content = f'<mstts:express-as style="{html.escape(style, quote=True)}"{role_attribute}>{content}</mstts:express-as>'
            paragraphs.append(f"<p>{content}</p>")
    content = "".join(paragraphs)
    if safe_rate:
        content = f'<prosody rate="{safe_rate:+d}%">{content}</prosody>'
    return (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="{html.escape(voice_locale(voice), quote=True)}">'
            f'<voice name="{html.escape(voice, quote=True)}">'
            f'{content}</voice></speak>')


def audio_extension(output_format: str) -> str:
    if output_format.startswith("riff-"):
        return ".wav"
    if output_format.startswith("amr-"):
        return ".amr"
    if output_format.startswith("ogg-"):
        return ".ogg"
    if output_format.startswith("webm-"):
        return ".webm"
    if "mp3" in output_format:
        return ".mp3"
    if "opus" in output_format:
        return ".opus"
    if output_format.startswith("raw-"):
        return ".pcm"
    if output_format.startswith("g722-"):
        return ".g722"
    return ".audio"


def mixable_voice_format(fmt: str) -> str:
    if audio_extension(fmt) in (".mp3", ".ogg", ".opus", ".webm", ".wav"):
        return fmt
    return "riff-48khz-16bit-mono-pcm" if "-48khz-" in fmt else "riff-24khz-16bit-mono-pcm"


def _finish_narration(voice_file: Path, output: Path, staging_dir: Path, fmt: str, *,
                      music: Path | None = None, duration: float = 0,
                      volume: float = .2, fade_in: float = 2, fade_out: float = 2) -> Path:
    extension = audio_extension(fmt)
    sample_rate = re.search(r"-(\d+)khz-", fmt)
    bitrate = re.search(r"-(\d+)(?:kbitrate|kbps)-", fmt)
    if extension == ".mp3":
        encoding = ["-c:a", "libmp3lame", "-f", "mp3"]
    elif extension in (".ogg", ".opus", ".webm"):
        encoding = ["-c:a", "libopus", "-f", "webm" if extension == ".webm" else "ogg"]
    else:
        extension = ".wav"
        encoding = ["-c:a", "pcm_s16le", "-f", "wav"]
    if bitrate and extension != ".wav":
        encoding += ["-b:a", f"{bitrate[1]}k"]
    if sample_rate and extension != ".wav":
        encoding += ["-ar", f"{sample_rate[1]}000"]
    target = output.with_suffix(extension)
    staged = staging_dir / f"finished{extension}"
    if music is None and extension == ".wav":
        voice_file.replace(target)
        return target
    command = [os.getenv("FFMPEG_PATH", "ffmpeg"), "-v", "error", "-y", "-i", str(voice_file)]
    if music is not None:
        fade_in = min(fade_in, duration)
        fade_out = min(fade_out, duration)
        filters = f"volume={volume},atrim=duration={duration:.6f}"
        if fade_in:
            filters += f",afade=t=in:d={fade_in}"
        if fade_out:
            filters += f",afade=t=out:st={duration - fade_out:.6f}:d={fade_out}"
        command += ["-stream_loop", "-1", "-protocol_whitelist", "file", "-i", str(music), "-filter_complex",
                    f"[1:a]aformat=channel_layouts=mono,{filters}[bed];[0:a][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.98:latency=1[mix]",
                    "-map", "[mix]"]
    result = subprocess.run([*command, "-ac", "1", *encoding, str(staged)], capture_output=True, timeout=300)
    if result.returncode or not staged.is_file() or not staged.stat().st_size:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"配音合并失败。{detail}")
    staged.replace(target)
    return target


def mix_background_music(narration: Path, output: Path, fmt: str, music: Path,
                         volume: float, fade_in: float, fade_out: float) -> Path:
    duration = probe_audio_duration(narration)
    if duration is None or not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("无法读取原始配音时长")
    with tempfile.TemporaryDirectory(prefix="mix-", dir=output.parent) as directory:
        return _finish_narration(narration, output, Path(directory), fmt, music=music, duration=duration,
                                 volume=volume, fade_in=fade_in, fade_out=fade_out)


async def synthesize(
    text: str,
    voice: str,
    rate: int,
    settings: dict[str, Any],
    output: Path,
    build_ssml: Callable[..., str],
    make_fallback: Callable[[Path], None],
    log_request: Callable[[str, str, dict[str, Any]], None],
    client_factory: Callable[..., Any],
) -> Path | None:
    key = settings.get("azure_speech_key")
    if not key:
        make_fallback(output.with_suffix(".wav"))
        return None
    base = settings.get("azure_speech_base", "https://eastus.tts.speech.microsoft.com")
    fmt = settings.get("voice_format", "audio-24khz-48kbitrate-mono-mp3")
    url = speech_api_url(base, "/cognitiveservices/v1")
    if not narration_text(text).strip():
        raise ValueError("配音文稿为空")
    requested_rate = rate
    rate = effective_speech_rate(voice, rate)
    rate_factor = 1 + rate / 100
    parts = narration_segments(text, voice, rate)
    direct = len(text) <= VERIFY_DURATION_AFTER_CHARS * min(1, rate_factor)
    pcm_rate = 48000 if "-48khz-" in fmt else 24000
    pcm_format = f"riff-{pcm_rate // 1000}khz-16bit-mono-pcm"

    with tempfile.TemporaryDirectory(prefix="speech-", dir=output.parent) as directory:
        root = Path(directory)
        async with client_factory(timeout=120) as client:
            style = settings.get("speech_style", "")
            role = settings.get("speech_role", "")
            if role and not style:
                raise ValueError("选择角色时请同时选择说话风格")
            if style or role:
                response = await client.get(speech_api_url(base, "/cognitiveservices/voices/list"), headers={"Ocp-Apim-Subscription-Key": key})
                response.raise_for_status()
                capability = next((item for item in response.json() if item.get("ShortName") == voice), {})
                if style not in (capability.get("StyleList") or []):
                    raise ValueError(f"音色 {voice} 不支持风格 {style}，请选择自动风格或其他音色")
                if role and role not in (capability.get("RolePlayList") or []):
                    raise ValueError(f"音色 {voice} 不支持角色 {role}，请选择不指定角色或其他音色")
            async def request(part: str, index: str) -> bytes:
                request_format = fmt if direct else pcm_format
                if role:
                    ssml = build_ssml(part, voice, rate, style=style, role=role)
                else:
                    ssml = build_ssml(part, voice, rate, style=style) if style else build_ssml(part, voice, rate)
                log_request("配音生成", url, {"voice": voice, "rate": rate, "format": request_format,
                                              "requested_rate": requested_rate, "style": style, "role": role,
                                              "part": index, "parts": len(parts), "text": part, "ssml": ssml})
                response = await client.post(
                    url,
                    headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
                             "X-Microsoft-OutputFormat": request_format, "User-Agent": "StoryForge"},
                    content=ssml.encode("utf-8"),
                )
                response.raise_for_status()
                if not response.content:
                    raise RuntimeError(f"微软语音服务未返回第 {index} 段的音频")
                return response.content

            if direct:
                staged = root / output.name
                staged.write_bytes(await request(text, "1"))
                staged.replace(output)
                return output

            voice_file = root / "narration.wav"
            with wave.open(str(voice_file), "wb") as joined:
                joined.setparams((1, 2, pcm_rate, 0, "NONE", "not compressed"))
                async def append(part: str, index: str) -> None:
                    data = await request(part, index)
                    with wave.open(io.BytesIO(data), "rb") as segment:
                        frames = segment.getnframes()
                        if (segment.getnchannels(), segment.getsampwidth(), segment.getframerate()) != (1, 2, pcm_rate) or not frames:
                            raise ValueError(f"第 {index} 段音频格式有误")
                        if frames < NEAR_AZURE_LIMIT_SECONDS * pcm_rate:
                            samples = segment.readframes(frames)
                            if len(samples) != frames * 2:
                                raise ValueError(f"第 {index} 段音频不完整")
                            joined.writeframesraw(samples)
                            return
                    part = part.strip()
                    subparts = [piece for piece in split_narration(part, max(1, (len(part) + 1) // 2)) if piece.strip()]
                    if len(subparts) < 2:
                        raise ValueError(f"第 {index} 段可能被微软截断，无法继续细分")
                    for i, piece in enumerate(subparts, 1):
                        await append(piece, f"{index}.{i}")

                for i, part in enumerate(parts, 1):
                    await append(part, str(i))
        return await asyncio.to_thread(_finish_narration, voice_file, output, root, fmt)


def _validate_music(path: Path) -> None:
    result = subprocess.run(
        [os.getenv("FFPROBE_PATH", "ffprobe"), "-v", "error", "-protocol_whitelist", "file",
         "-select_streams", "a:0", "-show_entries", "stream=codec_name:format=duration", "-of", "json", str(path)],
        capture_output=True, timeout=30,
    )
    if result.returncode == 0:
        try:
            metadata = json.loads(result.stdout)
            duration = float(metadata["format"]["duration"])
            if metadata["streams"] and metadata["streams"][0].get("codec_name", "unknown") != "unknown" and math.isfinite(duration) and duration > 0:
                return
        except (KeyError, ValueError, TypeError):
            pass
    raise RuntimeError("背景音乐链接未返回有效音频")


async def download_background_music(
    url: str, output_dir: Path, workflow_id: str, log_request: Callable[..., None],
    client_factory: Callable[..., Any], *, filename_stem: str = "background-music",
) -> Path:
    source = urlsplit(url)
    log_url = source._replace(netloc=source.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()
    extensions = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".webm"}
    status = {"workflow_id": workflow_id, "http_status": None, "status": "failed"}
    try:
        with tempfile.TemporaryDirectory(prefix="music-", dir=output_dir) as directory:
            staged = Path(directory) / "download"
            async with client_factory(timeout=120, follow_redirects=True) as client:
                async with client.stream("GET", url) as response:
                    status["http_status"] = response.status_code
                    response.raise_for_status()
                    suffix = Path(response.url.path).suffix.lower()
                    if suffix not in extensions:
                        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
                        suffix = mimetypes.guess_extension(content_type)
                    target = output_dir / f"{filename_stem}{suffix if suffix in extensions else '.audio'}"
                    with staged.open("wb") as output:
                        async for chunk in response.aiter_bytes():
                            output.write(chunk)
            await asyncio.to_thread(_validate_music, staged)
            staged.replace(target)
        status.update(status="ok", filename=target.name)
        return target
    except httpx.TimeoutException:
        status["status"] = "timeout"
        raise RuntimeError("背景音乐下载超时，请检查链接或网络后重试") from None
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"背景音乐下载失败，服务返回 HTTP {exc.response.status_code}") from None
    except httpx.RequestError:
        raise RuntimeError("背景音乐下载失败，请检查链接或网络后重试") from None
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("背景音乐保存或音频检测失败，请检查本地文件与 FFprobe 后重试") from None
    finally:
        log_request("背景音乐下载", log_url, status)
