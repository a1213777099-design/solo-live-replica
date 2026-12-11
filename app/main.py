"""SOLO直播 复刻版 backend: live room connection, script reading, auto reply."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import audio_out, voices
from .aliyun_tts import AliyunTtsEngine
from .cloud_tts import CloudTtsEngine
from .douyin_collector import DouyinCollector
from .live_reply import LiveReplyManager
from .models import (
    AliyunVoiceRequest,
    AppSettings,
    ConnectRequest,
    DeviceTestRequest,
    FolderRequest,
    ItemRequest,
    ReaderRequest,
    ReplyConfig,
    SpeechRequest,
)
from .scripts_store import ScriptsStore, split_segments
from .settings import Settings, load_settings
from .speech_queue import SpeechQueue, build_cache_key
from .tts_engine import IndexTtsEngine

STATIC_DIR = Path(__file__).parent / "static"
LIVE_REPLY_QUALITY_CAP = 8


class AppContext:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.online = settings.tts_engine in {"cloud", "aliyun"}
        if settings.tts_engine == "aliyun":
            self.engine = AliyunTtsEngine(settings)
        elif settings.tts_engine == "cloud":
            self.engine = CloudTtsEngine()
        else:
            self.engine = IndexTtsEngine(settings)
        self.queue = SpeechQueue(self.engine, settings.tts_dir)
        self.scripts = ScriptsStore(settings.scripts_file)
        self.app_settings = self._load_app_settings()
        self.reply = LiveReplyManager(settings.reply_file, self._dispatch_reply, self.queue.pending)
        self.collector = DouyinCollector(settings, self._on_danmaku)

    # ---- persisted UI settings ---------------------------------------
    def _load_app_settings(self) -> AppSettings:
        path = self.settings.settings_file
        if path.is_file():
            try:
                model = AppSettings.model_validate_json(path.read_text(encoding="utf-8"))
                self._ensure_voice(model)
                return model
            except Exception:
                pass
        model = AppSettings()
        self._ensure_voice(model)
        return model

    def _ensure_voice(self, model: AppSettings) -> None:
        if self.online:
            if not model.voice_id or model.voice_id == voices.CUSTOM_VOICE_ID:
                model.voice_id = self.engine.default_voice
            return
        if model.voice_id == voices.CUSTOM_VOICE_ID and model.custom_reference:
            return
        available = voices.list_system_voices(self.settings.system_voice_dir)
        if model.voice_id and any(voice["id"] == model.voice_id for voice in available):
            return
        model.voice_id = str(available[0]["id"]) if available else ""

    def save_app_settings(self, model: AppSettings) -> AppSettings:
        if model.voice_id == voices.CUSTOM_VOICE_ID:
            if self.online:
                raise HTTPException(400, "在线音色不支持自定义参考音频，请选择在线音色")
            if not model.custom_reference or not Path(model.custom_reference).is_file():
                raise HTTPException(400, "自定义参考音频不存在，请先选择有效的音频文件")
        self._ensure_voice(model)
        if not model.voice_id:
            raise HTTPException(400, "没有可用音色，请检查 config.json 的 system_voice_dir")
        self.app_settings = model
        self._persist_app_settings()
        return model

    def _persist_app_settings(self) -> None:
        path = self.settings.settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.app_settings.model_dump_json(indent=2), encoding="utf-8")

    def resolve_voice(self, voice_id: str) -> str:
        if self.online:
            if not voice_id:
                return self.engine.default_voice
            if not self.engine.is_known_voice(voice_id):
                raise HTTPException(400, "所选在线音色不存在，请重新选择音色")
            return voice_id
        try:
            return voices.resolve_reference(
                voice_id, self.settings.system_voice_dir, self.app_settings.custom_reference
            )
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc

    # ---- speech dispatch ---------------------------------------------
    async def submit_speech(
        self,
        *,
        text: str,
        role: str,
        voice_id: str = "",
        output_device: str = "",
        options=None,
        cache_key: str = "",
        meta: dict[str, Any] | None = None,
        quality_cap: int | None = None,
    ):
        app_settings = self.app_settings
        resolved_options = options or app_settings.options
        resolved_voice = voice_id or app_settings.voice_id
        reference = self.resolve_voice(resolved_voice)
        steps = resolved_options.quality_steps
        if quality_cap is not None:
            steps = min(steps, quality_cap)
        if not cache_key:
            cache_key = build_cache_key(
                text,
                voice_id=resolved_voice,
                speed=resolved_options.speed,
                stability=resolved_options.stability,
                language=resolved_options.language,
            )
        return await self.queue.submit(
            role=role,
            text=text,
            reference_audio=reference,
            output_device=output_device or app_settings.output_device,
            speed=resolved_options.speed,
            stability=resolved_options.stability,
            quality_steps=steps,
            language=resolved_options.language,
            volume=resolved_options.volume,
            cache_key=cache_key,
            meta=meta or {},
        )

    async def _dispatch_reply(self, text: str, role: str) -> None:
        await self.submit_speech(
            text=text,
            role=role,
            meta={"source": "live-reply"},
            quality_cap=LIVE_REPLY_QUALITY_CAP,
        )

    async def _on_danmaku(self, danmaku: dict) -> None:
        await self.reply.ingest(danmaku)


settings = load_settings()
ctx = AppContext(settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.tts_dir.mkdir(parents=True, exist_ok=True)
    ctx.queue.start()
    yield
    await ctx.collector.disconnect()
    await ctx.queue.shutdown()
    ctx.engine.stop()


app = FastAPI(title="SOLO直播 复刻版", lifespan=lifespan)


# ---- status ----------------------------------------------------------
@app.get("/api/status")
async def read_status() -> dict:
    engine = await ctx.engine.health()
    return {
        "engine": engine,
        "collector": ctx.collector.status(),
        "queue": ctx.queue.snapshot(),
        "reply": ctx.reply.status(),
    }


@app.get("/api/settings")
async def read_settings() -> dict:
    return ctx.app_settings.model_dump()


@app.put("/api/settings")
async def update_settings(payload: AppSettings) -> dict:
    return ctx.save_app_settings(payload).model_dump()


@app.get("/api/voices")
async def read_voices() -> dict:
    if ctx.online:
        try:
            return {"voices": await ctx.engine.list_voices(), "directory": ""}
        except Exception as exc:
            raise HTTPException(502, f"获取在线音色失败：{exc}") from exc
    return {
        "voices": voices.list_system_voices(settings.system_voice_dir),
        "directory": settings.system_voice_dir,
    }


# ---- aliyun cloned voices --------------------------------------------
def _require_aliyun_engine() -> AliyunTtsEngine:
    if not isinstance(ctx.engine, AliyunTtsEngine):
        raise HTTPException(400, "当前语音引擎不是阿里云语音（config.json 的 tts_engine 需为 aliyun）")
    return ctx.engine


@app.get("/api/aliyun/voices")
async def read_aliyun_voices() -> dict:
    return {"voices": _require_aliyun_engine().all_voices()}


@app.post("/api/aliyun/voices")
async def add_aliyun_voice(payload: AliyunVoiceRequest) -> dict:
    engine = _require_aliyun_engine()
    try:
        voice = await engine.add_voice(payload.id, payload.name)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not ctx.app_settings.voice_id or ctx.app_settings.voice_id == voices.CUSTOM_VOICE_ID:
        ctx._ensure_voice(ctx.app_settings)
        ctx._persist_app_settings()
    return voice


@app.delete("/api/aliyun/voices/{voice_id}")
async def delete_aliyun_voice(voice_id: str) -> dict:
    try:
        _require_aliyun_engine().remove_voice(voice_id)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    if ctx.app_settings.voice_id == voice_id:
        ctx.app_settings.voice_id = ""
        ctx._ensure_voice(ctx.app_settings)
        ctx._persist_app_settings()
    return {"deleted": 1}


@app.get("/api/devices")
async def read_devices() -> dict:
    return {"devices": audio_out.list_output_devices()}


@app.post("/api/devices/test")
async def test_device(payload: DeviceTestRequest) -> dict:
    device = payload.device or ctx.app_settings.output_device
    try:
        resolved = await asyncio.to_thread(audio_out.play_tone, device)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"device": resolved}


@app.post("/api/engine/start")
async def start_engine() -> dict:
    return await ctx.engine.ensure_started()


@app.post("/api/engine/stop")
async def stop_engine() -> dict:
    ctx.engine.stop()
    return {"state": "stopped"}


# ---- speech ----------------------------------------------------------
@app.post("/api/speech")
async def create_speech(payload: SpeechRequest) -> dict:
    text = payload.text.strip()
    if not text:
        raise HTTPException(400, "话术内容不能为空")
    job = await ctx.submit_speech(
        text=text,
        role=payload.role,
        voice_id=payload.voice_id,
        output_device=payload.output_device,
        options=payload.options,
        cache_key=payload.cache_key,
        meta=payload.meta,
    )
    return job.as_dict()


@app.get("/api/speech/state")
async def read_speech_state() -> dict:
    return ctx.queue.snapshot()


@app.post("/api/speech/stop")
async def stop_speech() -> dict:
    return {"cancelled": ctx.queue.cancel_all()}


@app.post("/api/speech/jobs/{job_id}/cancel")
async def cancel_speech(job_id: str) -> dict:
    if not ctx.queue.cancel(job_id):
        raise HTTPException(404, "该播报任务已结束或不存在")
    return {"cancelled": 1}


@app.post("/api/reader/play")
async def reader_play(payload: ReaderRequest) -> dict:
    item = ctx.scripts.find_item(payload.folder_id, payload.item_id)
    if item is None:
        raise HTTPException(404, "未找到该话术")
    segments = split_segments(item.get("text", ""))
    if not segments:
        raise HTTPException(400, "话术内容为空")

    ctx.queue.cancel_roles({"reader"})
    start = max(0, min(payload.start_index, len(segments) - 1))
    jobs = []
    for index in range(start, len(segments)):
        job = await ctx.submit_speech(
            text=segments[index],
            role="reader",
            voice_id=payload.voice_id,
            output_device=payload.output_device,
            options=payload.options,
            meta={
                "source": "reader",
                "folder_id": payload.folder_id,
                "item_id": payload.item_id,
                "segment_index": index,
                "segment_count": len(segments),
            },
        )
        jobs.append(job.as_dict())
    return {"segments": segments, "start_index": start, "jobs": jobs}


@app.post("/api/reader/stop")
async def reader_stop() -> dict:
    return {"cancelled": ctx.queue.cancel_roles({"reader"})}


# ---- scripts ---------------------------------------------------------
@app.get("/api/scripts")
async def read_scripts() -> dict:
    return {"folders": ctx.scripts.folders}


@app.post("/api/scripts/folders")
async def create_folder(payload: FolderRequest) -> dict:
    return ctx.scripts.create_folder(payload.name)


@app.patch("/api/scripts/folders/{folder_id}")
async def rename_folder(folder_id: str, payload: FolderRequest) -> dict:
    folder = ctx.scripts.rename_folder(folder_id, payload.name)
    if folder is None:
        raise HTTPException(404, "未找到该分组")
    return folder


@app.delete("/api/scripts/folders/{folder_id}")
async def delete_folder(folder_id: str) -> dict:
    if not ctx.scripts.delete_folder(folder_id):
        raise HTTPException(404, "未找到该分组")
    return {"deleted": 1}


@app.post("/api/scripts/folders/{folder_id}/items")
async def create_item(folder_id: str, payload: ItemRequest) -> dict:
    item = ctx.scripts.create_item(folder_id, payload.title, payload.text)
    if item is None:
        raise HTTPException(404, "未找到该分组")
    return item


@app.patch("/api/scripts/folders/{folder_id}/items/{item_id}")
async def update_item(folder_id: str, item_id: str, payload: ItemRequest) -> dict:
    item = ctx.scripts.update_item(folder_id, item_id, payload.title, payload.text)
    if item is None:
        raise HTTPException(404, "未找到该话术")
    return item


@app.delete("/api/scripts/folders/{folder_id}/items/{item_id}")
async def delete_item(folder_id: str, item_id: str) -> dict:
    if not ctx.scripts.delete_item(folder_id, item_id):
        raise HTTPException(404, "未找到该话术")
    return {"deleted": 1}


# ---- live room -------------------------------------------------------
@app.get("/api/live/status")
async def read_live_status() -> dict:
    return ctx.collector.status()


@app.post("/api/live/connect")
async def connect_live(payload: ConnectRequest) -> dict:
    try:
        return await ctx.collector.connect(payload.url, payload.visible)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/live/disconnect")
async def disconnect_live() -> dict:
    return await ctx.collector.disconnect()


@app.post("/api/live/danmaku")
async def ingest_danmaku(payload: dict) -> dict:
    return await ctx.reply.ingest(payload)


@app.get("/api/live/reply/config")
async def read_reply_config() -> dict:
    return ctx.reply.config


@app.put("/api/live/reply/config")
async def update_reply_config(payload: ReplyConfig) -> dict:
    return ctx.reply.update(payload.model_dump())


@app.post("/api/live/reply/start")
async def start_reply() -> dict:
    return ctx.reply.start()


@app.post("/api/live/reply/stop")
async def stop_reply() -> dict:
    return ctx.reply.stop()


@app.get("/api/live/reply/events")
async def read_reply_events() -> dict:
    return {"events": list(ctx.reply.events)}


# ---- static ----------------------------------------------------------
@app.get("/fake-live")
async def fake_live() -> FileResponse:
    return FileResponse(STATIC_DIR / "fake-live.html", media_type="text/html")


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
