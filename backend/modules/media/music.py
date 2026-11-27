"""Background-music catalog use cases."""

import asyncio
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from backend.integrations.speech import _validate_music
from backend.modules.contracts import BackgroundMusicCreate

MUSIC_FILE_PREFIX = "/api/background-music/files/"
MUSIC_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".webm"}
MAX_MUSIC_BYTES = 100 * 1024 * 1024


def local_music_path(directory: Path, filename: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}\.(?:mp3|wav|m4a|aac|ogg|opus|flac|webm)", filename):
        raise HTTPException(404, "背景音乐文件不存在")
    path = directory / filename
    if path.resolve().parent != directory.resolve() or not path.is_file():
        raise HTTPException(404, "背景音乐文件不存在")
    return path


async def upload_music(
    db: Callable[[], AbstractContextManager[Any]], directory: Path, request: Request,
    name: str, category: str, filename: str, music_id: str | None = None,
) -> dict[str, Any]:
    original = filename.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(original).suffix.lower()
    if suffix not in MUSIC_EXTENSIONS:
        raise HTTPException(422, "请选择 MP3、WAV、M4A、AAC、OGG、OPUS、FLAC 或 WebM 音频")
    if not name.strip():
        raise HTTPException(422, "请填写背景音乐名称")
    if music_id:
        with db() as conn:
            if not conn.execute("SELECT id FROM background_music WHERE id=?", (music_id,)).fetchone():
                raise HTTPException(404, "背景音乐不存在")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{uuid.uuid4().hex}{suffix}"
    staged = target.with_suffix(".upload")
    value = BackgroundMusicCreate(name=name, category=category, url=MUSIC_FILE_PREFIX + target.name, source_type="local")
    try:
        size = 0
        with staged.open("wb") as output:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_MUSIC_BYTES:
                    raise HTTPException(413, "音乐文件不能超过 100MB")
                await asyncio.to_thread(output.write, chunk)
        try:
            await asyncio.to_thread(_validate_music, staged)
        except RuntimeError as exc:
            raise HTTPException(422, "文件不包含有效音频，请选择可播放的音乐文件") from exc
        staged.replace(target)
        if music_id:
            return update_music(db, music_id, value, original_filename=original)
        return create_music(db, value, original_filename=original)
    except (OSError, subprocess.TimeoutExpired) as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(503, "音乐保存或音频检测失败，请检查存储空间与 FFprobe 后重试") from exc
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        staged.unlink(missing_ok=True)


def copy_local_music(directory: Path, url: str, output_dir: Path, filename_stem: str) -> Path:
    try:
        source = local_music_path(directory, url.removeprefix(MUSIC_FILE_PREFIX))
        _validate_music(source)
        target = output_dir / f"{filename_stem}{source.suffix}"
        staged = target.with_suffix(".copy")
        try:
            shutil.copyfile(source, staged)
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
        return target
    except (HTTPException, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("本地背景音乐不存在或无效，请更换文件后重试") from exc


def list_music(db: Callable[[], AbstractContextManager[Any]], query: str, page: int, page_size: int) -> dict[str, Any]:
    where, params = "", []
    if query.strip():
        where = " WHERE name LIKE ? OR category LIKE ?"
        needle = f"%{query.strip()}%"
        params = [needle, needle]
    with db() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS count FROM background_music{where}", params).fetchone()["count"]
        rows = conn.execute(f"SELECT * FROM background_music{where} ORDER BY created_at DESC LIMIT ? OFFSET ?", (*params, page_size, (page - 1) * page_size)).fetchall()
        default = conn.execute("SELECT * FROM background_music WHERE is_default=1").fetchone()
    return {"items": [music_row(row) for row in rows], "default_item": music_row(default) if default else None, "total": total, "page": page, "page_size": page_size}


def music_row(row: Any) -> dict[str, Any]:
    return {**dict(row), "is_default": bool(row["is_default"])}


def set_default_music(db: Callable[[], AbstractContextManager[Any]], music_id: str, is_default: bool) -> dict[str, Any]:
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT id FROM background_music WHERE id=?", (music_id,)).fetchone():
            raise HTTPException(404, "背景音乐不存在")
        if is_default:
            conn.execute("UPDATE background_music SET is_default=0 WHERE is_default=1")
        conn.execute("UPDATE background_music SET is_default=? WHERE id=?", (int(is_default), music_id))
        row = conn.execute("SELECT * FROM background_music WHERE id=?", (music_id,)).fetchone()
    return music_row(row)


def create_music(db: Callable[[], AbstractContextManager[Any]], value: BackgroundMusicCreate, *, original_filename: str | None = None) -> dict[str, Any]:
    if value.source_type == "local" and original_filename is None:
        raise HTTPException(422, "本地音乐请通过文件上传添加")
    if value.source_type == "https" and value.url.startswith(MUSIC_FILE_PREFIX):
        raise HTTPException(422, "背景音乐链接必须使用 https")
    music_id, now = uuid.uuid4().hex[:12], int(time.time())
    with db() as conn:
        conn.execute("INSERT INTO background_music(id,name,url,category,created_at,source_type,original_filename) VALUES(?,?,?,?,?,?,?)", (music_id, value.name.strip(), value.url, value.category.strip(), now, value.source_type, original_filename or ""))
        row = conn.execute("SELECT * FROM background_music WHERE id=?", (music_id,)).fetchone()
    return music_row(row)


def update_music(db: Callable[[], AbstractContextManager[Any]], music_id: str, value: BackgroundMusicCreate, *, original_filename: str | None = None) -> dict[str, Any]:
    with db() as conn:
        current = conn.execute("SELECT * FROM background_music WHERE id=?", (music_id,)).fetchone()
        if not current:
            raise HTTPException(404, "背景音乐不存在")
        if value.source_type == "local" and original_filename is None:
            if current["source_type"] != "local" or current["url"] != value.url:
                raise HTTPException(422, "更换本地音乐请上传文件")
            original_filename = current["original_filename"]
        if value.source_type == "https" and value.url.startswith(MUSIC_FILE_PREFIX):
            raise HTTPException(422, "背景音乐链接必须使用 https")
        conn.execute("UPDATE background_music SET name=?,url=?,category=?,source_type=?,original_filename=? WHERE id=?", (value.name.strip(), value.url, value.category.strip(), value.source_type, original_filename or "", music_id))
        row = conn.execute("SELECT * FROM background_music WHERE id=?", (music_id,)).fetchone()
    return music_row(row)


def delete_music(db: Callable[[], AbstractContextManager[Any]], music_id: str) -> None:
    with db() as conn:
        if conn.execute("DELETE FROM background_music WHERE id=?", (music_id,)).rowcount == 0:
            raise HTTPException(404, "背景音乐不存在")
