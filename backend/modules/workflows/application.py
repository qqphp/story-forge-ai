"""Workflow application services.

The API layer supplies infrastructure callbacks so this module owns workflow
state transitions without importing the FastAPI application or its globals.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
import json
import time
import uuid
from typing import Any

from fastapi import HTTPException

from backend.integrations.speech import effective_speech_rate
from backend.modules.contracts import AudioRegenerateRequest, BookCreate, WorkflowOptions
from backend.modules.workflows.broadcast import DEFAULT_WRITING_ID


BACKGROUND_MUSIC_STEP = 3
TAXONOMY_STEP = 6


def create_workflow(
    db: Callable[[], AbstractContextManager[Any]],
    create_media_dir: Callable[[], tuple[str, Any]],
    book: BookCreate,
    options: WorkflowOptions,
) -> str:
    """Persist an immutable workflow-input snapshot and reserve its media folder."""
    wid, now = uuid.uuid4().hex[:12], int(time.time())
    with db() as conn:
        singleton_prompts = {row["kind"]: row["text"] for row in conn.execute("SELECT kind,text FROM singleton_prompts")}
        writing_ids = options.writing_prompt_ids
        cover_ids = options.cover_prompt_ids
        writing_rows = conn.execute(
            f"SELECT id,name,text,duration_minutes,steps FROM prompt_templates WHERE kind='writing' AND id IN ({','.join('?' for _ in writing_ids)})" if writing_ids else
            "SELECT id,name,text,duration_minutes,steps FROM prompt_templates WHERE kind='writing' ORDER BY id<>?, created_at, name LIMIT 1",
            writing_ids or [DEFAULT_WRITING_ID],
        ).fetchall()
        if not writing_rows:
            raise HTTPException(422, "选择的文稿生成流程不存在，请先添加流程")
        cover_rows = conn.execute(
            f"SELECT id,name,text,image_sizes FROM prompt_templates WHERE kind='cover' AND id IN ({','.join('?' for _ in cover_ids)})" if cover_ids else
            "SELECT id,name,text,image_sizes FROM prompt_templates WHERE kind='cover' ORDER BY created_at LIMIT 1", cover_ids
        ).fetchall()
        if cover_ids and not options.local_cover and not cover_rows:
            raise HTTPException(422, "选择的封面提示词不存在，请先添加模板")
        if not options.local_cover and cover_rows:
            missing = [ratio for ratio in ["1:1", *options.video_ratios] if ratio not in json.loads(cover_rows[0]["image_sizes"])]
            if missing:
                raise HTTPException(422, f"所选封面提示词缺少比例：{'、'.join(missing)}，请补齐封面比例或启用本地生成封面")
        music_row = conn.execute("SELECT id,name,url,category,source_type,original_filename FROM background_music WHERE id=?", (options.background_music_id,)).fetchone() if options.background_music_id else None
        if "background_music_id" not in options.model_fields_set:
            music_row = conn.execute("SELECT id,name,url,category,source_type,original_filename FROM background_music WHERE is_default=1").fetchone()
        if options.background_music_id and not music_row:
            raise HTTPException(422, "选择的背景音乐不存在")
    output_dir, _ = create_media_dir()
    payload = {"output_dir": output_dir, "local_cover": options.local_cover, "video_ratios": options.video_ratios, "generate_chapters": options.generate_chapters,
               "writing_prompts": [{**dict(row), "steps": json.loads(row["steps"]), "enabled": True} for row in writing_rows],
               "cover_prompts": [{"id": r["id"], "name": r["name"], "text": r["text"], "image_sizes": json.loads(r["image_sizes"]), "enabled": True} for r in cover_rows],
               "voices": [options.voice], "speech_rate": effective_speech_rate(options.voice, options.speech_rate),
               "speech_style": options.speech_style, "speech_role": options.speech_role,
               "background_music": dict(music_row) if music_row else None,
               "background_music_volume": options.background_music_volume,
               "background_music_fade_in": options.background_music_fade_in,
               "background_music_fade_out": options.background_music_fade_out,
               "description": "", "tags": [], "topics": [], "original_drafts": [], "polished_drafts": [], "covers": [], "audio": [], "videos": []}
    payload["singleton_prompts"] = singleton_prompts
    payload["video_title"] = ""
    payload["creation_params"] = {**book.model_dump(), **{key: payload[key] for key in (
        "local_cover", "video_ratios", "generate_chapters", "writing_prompts", "cover_prompts", "voices", "speech_rate", "speech_style", "speech_role", "background_music",
        "background_music_volume", "background_music_fade_in", "background_music_fade_out")}}
    with db() as conn:
        conn.execute("INSERT INTO workflows VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (wid, book.book_title, book.author, book.edition, "queued", 0, 0, now, now, json.dumps(payload, ensure_ascii=False)))
    return wid


def delete_workflow(
    db: Callable[[], AbstractContextManager[Any]],
    cleanup_media: Callable[[str, str | None], int],
    deleting_workflows: set[str],
    deleting_workflow_dirs: dict[str, str],
    wid: str,
) -> dict[str, Any]:
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status,payload FROM workflows WHERE id=?", (wid,)).fetchone()
        if not row:
            raise HTTPException(404, "工作流不存在")
        output_dir = json.loads(row["payload"]).get("output_dir")
        if row["status"] in ("queued", "running"):
            deleting_workflows.add(wid)
            if output_dir:
                deleting_workflow_dirs[wid] = output_dir
        removed_files = cleanup_media(wid, output_dir)
        conn.execute("DELETE FROM workflows WHERE id=?", (wid,))
    return {"deleted": True, "removed_files": removed_files}


def queue_retry(
    db: Callable[[], AbstractContextManager[Any]],
    wid: str,
) -> None:
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status,step,progress,payload FROM workflows WHERE id=?", (wid,)).fetchone()
        if not row:
            raise HTTPException(404, "工作流不存在")
        payload = json.loads(row["payload"])
        _require_no_regeneration(payload)
        if row["status"] in ("queued", "running"):
            raise HTTPException(409, "作品正在制作，请等待当前任务完成")
        music = payload.get("background_music")
        if row["status"] == "failed" and row["step"] == BACKGROUND_MUSIC_STEP and music:
            current = conn.execute("SELECT url,source_type,original_filename FROM background_music WHERE id=?", (music.get("id"),)).fetchone()
            if current and current["url"] != music.get("url"):
                payload["background_music"] = {**music, **dict(current)}
                payload.pop("background_music_file", None)
        payload.update(error="", video_regenerating=False, video_error="", audio_regenerating=False, audio_error="",
                       cover_regenerating=None, cover_error=None)
        resume_taxonomy = row["status"] == "failed" and row["step"] == TAXONOMY_STEP
        step, progress = (row["step"], row["progress"]) if resume_taxonomy else (0, 0)
        conn.execute("UPDATE workflows SET status='queued',step=?,progress=?,updated_at=?,payload=? WHERE id=?",
                     (step, progress, int(time.time()), json.dumps(payload, ensure_ascii=False), wid))


def _require_no_regeneration(payload: dict[str, Any]) -> None:
    for field, label in (("cover_regenerating", "封面"), ("video_regenerating", "视频"), ("audio_regenerating", "配音")):
        if payload.get(field):
            raise HTTPException(409, f"{label}正在重新生成，请等待当前任务完成")


@contextmanager
def _queue_regeneration(db: Callable[[], AbstractContextManager[Any]], wid: str, label: str):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status,payload FROM workflows WHERE id=?", (wid,)).fetchone()
        if not row:
            raise HTTPException(404, "工作流不存在")
        if row["status"] != "completed":
            raise HTTPException(409, f"只有已完成的作品可以重新生成{label}")
        payload = json.loads(row["payload"])
        _require_no_regeneration(payload)
        yield conn, payload
        conn.execute("UPDATE workflows SET payload=?,updated_at=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), int(time.time()), wid))


def queue_video_regeneration(
    db: Callable[[], AbstractContextManager[Any]],
    regenerating: set[str],
    wid: str,
) -> None:
    """Mark a completed workflow so only its video can be composed again."""
    with _queue_regeneration(db, wid, "视频") as (_, payload):
        if not payload.get("audio"):
            raise HTTPException(409, "缺少配音，无法重新生成视频")
        if not payload.get("covers"):
            raise HTTPException(409, "缺少封面，无法重新生成视频")
        payload.update(video_regenerating=True, video_error="")
    regenerating.add(wid)


def queue_audio_regeneration(
    db: Callable[[], AbstractContextManager[Any]],
    regenerating: set[str],
    wid: str,
    request: AudioRegenerateRequest,
) -> None:
    """Mark a completed workflow so its narration and subtitles can be replaced."""
    with _queue_regeneration(db, wid, "配音") as (conn, payload):
        if not payload.get("polished_drafts"):
            raise HTTPException(409, "缺少分享稿，无法重新生成配音")
        values = request.model_dump(exclude_unset=True)
        music = payload.get("background_music")
        if "background_music_id" in values:
            music_id = values.pop("background_music_id")
            if music_id is None:
                music = None
            else:
                row = conn.execute("SELECT id,name,url,category,source_type,original_filename FROM background_music WHERE id=?", (music_id,)).fetchone()
                if row:
                    music = dict(row)
                elif not music or music.get("id") != music_id:
                    raise HTTPException(422, "选择的背景音乐不存在")
        options = {key: payload[key] for key in ("speech_rate", "speech_style", "speech_role", "background_music_volume",
                   "background_music_fade_in", "background_music_fade_out") if key in payload}
        if "speech_rate" not in options:
            for audio in payload.get("audio") or []:
                if audio.get("speech_rate") is not None:
                    options["speech_rate"] = audio["speech_rate"]
                    break
        voice = values.pop("voice")
        if voice != (payload.get("voices") or [None])[0] and "speech_style" not in values:
            options["speech_style"] = ""
        if (voice != (payload.get("voices") or [None])[0] or values.get("speech_style") == "") and "speech_role" not in values:
            options["speech_role"] = ""
        options.update(values, voices=[voice], background_music=music)
        options["speech_rate"] = effective_speech_rate(voice, options.get("speech_rate", 0))
        payload.update(audio_regenerating=True, audio_error="",
                       audio_regenerate_job={"id": uuid.uuid4().hex, "options": options})
    regenerating.add(wid)


def queue_cover_regeneration(db: Callable[[], AbstractContextManager[Any]], wid: str, cover_url: str) -> dict[str, str]:
    job = {"cover_url": cover_url, "id": uuid.uuid4().hex}
    with _queue_regeneration(db, wid, "封面") as (_, payload):
        if not any(cover.get("url") == cover_url for cover in payload.get("covers", [])):
            raise HTTPException(404, "这张封面不存在或已被替换，请刷新后重试")
        payload.update(cover_regenerating=job, cover_error=None)
    return job


def release_interrupted_video_regenerations(db: Callable[[], AbstractContextManager[Any]]) -> None:
    """Release interrupted work without discarding already generated assets."""
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT id, status, payload FROM workflows").fetchall()
        now = int(time.time())
        for row in rows:
            payload = json.loads(row["payload"])
            changed = False
            status = row["status"]
            if status in ("running", "queued"):
                status = "failed"
                payload["error"] = "制作因服务重启而中断，请重试；已生成的产物已保留"
                changed = True
            if payload.get("video_regenerating"):
                payload["video_regenerating"] = False
                payload["video_error"] = "重新生成已中断，请再试一次"
                changed = True
            if payload.get("audio_regenerating"):
                payload["audio_regenerating"] = False
                payload["audio_error"] = "重新生成已中断，请再试一次"
                payload.pop("audio_regenerate_job", None)
                payload.pop("audio_regenerate_voice", None)
                changed = True
            if job := payload.get("cover_regenerating"):
                payload["cover_regenerating"] = None
                payload["cover_error"] = {"cover_url": job["cover_url"], "message": "封面重新生成因服务重启而中断，请再试一次"}
                changed = True
            if not changed:
                continue
            conn.execute(
                "UPDATE workflows SET status=?, payload=?, updated_at=? WHERE id=?",
                (status, json.dumps(payload, ensure_ascii=False), now, row["id"]),
            )
