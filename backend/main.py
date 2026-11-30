from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from backend.modules.contracts import (
    AudioRegenerateRequest, BackgroundMusicCreate, BatchWorkflowCreate, BookCreate, CoverRegenerateRequest,
    PromptTemplateCreate, PromptTemplateUpdate, WorkflowCreate, WorkflowOptions, MusicDefaultRequest, SubtitlePreview, SpeechConnectionDraft, SpeechPreviewRequest,
)
from backend.modules.serializers import workflow_row
from backend.core.database import connection, initialize_schema
from backend.modules.media.storage import (
    cleanup_workflow_media as cleanup_media_directory,
    create_workflow_media_dir as create_media_directory,
    workflow_media_dir as resolve_media_directory,
)
from backend.modules.prompts.singletons import SingletonPromptUpdate, SingletonPromptsUpdate, list_singletons, update_singleton, update_singletons
from backend.modules.media.storage import with_video_paths
from backend.modules.prompts.service import create_template, delete_template, list_templates, update_template
from backend.modules.media.music import (
    MUSIC_FILE_PREFIX, copy_local_music, create_music, delete_music, list_music,
    local_music_path, set_default_music, update_music, upload_music,
)
from backend.integrations.subtitle_burn import subtitle_fonts
from backend.integrations.subtitle_preview import render_preview
from backend.modules.request_logs.service import clear_logs, list_logs, record_log
from backend.modules.settings.service import load_settings, save_settings, to_public
from backend.integrations.chat import complete_chat
from backend.integrations.cover import generate_cover as generate_external_cover, make_local_cover
from backend.integrations.firecrawl import search_book as search_book_sources
from backend.integrations.speech import (
    download_background_music,
    effective_speech_rate,
    mixable_voice_format,
    audio_extension as speech_audio_extension,
    build_ssml,
    make_demo_wav as make_demo_audio,
    speech_api_url,
    synthesize,
)
from backend.integrations.video import video_command as build_video_command
from backend.integrations.stock_video import download_stock_videos
from backend.integrations.subtitles import generate_subtitles, subtitle_language
from backend.modules.workflows.application import (
    create_workflow, delete_workflow, queue_audio_regeneration, queue_cover_regeneration, queue_retry, queue_video_regeneration,
    release_interrupted_video_regenerations,
)
from backend.modules.workflows.executor import execute_workflow, regenerate_workflow_audio, regenerate_workflow_videos
from backend.modules.workflows.broadcast import writing_pipeline
from backend.modules.workflows.cover_regeneration import regenerate_workflow_cover
from backend.modules.workflows.repository import get_workflow, list_workflows, save_workflow as persist_workflow
from backend.api.system import build_router as build_system_router

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)
DATA = ROOT / "data"
MEDIA = DATA / "media"
VOICE_SAMPLES = DATA / "voice_samples"
BACKGROUND_MUSIC = DATA / "background_music"
VOICE_TRANSLATIONS_PATH = DATA / "voice_sample_translations.json"
DB_PATH = DATA / "storyforge.db"
DATA.mkdir(exist_ok=True)
MEDIA.mkdir(exist_ok=True)
VOICE_SAMPLES.mkdir(exist_ok=True)


@contextmanager
def db():
    with connection(DB_PATH) as conn:
        yield conn


def init_db() -> None:
    initialize_schema(db)


DEFAULT_SETTINGS = {
    "background_blur_enabled": False,
    "background_blur_strength": 20,
    "background_overlay_enabled": True,
    "background_overlay_opacity": 0.25,
    "text_api_base": "https://api.teamorouter.com/v1",
    "text_api_key": "",
    "image_api_base": "https://api.teamorouter.com/v1",
    "image_api_key": "",
    "model": "",
    "image_model": "",
    "firecrawl_enabled": True,
    "firecrawl_api_key": "",
    "azure_speech_key": "",
    "azure_speech_base": "https://eastus.tts.speech.microsoft.com",
    "voice_format": "audio-24khz-48kbitrate-mono-mp3",
    "voices": ["zh-CN-XiaoxiaoNeural"],
    "speech_rate": 0,
    "speech_style": "",
    "speech_role": "",
    "voice_filters": {"language": "", "locale": "", "scenario": "", "personality": ""},
    "video_orientation": "portrait",
    "burn_subtitles": True,
    "video_generation_method": "local",
    "stock_video_provider": "pexels",
    "pexels_api_base": "https://api.pexels.com/v1/videos/search",
    "pexels_api_key": "",
    "pixabay_api_base": "https://pixabay.com/api/videos/",
    "pixabay_api_key": "",
}


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    release_interrupted_video_regenerations(db)
    yield


app = FastAPI(title="StoryForge AI", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.mount("/media", StaticFiles(directory=MEDIA), name="media")
app.mount("/voice-samples", StaticFiles(directory=VOICE_SAMPLES), name="voice-samples")
DELETING_WORKFLOWS: set[str] = set()
DELETING_WORKFLOW_DIRS: dict[str, str] = {}
REGENERATING_VIDEOS: set[str] = set()
REGENERATING_AUDIO: set[str] = set()
VOICE_DOWNLOAD_STATUS: dict[str, Any] = {"status": "idle", "total": 0, "completed": 0, "failed": 0}
VOICE_TRANSLATION_LOCK = asyncio.Lock()
VOICE_SAMPLE_TEXT = "你好，欢迎收听这款流畅自然的AI配音。"


def get_settings() -> dict[str, Any]:
    return load_settings(db, DEFAULT_SETTINGS)


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return to_public(settings)


def log_request(request_type: str, request_url: str, request_params: dict[str, Any]) -> None:
    record_log(db, request_type, request_url, request_params)


app.include_router(build_system_router(db, get_settings, public_settings, save_settings, list_logs, clear_logs))


def save_workflow(wid: str, **changes: Any) -> None:
    persist_workflow(db, wid, **changes)


def create_workflow_media_dir() -> tuple[str, Path]:
    return create_media_directory(MEDIA)


def workflow_media_dir(output_dir: str) -> Path:
    return resolve_media_directory(MEDIA, output_dir)


def cleanup_workflow_media(wid: str, output_dir: str | None = None) -> int:
    return cleanup_media_directory(db, MEDIA, wid, output_dir)


async def llm(messages: list[dict[str, str]], settings: dict[str, Any], request_type: str = "文稿生成") -> str | None:
    return await complete_chat(messages, settings, request_type, log_request, httpx.AsyncClient)


async def search_book(book: dict[str, str], settings: dict[str, Any]) -> list[dict[str, str]]:
    return await search_book_sources(book, settings, log_request, httpx.AsyncClient)


def make_cover(path: Path, title: str, author: str, index: int) -> None:
    make_local_cover(path, title, author, index)


async def generate_cover(path: Path, title: str, author: str, description: str,
                         prompt: str, index: int, image_ratio: str, settings: dict[str, Any], *, allow_fallback: bool = True) -> tuple[bool, str]:
    return await generate_external_cover(
        path, title, author, description, prompt, index, image_ratio, settings,
        log_request, httpx.AsyncClient, make_cover, allow_fallback=allow_fallback,
    )


def make_demo_wav(path: Path, seconds: float = 3.0) -> None:
    make_demo_audio(path, seconds)


def speech_ssml(text: str, voice: str, rate: int, *, style: str = "", role: str = "") -> str:
    return build_ssml(text, voice, rate, voice_locale, style=style, role=role)


async def speech(text: str, voice: str, rate: int, settings: dict[str, Any], output: Path) -> Path | None:
    return await synthesize(text, voice, rate, settings, output, speech_ssml, make_demo_wav,
                            log_request, httpx.AsyncClient)


async def fetch_workflow_music(url: str, output_dir: Path, wid: str, *, filename_stem: str = "background-music") -> Path:
    if url.startswith(MUSIC_FILE_PREFIX):
        return await asyncio.to_thread(copy_local_music, BACKGROUND_MUSIC, url, output_dir, filename_stem)
    return await download_background_music(url, output_dir, wid, log_request, httpx.AsyncClient, filename_stem=filename_stem)


def audio_extension(output_format: str) -> str:
    return speech_audio_extension(output_format)


async def process_workflow(wid: str) -> None:
    def cleanup_deleted(workflow_id: str) -> None:
        cleanup_workflow_media(workflow_id, DELETING_WORKFLOW_DIRS.pop(workflow_id, None))
        DELETING_WORKFLOWS.discard(workflow_id)

    await execute_workflow(wid, db=db, workflow_row=workflow_row, get_settings=get_settings,
                           media_dir=workflow_media_dir, save=save_workflow,
                           is_deleting=DELETING_WORKFLOWS.__contains__, cleanup_deleted=cleanup_deleted,
                           llm=llm, search_book=search_book, speech=speech, audio_extension=audio_extension,
                           download_music=fetch_workflow_music,
                           generate_cover=generate_cover, video_command=build_video_command,
                           download_stock_videos=download_stock_videos, log_request=log_request,
                           generate_subtitles=generate_subtitles, subtitle_language=subtitle_language)


async def process_video_regeneration(wid: str) -> None:
    await regenerate_workflow_videos(
        wid, db=db, workflow_row=workflow_row, get_settings=get_settings,
        media_dir=workflow_media_dir, save=save_workflow,
        is_deleting=DELETING_WORKFLOWS.__contains__, regenerating=REGENERATING_VIDEOS,
        llm=llm, video_command=build_video_command,
        download_stock_videos=download_stock_videos, log_request=log_request,
    )


async def process_audio_regeneration(wid: str) -> None:
    await regenerate_workflow_audio(
        wid, db=db, workflow_row=workflow_row, get_settings=get_settings,
        media_dir=workflow_media_dir,
        is_deleting=DELETING_WORKFLOWS.__contains__, regenerating=REGENERATING_AUDIO,
        speech=speech, audio_extension=audio_extension, download_music=fetch_workflow_music,
        generate_subtitles=generate_subtitles, subtitle_language=subtitle_language,
        llm=llm,
    )


async def process_cover_regeneration(wid: str, job: dict[str, str]) -> None:
    await regenerate_workflow_cover(wid, job, db=db, media_dir=workflow_media_dir, get_settings=get_settings,
                                    generate_cover=generate_cover)


def _voice_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""


def _voice_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def voice_item(**fields: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "short_name": "", "locale": "", "locale_name": "", "local_name": "", "display_name": "",
        "gender": "", "voice_type": "", "status": "", "sample_rate_hertz": "",
        "styles": [], "roles": [], "secondary_locales": [], "scenarios": [], "personalities": [],
    }
    item.update(fields)
    return item


def normalize_voice_item(voice: Any) -> dict[str, Any] | None:
    if not isinstance(voice, dict):
        return None
    short_name = _voice_text(voice.get("ShortName"))
    if not short_name:
        return None
    tag = voice.get("VoiceTag") if isinstance(voice.get("VoiceTag"), dict) else {}
    return voice_item(
        short_name=short_name,
        locale=_voice_text(voice.get("Locale")),
        locale_name=_voice_text(voice.get("LocaleName")),
        local_name=_voice_text(voice.get("LocalName")),
        display_name=_voice_text(voice.get("DisplayName")),
        gender=_voice_text(voice.get("Gender")),
        voice_type=_voice_text(voice.get("VoiceType")),
        status=_voice_text(voice.get("Status")),
        sample_rate_hertz=_voice_text(voice.get("SampleRateHertz")),
        styles=_voice_list(voice.get("StyleList")),
        roles=_voice_list(voice.get("RolePlayList")),
        secondary_locales=_voice_list(voice.get("SecondaryLocaleList")),
        scenarios=_voice_list(tag.get("TailoredScenarios")),
        personalities=_voice_list(tag.get("VoicePersonalities")),
    )


async def fetch_voice_items(settings: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    key = settings.get("azure_speech_key")
    if not key:
        demo_voices = [
            ("zh-CN-XiaoxiaoNeural", "Female"),
            ("zh-CN-YunxiNeural", "Male"),
            ("zh-CN-XiaoyiNeural", "Female"),
        ]
        return ([voice_item(short_name=name, locale="zh-CN", locale_name="Chinese (Mandarin, Simplified)",
                            local_name=name, display_name=name, gender=gender, voice_type="Neural")
                 for name, gender in demo_voices], True)
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(speech_api_url(settings["azure_speech_base"], "/cognitiveservices/voices/list"),
                                    headers={"Ocp-Apim-Subscription-Key": key})
        response.raise_for_status()
    items = []
    for voice in response.json():
        item = normalize_voice_item(voice)
        if item:
            items.append(item)
    return items, False


@app.get("/api/voices")
async def voices():
    items, demo = await fetch_voice_items(get_settings())
    return {"voices": [item["short_name"] for item in items], "items": items, "demo": demo}


def speech_draft_settings(value: SpeechConnectionDraft) -> dict[str, Any]:
    settings = dict(get_settings())
    if value.azure_speech_base is not None:
        settings["azure_speech_base"] = value.azure_speech_base
    if value.azure_speech_key is not None and value.azure_speech_key != "••••••••":
        settings["azure_speech_key"] = value.azure_speech_key.strip()
    if not settings.get("azure_speech_key"):
        raise HTTPException(503, "请填写微软语音服务密钥")
    return settings


def speech_provider_error(exc: Exception) -> HTTPException:
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code in (401, 403):
            return HTTPException(502, "语音服务鉴权失败，请检查 API 地址与密钥")
        return HTTPException(502, f"语音服务返回 HTTP {exc.response.status_code}，请检查参数后重试")
    return HTTPException(502, "无法完成语音请求，请检查网络与语音服务地址后重试")


@app.post("/api/voices")
async def voices_with_draft(value: SpeechConnectionDraft):
    settings = speech_draft_settings(value)
    try:
        items, demo = await fetch_voice_items(settings)
    except httpx.HTTPError as exc:
        raise speech_provider_error(exc) from None
    return {"voices": [item["short_name"] for item in items], "items": items, "demo": demo}


@app.post("/api/speech/preview")
async def speech_preview(value: SpeechPreviewRequest):
    settings = speech_draft_settings(value)
    settings.update(speech_style=value.speech_style, speech_role=value.speech_role,
                    voice_format=mixable_voice_format(value.voice_format))
    VOICE_SAMPLES.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="preview-", dir=VOICE_SAMPLES) as directory:
            output = Path(directory) / ("sample" + speech_audio_extension(settings["voice_format"]))
            actual = await speech(value.text, value.voice, value.speech_rate, settings, output)
            if actual is None or not actual.is_file() or not actual.stat().st_size:
                raise HTTPException(502, "语音服务没有生成可播放的试听音频")
            types = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".webm": "audio/webm"}
            return Response(actual.read_bytes(), media_type=types.get(actual.suffix, "audio/wav"), headers={"Cache-Control": "no-store"})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except httpx.HTTPError as exc:
        raise speech_provider_error(exc) from None
    except (OSError, RuntimeError):
        raise HTTPException(502, "试听音频生成失败，请检查语音参数与本地音频工具后重试") from None


def voice_locale(voice: str) -> str:
    parts = voice.split("-")
    return "-".join(parts[:2]) if len(parts) >= 2 else "zh-CN"


def load_voice_translations() -> dict[str, str]:
    try:
        return json.loads(VOICE_TRANSLATIONS_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


async def localized_voice_sample_text(locale: str, settings: dict[str, Any]) -> str:
    locale = locale.strip() or "zh-CN"
    if locale.lower().startswith(("zh-", "yue-", "wuu-")):
        return VOICE_SAMPLE_TEXT
    cache_key = f"{locale}|{VOICE_SAMPLE_TEXT}"
    async with VOICE_TRANSLATION_LOCK:
        translations = load_voice_translations()
        if translations.get(cache_key):
            return translations[cache_key]
        translated = await llm([
            {"role": "system", "content": "你是专业本地化译者。只输出译文，不要引号、说明或额外内容。"},
            {"role": "user", "content": f"将下面试听文案翻译成 {locale} 地区自然、口语化的表达：\n{VOICE_SAMPLE_TEXT}"},
        ], settings)
        if not translated:
            return VOICE_SAMPLE_TEXT
        translated = translated.strip().strip('"“”')
        translations[cache_key] = translated
        VOICE_TRANSLATIONS_PATH.write_text(json.dumps(translations, ensure_ascii=False, indent=2), encoding="utf-8")
        return translated


def voice_sample_path(voice: str, speech_rate: int = 0, sample_text: str = VOICE_SAMPLE_TEXT) -> Path:
    cache_key = f"natural-v1|{voice}|{effective_speech_rate(voice, speech_rate)}|{sample_text}"
    digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:20]
    return VOICE_SAMPLES / f"{digest}.mp3"


async def ensure_voice_sample(voice: str, settings: dict[str, Any], locale: str = "") -> Path:
    speech_rate = settings.get("speech_rate", 0)
    sample_text = await localized_voice_sample_text(locale or voice_locale(voice), settings)
    target = voice_sample_path(voice, speech_rate, sample_text)
    if target.exists() and target.stat().st_size > 0:
        return target
    preview_settings = {**settings, "voice_format": "audio-24khz-96kbitrate-mono-mp3", "speech_style": "", "speech_role": ""}
    if not await speech(sample_text, voice, speech_rate, preview_settings, target):
        raise HTTPException(503, "请先配置微软语音服务密钥")
    return target


@app.get("/api/voices/{voice}/preview")
async def voice_preview(voice: str, locale: str = ""):
    target = await ensure_voice_sample(voice, get_settings(), locale)
    return FileResponse(target, media_type="audio/mpeg")


async def download_all_voice_samples() -> None:
    settings = get_settings()
    items, _ = await fetch_voice_items(settings)
    VOICE_DOWNLOAD_STATUS.update(status="running", total=len(items), completed=0, failed=0)
    for item in items:
        try:
            await ensure_voice_sample(item["short_name"], settings, item.get("locale", ""))
            VOICE_DOWNLOAD_STATUS["completed"] += 1
        except Exception:
            VOICE_DOWNLOAD_STATUS["failed"] += 1
    VOICE_DOWNLOAD_STATUS["status"] = "completed"


@app.post("/api/voices/download-all", status_code=202)
def voices_download_all(tasks: BackgroundTasks):
    if VOICE_DOWNLOAD_STATUS["status"] in ("queued", "running"):
        return VOICE_DOWNLOAD_STATUS
    if not get_settings().get("azure_speech_key"):
        raise HTTPException(400, "请先配置微软语音服务密钥")
    VOICE_DOWNLOAD_STATUS.update(status="queued", total=0, completed=0, failed=0)
    tasks.add_task(download_all_voice_samples)
    return VOICE_DOWNLOAD_STATUS


@app.get("/api/voices/download-all/status")
def voices_download_status():
    return VOICE_DOWNLOAD_STATUS


@app.get("/api/background-music")
def background_music_list(q: str = "", page: int = Query(1, ge=1), page_size: int = Query(8, ge=1, le=50)):
    return list_music(db, q, page, page_size)


@app.post("/api/background-music", status_code=201)
def background_music_create(value: BackgroundMusicCreate):
    return create_music(db, value)


@app.post("/api/background-music/upload", status_code=201)
async def background_music_upload(
    request: Request, name: str = Query(min_length=1, max_length=120),
    filename: str = Query(min_length=1, max_length=255), category: str = Query(default="", max_length=80),
):
    return await upload_music(db, BACKGROUND_MUSIC, request, name, category, filename)


@app.put("/api/background-music/{music_id}/upload")
async def background_music_replace(
    music_id: str, request: Request, name: str = Query(min_length=1, max_length=120),
    filename: str = Query(min_length=1, max_length=255), category: str = Query(default="", max_length=80),
):
    return await upload_music(db, BACKGROUND_MUSIC, request, name, category, filename, music_id)


@app.get("/api/background-music/files/{filename}")
def background_music_file(filename: str):
    return FileResponse(local_music_path(BACKGROUND_MUSIC, filename))


@app.put("/api/background-music/{music_id}/default")
def background_music_default(music_id: str, value: MusicDefaultRequest):
    return set_default_music(db, music_id, value.is_default)


@app.get("/api/subtitle-fonts")
def available_subtitle_fonts():
    return {"items": subtitle_fonts()}


@app.post("/api/subtitle-preview")
def subtitle_preview(value: SubtitlePreview):
    try:
        return Response(render_preview(value), media_type="image/png", headers={"Cache-Control": "no-store"})
    except (RuntimeError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc


@app.put("/api/background-music/{music_id}")
def background_music_update(music_id: str, value: BackgroundMusicCreate):
    return update_music(db, music_id, value)


@app.delete("/api/background-music/{music_id}", status_code=204)
def background_music_delete(music_id: str):
    delete_music(db, music_id)


@app.get("/api/prompts")
def prompts_list(kind: str | None = None):
    return list_templates(db, kind)


@app.get("/api/prompts/singletons")
def singleton_prompts_list():
    return list_singletons(db)


@app.put("/api/prompts/singletons/{kind}")
def singleton_prompt_update(kind: str, value: SingletonPromptUpdate):
    return update_singleton(db, kind, value)


@app.put("/api/prompts/singletons")
def singleton_prompts_update(value: SingletonPromptsUpdate):
    return update_singletons(db, value)


@app.get("/api/prompts/writing-pipeline")
def prompts_writing_pipeline():
    return writing_pipeline()


@app.post("/api/prompts", status_code=201)
def prompt_create(value: PromptTemplateCreate):
    return create_template(db, value)


@app.put("/api/prompts/{prompt_id}")
def prompt_update(prompt_id: str, value: PromptTemplateUpdate):
    return update_template(db, prompt_id, value)


@app.delete("/api/prompts/{prompt_id}", status_code=204)
def prompt_delete(prompt_id: str):
    delete_template(db, prompt_id)


@app.get("/api/workflows")
def workflows_list():
    return [with_video_paths(item, MEDIA) for item in list_workflows(db)]


@app.get("/api/workflows/{wid}")
def workflow_get(wid: str):
    return with_video_paths(get_workflow(db, wid), MEDIA)


@app.delete("/api/workflows/{wid}")
def workflow_delete(wid: str):
    return delete_workflow(db, cleanup_workflow_media, DELETING_WORKFLOWS, DELETING_WORKFLOW_DIRS, wid)


def create_workflow_record(book: BookCreate, options: WorkflowOptions) -> str:
    return create_workflow(db, create_workflow_media_dir, book, options)


@app.post("/api/workflows", status_code=202)
def workflow_create(value: WorkflowCreate, tasks: BackgroundTasks):
    book = BookCreate(book_title=value.book_title, author=value.author, edition=value.edition)
    wid = create_workflow_record(book, value)
    tasks.add_task(process_workflow, wid)
    return {"id": wid, "status": "queued"}


async def process_workflows_parallel(workflow_ids: list[str]) -> None:
    await asyncio.gather(*(process_workflow(wid) for wid in workflow_ids))


@app.post("/api/workflows/batch", status_code=202)
def workflows_batch_create(value: BatchWorkflowCreate, tasks: BackgroundTasks):
    workflows = []
    for book in value.books:
        wid = create_workflow_record(book, value)
        workflows.append({"id": wid, "book_title": book.book_title, "status": "queued"})
    tasks.add_task(process_workflows_parallel, [workflow["id"] for workflow in workflows])
    return {"count": len(workflows), "workflows": workflows}


@app.post("/api/workflows/{wid}/retry", status_code=202)
def workflow_retry(wid: str, tasks: BackgroundTasks):
    queue_retry(db, wid)
    REGENERATING_VIDEOS.discard(wid)
    REGENERATING_AUDIO.discard(wid)
    tasks.add_task(process_workflow, wid)
    return {"id": wid, "status": "queued"}


@app.post("/api/workflows/{wid}/regenerate-video", status_code=202)
def workflow_regenerate_video(wid: str, tasks: BackgroundTasks):
    queue_video_regeneration(db, REGENERATING_VIDEOS, wid)
    tasks.add_task(process_video_regeneration, wid)
    return {"id": wid, "status": "completed", "video_regenerating": True}


@app.post("/api/workflows/{wid}/regenerate-audio", status_code=202)
def workflow_regenerate_audio(wid: str, value: AudioRegenerateRequest, tasks: BackgroundTasks):
    queue_audio_regeneration(db, REGENERATING_AUDIO, wid, value)
    tasks.add_task(process_audio_regeneration, wid)
    return {"id": wid, "status": "completed", "audio_regenerating": True}


@app.post("/api/workflows/{wid}/regenerate-cover", status_code=202)
def workflow_regenerate_cover(wid: str, value: CoverRegenerateRequest, tasks: BackgroundTasks):
    job = queue_cover_regeneration(db, wid, value.cover_url)
    tasks.add_task(process_cover_regeneration, wid, job)
    return {"id": wid, "status": "completed", "cover_regenerating": job}


@app.post("/api/video/record-label-images", status_code=201)
async def upload_record_label(request: Request):
    from backend.integrations.record_labels import store_label
    chunks = []
    length = 0
    async for chunk in request.stream():
        length += len(chunk)
        if length > 10 * 1024 * 1024:
            raise HTTPException(413, "图片不能超过 10MB")
        chunks.append(chunk)
    try:
        image_id = await asyncio.to_thread(store_label, b"".join(chunks))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"id": image_id, "url": f"/api/video/record-label-images/{image_id}"}


@app.get("/api/video/record-label-images/{image_id}")
def read_record_label(image_id: str):
    import re
    from backend.integrations.record_labels import label_path
    if image_id not in ("initial", "default") and not re.fullmatch(r"[a-f0-9]{32}", image_id):
        raise HTTPException(404, "图片不存在")
    return FileResponse(label_path(None if image_id == "default" else image_id), media_type="image/png")
