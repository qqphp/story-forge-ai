"""FFmpeg command construction and media probing."""

import os
import json
from pathlib import Path
import subprocess

from backend.integrations.subtitle_burn import burn_subtitle_filter

VIDEO_DIMENSIONS = {"landscape": (1920, 1080), "portrait": (1080, 1920), "3:4": (1080, 1440), "4:3": (1440, 1080)}


def probe_audio_duration(path: Path) -> float | None:
    ffprobe = os.getenv("FFPROBE_PATH", "ffprobe")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return float(result.stdout.strip()) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def probe_video_metadata(path: Path) -> tuple[str | None, float | None]:
    """Read the encoded video resolution and duration with ffprobe."""
    ffprobe = os.getenv("FFPROBE_PATH", "ffprobe")
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            return None, None
        payload = json.loads(result.stdout)
        stream = (payload.get("streams") or [{}])[0]
        width, height = stream.get("width"), stream.get("height")
        resolution = f"{width} × {height}" if width and height else None
        raw_duration = (payload.get("format") or {}).get("duration")
        duration = round(float(raw_duration), 3) if raw_duration is not None else None
        return resolution, duration
    except (OSError, ValueError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired):
        return None, None


def video_encode_timeout(duration: float | None) -> int:
    """Give a narration enough time to encode, including subtitle burn on a busy machine."""
    if duration is None or duration <= 0:
        return 600
    return min(3600, max(180, int(duration * 6 + 180)))


def video_command(
    ffmpeg: str,
    cover: Path,
    narration: Path,
    output: Path,
    music: Path | None = None,
    volume: float = .2,
    fade_in: float = 2,
    fade_out: float = 2,
    duration: float | None = None,
    orientation: str = "portrait",
    stock_manifest: Path | None = None,
    subtitles: Path | None = None,
    fonts_dir: Path | None = None,
    subtitle_font: str | None = None,
    subtitle_style: dict | None = None,
) -> list[str]:
    width, height = VIDEO_DIMENSIONS[orientation]
    if stock_manifest:
        command = [ffmpeg, "-y", "-stream_loop", "-1", "-f", "concat", "-safe", "0", "-i", str(stock_manifest), "-i", str(narration)]
    else:
        command = [ffmpeg, "-y", "-loop", "1", "-i", str(cover), "-i", str(narration)]
    if music:
        command += ["-stream_loop", "-1", "-i", str(music)]
        music_filters = [f"volume={max(0, min(1, volume)):.2f}"]
        if fade_in > 0:
            music_filters.append(f"afade=t=in:st=0:d={fade_in:g}")
        if fade_out > 0 and duration:
            music_filters.append(f"afade=t=out:st={max(0, duration - fade_out):g}:d={min(fade_out, duration):g}")
        command += ["-filter_complex", f"[2:a]{','.join(music_filters)}[music];[1:a][music]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                    "-map", "0:v", "-map", "[aout]"]
    elif stock_manifest:
        command += ["-map", "0:v", "-map", "1:a"]
    command += ["-c:v", "libx264"]
    if not stock_manifest:
        command += ["-preset", "ultrafast", "-tune", "stillimage"]
    filters = [f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"]
    if subtitles is not None:
        filters.append(burn_subtitle_filter(subtitles, output, width, height, fonts_dir, subtitle_font, subtitle_style))
    filters.append("format=yuv420p")
    command += ["-c:a", "aac", "-b:a", "128k", "-pix_fmt", "yuv420p", "-shortest", "-vf", ",".join(filters), str(output)]
    return command


def write_concat_manifest(path: Path, videos: list[Path]) -> Path:
    """Create an FFmpeg concat playlist; ``-stream_loop -1`` repeats it to narration length."""
    def quote(value: Path) -> str:
        return value.resolve().as_posix().replace("'", "'\\''")
    path.write_text("".join(f"file '{quote(video)}'\n" for video in videos), encoding="utf-8")
    return path


def normalize_stock_videos(ffmpeg: str, videos: list[Path], output_dir: Path, orientation: str, duration_limit: float | None = None) -> list[Path]:
    """Normalize varying provider clips so FFmpeg's concat demuxer can loop them safely."""
    width, height = VIDEO_DIMENSIONS[orientation]
    normalized: list[Path] = []
    for index, source in enumerate(videos, 1):
        target = output_dir / f"{source.stem}-normalized.mp4"
        result = subprocess.run([
            ffmpeg, "-y", "-xerror", "-i", str(source), "-map", "0:v:0", "-an",
            *(["-t", str(duration_limit)] if duration_limit is not None else []), "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps=30",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(target),
        ], capture_output=True, timeout=180)
        if result.returncode != 0:
            raise RuntimeError(f"第 {index} 段无版权视频标准化失败")
        normalized.append(target)
    return normalized
