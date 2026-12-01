"""Choose semantic chapters from final subtitles, retaining their real timestamps."""

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.integrations.subtitle_burn import parse_srt
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS


def chapters_for_duration(chapters: list[dict[str, Any]], duration: float) -> list[dict[str, Any]]:
    if not 1 <= len(chapters) <= 6 or chapters[0]['start'] != 0:
        raise ValueError('章节数量或起始时间无效')
    previous = -1.0
    for chapter in chapters:
        start = chapter['start']
        if not math.isfinite(duration) or not math.isfinite(start) or not previous < start <= duration:
            raise ValueError('章节时间必须递增且位于配音时长内')
        previous = start
    # An aligned subtitle at the exact audio endpoint cannot have a playable chapter.
    return [chapter for chapter in chapters if chapter['start'] < duration]


async def generate_chapters(subtitles: Path, settings: dict[str, Any], llm: Callable[..., Any], *, prompt: str | None = None) -> list[dict[str, Any]]:
    cues = [cue for cue in parse_srt(subtitles.read_text(encoding="utf-8-sig")) if cue['end'] > cue['start']]
    if not cues:
        raise ValueError("章节生成需要有效的字幕")
    response = await llm([
        {"role": "system", "content": prompt if prompt is not None else DEFAULT_SINGLETONS["chapter_generation"]},
        {"role": "user", "content": json.dumps([
            {"index": index, "text": cue["text"]} for index, cue in enumerate(cues)
        ], ensure_ascii=False)},
    ], settings, "章节生成")
    if not isinstance(response, str) or not response.strip():
        raise ValueError("章节生成未返回内容，请检查文本模型配置")
    response = response.strip()
    if response.startswith("```") and response.endswith("```"):
        response = response.partition("\n")[2][:-3].strip()
    try:
        entries = json.loads(response)["chapters"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError("章节生成未返回有效的章节 JSON") from exc
    if not isinstance(entries, list) or not 1 <= len(entries) <= 5:
        raise ValueError("章节数量应为 1～5 个")
    chapters, previous_index, previous_start = [], -1, -1.0
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("章节格式无效")
        title, index = entry.get("title"), entry.get("start_index")
        if (not isinstance(title, str) or not 2 <= len(title.strip()) <= 6
                or any(not char.isprintable() for char in title)
                or type(index) is not int or not previous_index < index < len(cues)
                or (not chapters and index != 0)):
            raise ValueError("章节标题或起始字幕编号无效")
        start = float(cues[index]["start"]) if chapters else 0.0
        if not math.isfinite(start) or start <= previous_start:
            raise ValueError("章节起始时间必须递增")
        chapters.append({"title": title.strip(), "start": start})
        previous_index, previous_start = index, start
    return chapters
