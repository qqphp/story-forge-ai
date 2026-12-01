"""Transport contracts shared by HTTP route modules.

Keeping validation models outside the application entry point makes HTTP
interfaces explicit and avoids coupling business code to FastAPI setup.
"""

from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


class PromptItem(BaseModel):
    text: str
    enabled: bool = True


class WorkflowOptions(BaseModel):
    local_cover: bool = False
    generate_chapters: bool = False
    video_ratios: list[Literal["16:9", "9:16", "3:4", "4:3"]] = Field(default_factory=lambda: ["16:9", "9:16"], min_length=1, max_length=4)
    writing_prompt_ids: list[str] = Field(default_factory=list, max_length=1)
    cover_prompt_ids: list[str] = Field(default_factory=list, max_length=1)
    voice: str = Field(default="zh-CN-XiaoxiaoNeural", min_length=1, max_length=120)
    speech_rate: int = Field(default=0, ge=-50, le=100)
    speech_style: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    speech_role: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    background_music_id: str | None = Field(default=None, max_length=40)
    background_music_volume: float = Field(default=.2, ge=0, le=1)
    background_music_fade_in: float = Field(default=0, ge=0, le=10)
    background_music_fade_out: float = Field(default=5, ge=0, le=10)

    @field_validator("video_ratios")
    @classmethod
    def unique_video_ratios(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))


class BookCreate(BaseModel):
    book_title: str = Field(min_length=1, max_length=160)
    author: str = Field(default="", max_length=120)
    edition: str = Field(default="", max_length=120)

    @field_validator("book_title", mode="before")
    @classmethod
    def trim_title(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class WorkflowCreate(WorkflowOptions, BookCreate):
    pass


class AudioRegenerateRequest(BaseModel):
    voice: str = Field(min_length=1, max_length=120)
    speech_rate: int = Field(default=0, ge=-50, le=100)
    speech_style: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    speech_role: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    background_music_id: str | None = Field(default=None, max_length=40)
    background_music_volume: float = Field(default=.2, ge=0, le=1)
    background_music_fade_in: float = Field(default=2, ge=0, le=10)
    background_music_fade_out: float = Field(default=2, ge=0, le=10)

    @field_validator("voice")
    @classmethod
    def validate_voice(cls, value: str) -> str:
        voice = value.strip()
        if not voice or any(char in voice for char in "/\\"):
            raise ValueError("音色无效")
        return voice


class CoverRegenerateRequest(BaseModel):
    cover_url: str = Field(min_length=1, max_length=2048)


class BatchWorkflowCreate(WorkflowOptions):
    books: list[BookCreate] = Field(min_length=1, max_length=50)


MAX_PROMPT_LENGTH = 100_000
DEFAULT_IMAGE_SIZES = ["1:1", "16:9", "9:16"]
IMAGE_SIZES = {"1:1", "4:5", "2:3", "3:4", "9:16", "6:7", "1.91:1", "2.35:1", "3:2", "4:3", "16:9"}


class WritingStep(BaseModel):
    id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)

    @field_validator("name", "text", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


def validate_writing_steps(steps: list[WritingStep] | None) -> list[WritingStep] | None:
    if steps is not None:
        ids = [step.id for step in steps]
        if len(set(ids)) != len(ids):
            raise ValueError("流程步骤 ID 不能重复")
        if not any(key not in ("research", "plan", "review") for key in ids):
            raise ValueError("流程至少需要一个生成正文的步骤")
        if "review" in ids and ids[-1] != "review":
            raise ValueError("质量审核应放在流程最后")
    return steps


class PromptTemplateCreate(BaseModel):
    kind: str = Field(pattern="^(writing|cover)$")
    name: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)
    duration_minutes: int | None = Field(default=None, ge=1, le=60)
    steps: list[WritingStep] | None = Field(default=None, min_length=1, max_length=30)
    _validate_steps = field_validator("steps")(validate_writing_steps)
    image_sizes: list[str] = Field(default_factory=lambda: list(DEFAULT_IMAGE_SIZES), max_length=len(IMAGE_SIZES))

    @field_validator("image_sizes")
    @classmethod
    def validate_image_sizes(cls, values: list[str]) -> list[str]:
        values = list(dict.fromkeys(values))
        if not values or any(value not in IMAGE_SIZES for value in values):
            raise ValueError("图片尺寸无效")
        return values


class PromptTemplateUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)
    duration_minutes: int | None = Field(default=None, ge=1, le=60)
    steps: list[WritingStep] | None = Field(default=None, min_length=1, max_length=30)
    _validate_steps = field_validator("steps")(validate_writing_steps)
    image_sizes: list[str] = Field(default_factory=lambda: list(DEFAULT_IMAGE_SIZES), max_length=len(IMAGE_SIZES))

    @field_validator("image_sizes")
    @classmethod
    def validate_image_sizes(cls, values: list[str]) -> list[str]:
        return PromptTemplateCreate.validate_image_sizes(values)


class FirecrawlTestRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    api_key: str = ""

    @field_validator("query", mode="before")
    @classmethod
    def trim_query(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ModelListRequest(BaseModel):
    provider: Literal["text", "image"]
    api_base: str
    api_key: str = ""

    @field_validator("api_base")
    @classmethod
    def validate_api_base(cls, value: str) -> str:
        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("API 地址应为完整的 http 或 https 服务根地址")
        return value


class SubtitleStyle(BaseModel):
    font_id: str = "source-han-serif"
    @field_validator("font_id")
    @classmethod
    def validate_font(cls, value: str) -> str:
        from backend.integrations.fonts import load_font_manifest
        if value not in {f["id"] for f in load_font_manifest()["fonts"] if f.get("selectable", f["id"] not in ("noto-color-emoji", "noto-sans-symbols-2"))}:
            raise ValueError("未知字幕字体")
        return value

    font_size: int = Field(default=52, ge=24, le=96)
    text_color: str = Field(default="#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    bold: bool = False
    mode: Literal["box", "outline"] = "outline"
    background_color: str = Field(default="#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    background_opacity: float = Field(default=0, ge=0, le=1)
    outline_color: str = Field(default="#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    outline_width: int = Field(default=2, ge=0, le=8)
    position: Literal["top", "center", "bottom"] = "center"
    margin_horizontal: int = Field(default=48, ge=0, le=200)
    margin_vertical: int | None = Field(default=None, ge=0, le=300)


class SubtitlePreview(BaseModel):
    video_generation_method: Literal["local", "stock"] = "local"
    background_blur_enabled: bool = False
    background_blur_strength: float = Field(default=20, ge=0, le=100)
    background_overlay_enabled: bool = True
    background_overlay_opacity: float = Field(default=0.25, ge=0, le=1)
    record_label_image_id: str | None = Field(default=None, pattern=r"^(initial|[a-f0-9]{32})$")
    orientation: Literal["landscape", "portrait", "3:4", "4:3"] = "portrait"
    style: SubtitleStyle = Field(default_factory=SubtitleStyle)
    text: str = Field(default="慢下来，读一本好书。\n在文字中遇见更大的世界。", min_length=1, max_length=200)


class MusicDefaultRequest(BaseModel):
    is_default: bool


class VoiceFilters(BaseModel):
    language: str = Field(default="", max_length=120)
    locale: str = Field(default="", max_length=120)
    scenario: str = Field(default="", max_length=120)
    personality: str = Field(default="", max_length=120)


class SpeechConnectionDraft(BaseModel):
    azure_speech_base: str | None = Field(default=None, max_length=2000)
    azure_speech_key: str | None = Field(default=None, max_length=2000)

    @field_validator("azure_speech_base")
    @classmethod
    def validate_base(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("请填写完整的语音 API 根地址，不包含密钥或查询参数")
        return value


class SpeechPreviewRequest(SpeechConnectionDraft):
    text: str = Field(min_length=1, max_length=1000)
    voice: str = Field(min_length=1, max_length=120, pattern=r"^[^/\\]+$")
    speech_rate: int = Field(default=0, ge=-50, le=100)
    speech_style: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    speech_role: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    voice_format: str = Field(default="audio-24khz-96kbitrate-mono-mp3", max_length=120)

    @field_validator("text", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class SettingsPayload(BaseModel):
    background_blur_enabled: bool = False
    background_blur_strength: float = Field(default=20, ge=0, le=100)
    background_overlay_enabled: bool = True
    background_overlay_opacity: float = Field(default=0.25, ge=0, le=1)
    record_label_image_id: str | None = Field(default=None, pattern=r"^(initial|[a-f0-9]{32})$")
    text_api_base: str = "https://api.teamorouter.com/v1"
    text_api_key: str = ""
    image_api_base: str = "https://api.teamorouter.com/v1"
    image_api_key: str = ""
    model: str = ""
    image_model: str = ""
    firecrawl_enabled: bool = True
    firecrawl_api_key: str = ""
    azure_speech_key: str = ""
    azure_speech_base: str = "https://eastus.tts.speech.microsoft.com"
    voice_format: str = "audio-24khz-48kbitrate-mono-mp3"
    voice_filters: VoiceFilters = Field(default_factory=VoiceFilters)
    voices: list[str] = ["zh-CN-XiaoxiaoNeural"]
    speech_rate: int = Field(default=0, ge=-50, le=100)
    speech_style: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    speech_role: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    video_orientation: str = Field(default="portrait", pattern="^(landscape|portrait)$")
    burn_subtitles: bool = True
    subtitle_style: SubtitleStyle = Field(default_factory=SubtitleStyle)
    video_generation_method: str = Field(default="local", pattern="^(local|stock)$")
    stock_video_provider: str = Field(default="pexels", pattern="^(pexels|pixabay)$")
    pexels_api_base: str = "https://api.pexels.com/v1/videos/search"
    pexels_api_key: str = ""
    pixabay_api_base: str = "https://pixabay.com/api/videos/"
    pixabay_api_key: str = ""

    @field_validator("pexels_api_base", "pixabay_api_base")
    @classmethod
    def require_stock_api_https(cls, value: str) -> str:
        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme.lower() != "https" or not parsed.netloc:
            raise ValueError("无版权视频 API 地址必须使用 https")
        return value


class BackgroundMusicCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2000)
    category: str = Field(default="", max_length=80)
    source_type: Literal["https", "local"] = "https"

    @field_validator("url")
    @classmethod
    def require_https(cls, value: str) -> str:
        value = value.strip()
        parsed = urlparse(value)
        if value.startswith("/api/background-music/files/"):
            return value
        if parsed.scheme.lower() != "https" or not parsed.netloc:
            raise ValueError("背景音乐链接必须使用 https")
        return value
