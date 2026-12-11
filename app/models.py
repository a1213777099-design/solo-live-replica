"""Request and configuration models."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Stability = Literal["stable", "natural", "expressive"]
SpeechRole = Literal["reader", "preview", "auto-reply-comment", "auto-reply-event"]
EventType = Literal["enter", "like", "follow", "gift"]


class TtsOptions(BaseModel):
    speed: float = Field(default=1.0, ge=0.75, le=1.35)
    stability: Stability = "natural"
    quality_steps: int = Field(default=12, ge=6, le=25)
    language: str = "zh"
    volume: float = Field(default=1.0, ge=0.0, le=2.0)


class AppSettings(BaseModel):
    voice_id: str = ""
    custom_reference: str = ""
    output_device: str = "system-default"
    options: TtsOptions = Field(default_factory=TtsOptions)


class SpeechRequest(BaseModel):
    text: str
    role: SpeechRole = "preview"
    voice_id: str = ""
    output_device: str = ""
    cache_key: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    options: TtsOptions | None = None


class ReaderRequest(BaseModel):
    folder_id: str
    item_id: str
    start_index: int = 0
    voice_id: str = ""
    output_device: str = ""
    options: TtsOptions | None = None


class FolderRequest(BaseModel):
    name: str


class ItemRequest(BaseModel):
    title: str = ""
    text: str


class ConnectRequest(BaseModel):
    url: str
    visible: bool = True


class DeviceTestRequest(BaseModel):
    device: str = ""


class AliyunVoiceRequest(BaseModel):
    id: str
    name: str = ""


class PresetReply(BaseModel):
    keyword: str
    reply: str
    enabled: bool = True


class EventReply(BaseModel):
    event_type: EventType
    replies: list[str] = Field(default_factory=list)
    enabled: bool = True


class ReplyConfig(BaseModel):
    enabled: bool = True
    rhythm: Literal["calm", "low_comment_active", "high_comment_selective"] = "low_comment_active"
    mention_name: bool = True
    max_reply_chars: int = Field(default=36, ge=8, le=120)
    max_queue_size: int = Field(default=1, ge=1, le=10)
    flow_strategy: Literal["skip", "queue"] = "skip"
    keyword_allowlist: list[str] = Field(default_factory=list)
    keyword_blocklist: list[str] = Field(default_factory=list)
    banned_words: list[str] = Field(default_factory=list)
    preset_replies: list[PresetReply] = Field(default_factory=list)
    event_replies: list[EventReply] = Field(default_factory=list)
