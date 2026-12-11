"""Single-worker priority speech queue: synthesize with IndexTTS, then play."""
from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .audio_out import play_file, stop_playback
from .tts_engine import IndexTtsEngine

ROLE_PRIORITY = {
    "auto-reply-comment": 0,
    "auto-reply-event": 1,
    "preview": 5,
    "reader": 10,
}
MAX_FINISHED_JOBS = 60
MAX_CACHE_FILES = 300


def build_cache_key(
    text: str,
    *,
    voice_id: str,
    speed: float,
    stability: str,
    language: str,
) -> str:
    fingerprint = json.dumps(
        {
            "text": text,
            "voice": voice_id,
            "speed": f"{speed:.2f}",
            "stability": stability,
            "language": language,
            "version": 1,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:32]


@dataclass
class SpeechJob:
    id: str
    role: str
    text: str
    reference_audio: str
    output_device: str
    speed: float
    stability: str
    quality_steps: int
    language: str
    volume: float
    cache_key: str = ""
    meta: dict = field(default_factory=dict)
    status: str = "queued"
    message: str = "排队中"
    progress: int = 0
    audio_path: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "role": self.role,
            "text": self.text,
            "status": self.status,
            "message": self.message,
            "progress": self.progress,
            "audio_path": self.audio_path,
            "meta": self.meta,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class SpeechQueue:
    def __init__(self, engine: IndexTtsEngine, tts_dir: Path) -> None:
        self.engine = engine
        self.tts_dir = tts_dir
        self.jobs: dict[str, SpeechJob] = {}
        self.current_id: str | None = None
        self.playing = False
        self._queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._sequence = itertools.count()
        self._cancelled: set[str] = set()
        self._worker: asyncio.Task | None = None

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run())

    async def shutdown(self) -> None:
        self.cancel_all()
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except (asyncio.CancelledError, Exception):
                pass
            self._worker = None

    async def submit(
        self,
        *,
        role: str,
        text: str,
        reference_audio: str,
        output_device: str,
        speed: float = 1.0,
        stability: str = "natural",
        quality_steps: int = 12,
        language: str = "zh",
        volume: float = 1.0,
        cache_key: str = "",
        meta: dict | None = None,
    ) -> SpeechJob:
        job = SpeechJob(
            id=uuid4().hex[:16],
            role=role,
            text=text,
            reference_audio=reference_audio,
            output_device=output_device,
            speed=speed,
            stability=stability,
            quality_steps=quality_steps,
            language=language,
            volume=volume,
            cache_key=cache_key,
            meta=meta or {},
        )
        self.jobs[job.id] = job
        await self._queue.put((ROLE_PRIORITY.get(role, 10), next(self._sequence), job))
        self.start()
        return job

    def get(self, job_id: str) -> SpeechJob | None:
        return self.jobs.get(job_id)

    def pending(self, role: str | None = None) -> int:
        return sum(
            1
            for job in self.jobs.values()
            if job.status in {"queued", "running"} and (role is None or job.role == role)
        )

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status not in {"queued", "running"}:
            return False
        self._cancelled.add(job_id)
        job.status = "cancelled"
        job.message = "已取消"
        job.updated_at = time.time()
        if job_id == self.current_id:
            # Synthesis cannot be interrupted mid-inference, but a playing
            # clip can be released immediately.
            stop_playback()
        return True

    def cancel_roles(self, roles: set[str]) -> int:
        return sum(
            1
            for job in list(self.jobs.values())
            if job.role in roles and self.cancel(job.id)
        )

    def cancel_all(self) -> int:
        return sum(1 for job in list(self.jobs.values()) if self.cancel(job.id))

    def snapshot(self) -> dict[str, object]:
        current = self.jobs.get(self.current_id) if self.current_id else None
        ordered = sorted(self.jobs.values(), key=lambda job: job.created_at, reverse=True)
        return {
            "current": current.as_dict() if current else None,
            "playing": self.playing,
            "pending": self.pending(),
            "jobs": [job.as_dict() for job in ordered[:40]],
        }

    async def _run(self) -> None:
        while True:
            _, _, job = await self._queue.get()
            try:
                if job.id in self._cancelled:
                    continue
                self.current_id = job.id
                await self._execute(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._finish(job, "failed", str(exc) or exc.__class__.__name__)
            finally:
                self.current_id = None
                self.playing = False
                self._queue.task_done()

    async def _execute(self, job: SpeechJob) -> None:
        output = self.tts_dir / f"{job.cache_key or job.id}.wav"
        self._update(job, status="running", progress=10, message="等待语音引擎")
        state = await self.engine.ensure_started()
        if state["state"] == "error":
            raise RuntimeError(str(state["message"]))

        if job.cache_key and output.is_file() and output.stat().st_size > 0:
            self._update(job, progress=60, message="命中语音缓存，准备播放")
        else:
            self._update(job, progress=25, message="正在合成语音")
            await self.engine.synthesize(
                text=job.text,
                reference_audio=job.reference_audio,
                output_path=output,
                speed=job.speed,
                stability=job.stability,
                quality_steps=job.quality_steps,
                language=job.language,
                seed=self._seed_for(job.reference_audio),
            )
            self._update(job, progress=70, message="合成完成，准备播放")

        if job.id in self._cancelled:
            self._discard(output, job)
            return

        self.playing = True
        self._update(job, progress=85, message="正在播放")
        try:
            resolved = await asyncio.to_thread(play_file, output, job.output_device, job.volume)
        except Exception:
            self._discard(output, job)
            raise
        finally:
            self.playing = False

        if job.id in self._cancelled:
            self._discard(output, job)
            return
        self._finish(job, "completed", f"已播放到 {resolved}", audio_path=str(output))
        self._discard(output, job)
        self._prune_cache()

    @staticmethod
    def _seed_for(reference_audio: str) -> int:
        digest = hashlib.sha256(Path(reference_audio).name.encode("utf-8")).hexdigest()
        return int(digest[:8], 16) & 0x7FFFFFFF

    def _update(self, job: SpeechJob, **fields: object) -> None:
        if job.id in self._cancelled:
            return
        for name, value in fields.items():
            setattr(job, name, value)
        job.updated_at = time.time()

    def _finish(self, job: SpeechJob, status: str, message: str, audio_path: str = "") -> None:
        if job.id not in self._cancelled:
            job.status = status
            job.message = message
            job.progress = 100 if status == "completed" else job.progress
            job.audio_path = audio_path
            job.updated_at = time.time()
        self._cancelled.discard(job.id)
        finished = [
            item
            for item in sorted(self.jobs.values(), key=lambda item: item.updated_at)
            if item.status in {"completed", "failed", "cancelled"}
        ]
        for item in finished[:-MAX_FINISHED_JOBS]:
            self.jobs.pop(item.id, None)

    @staticmethod
    def _discard(output: Path, job: SpeechJob) -> None:
        if not job.cache_key:
            output.unlink(missing_ok=True)

    def _prune_cache(self) -> None:
        try:
            files = sorted(self.tts_dir.glob("*.wav"), key=lambda item: item.stat().st_mtime)
        except OSError:
            return
        for stale in files[:-MAX_CACHE_FILES]:
            stale.unlink(missing_ok=True)
