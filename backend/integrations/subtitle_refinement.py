"""Use the text model for phrase boundaries and retain aligned word timestamps."""

import json
import logging
import math
from pathlib import Path
from typing import Any
from collections.abc import Callable

from backend.integrations.subtitles import render_json, write_subtitle_files
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS

logger = logging.getLogger(__name__)


def regroup_cues(cues: list[dict[str, Any]], lines: list[str]) -> list[dict[str, Any]]:
    source = json.loads(render_json(cues))["text"]
    positions = [index for index, char in enumerate(source) if not char.isspace()]
    compact = "".join(source.split())
    words = [word for cue in cues for word in cue.get("words", [])]
    if not all(cue.get("words") for cue in cues) or "".join("".join(word["word"].split()) for word in words) != compact:
        raise ValueError("字幕缺少可用的字词时间戳")
    if not isinstance(lines, list) or not lines or any(not isinstance(line, str) or not line.strip() for line in lines):
        raise ValueError("断句结果必须是非空字幕列表")
    if "".join("".join(line.split()) for line in lines) != compact:
        raise ValueError("断句结果改动了原文")
    boundaries, offset = {}, 0
    for index, word in enumerate(words, 1):
        offset += len("".join(word["word"].split()))
        boundaries[offset] = index
    result = []
    offset = cursor = 0
    for line in lines:
        end = offset + len("".join(line.split()))
        stop = boundaries.get(end)
        if stop is None or stop <= cursor:
            raise ValueError("断句不能拆开已对齐的词语")
        group = words[cursor:stop]
        text = source[positions[offset]:positions[end - 1] + 1]
        start, finish = float(group[0]["start"]), float(group[-1]["end"])
        if (len(text) > 16 or not math.isfinite(start) or not math.isfinite(finish)
                or not 0 < finish - start <= 6
                or (result and start < result[-1]["end"])
                or any(float(right["start"]) - float(left["end"]) > 1 for left, right in zip(group, group[1:]))):
            raise ValueError("断句结果超出字幕字数、时长或停顿限制")
        result.append({"start": start, "end": finish, "text": text, "words": group})
        offset, cursor = end, stop
    return result


async def optimize_subtitles(audio_path: Path, script: str, settings: dict[str, Any], llm: Callable[..., Any],
                             *, prompt: str | None = None) -> bool:
    if not settings.get("text_api_key") or not settings.get("model"):
        return False
    try:
        cues = json.loads(audio_path.with_suffix(".json").read_text(encoding="utf-8"))["segments"]
        if not cues or not all(cue.get("words") for cue in cues):
            return False
        response = await llm([
            {"role": "system", "content": prompt if prompt is not None else DEFAULT_SINGLETONS["subtitle_refinement"]},
            {"role": "user", "content": json.dumps({"script": script, "subtitles": [
                {key: cue[key] for key in ("start", "end", "text")} for cue in cues]}, ensure_ascii=False)},
        ], settings, "字幕断句优化")
        if response is None:
            return False
        response = response.strip()
        if response.startswith("```") and response.endswith("```"):
            response = response.partition("\n")[2][:-3].strip()
        optimized = regroup_cues(cues, json.loads(response)["lines"])
    except Exception as exc:
        logger.warning("字幕断句优化未应用，保留原字幕：%s", type(exc).__name__)
        return False
    # Model/network failures fall back; disk failures must still fail the workflow.
    write_subtitle_files(audio_path, optimized, prepared=True)
    return True
