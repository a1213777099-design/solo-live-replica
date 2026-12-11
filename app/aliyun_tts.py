"""Aliyun Voice Studio speech synthesis: one HTTP request per segment."""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from .settings import Settings

SYNTHESIS_URL = "https://convai-platform.aliyuncs.com/v1/tts/synthesize"
SYNTHESIS_TIMEOUT = 120.0
SAMPLE_RATE = 24000
MAX_TEXT_CHARS = 2000
STATUS_MESSAGES = {
    400: "参数错误（音色与模型不匹配或参数越界）",
    401: "API Key 无效或已过期",
    403: "音色无权限或审核未通过",
    404: "音色不存在（请从控制台音色管理复制音色 ID）",
    413: "文本超过 2000 字符",
    429: "请求过于频繁，已被限流",
    503: "阿里云语音引擎暂时不可用",
}


class AliyunTtsEngine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_error = ""
        self.voices_file = settings.data_dir / "aliyun-voices.json"
        self._managed = self._load_managed()

    @property
    def default_voice(self) -> str:
        if self.settings.aliyun_voice:
            return self.settings.aliyun_voice
        voices = self.all_voices()
        return str(voices[0]["id"]) if voices else ""

    def all_voices(self) -> list[dict[str, object]]:
        voices: list[dict[str, object]] = []
        seen: set[str] = set()
        for item in self.settings.aliyun_voices:
            voice_id = str(item["id"])
            seen.add(voice_id)
            voices.append(
                {"id": voice_id, "name": str(item.get("name") or voice_id), "source": "config"}
            )
        for item in self._managed:
            voice_id = str(item["id"])
            if voice_id in seen:
                continue
            voices.append(
                {"id": voice_id, "name": str(item.get("name") or voice_id), "source": "managed"}
            )
        return voices

    async def add_voice(self, voice_id: str, name: str = "") -> dict[str, object]:
        voice_id = voice_id.strip()
        name = name.strip()
        if not voice_id:
            raise RuntimeError("音色 ID 不能为空")
        if any(item["id"] == voice_id for item in self.all_voices()):
            raise RuntimeError("该音色 ID 已存在，无需重复添加")
        if not self.settings.aliyun_api_key:
            raise RuntimeError("未配置阿里云 API Key（secrets.json 的 aliyun_api_key）")
        probe = self.settings.tts_dir / ".voice-probe.wav"
        try:
            await self.synthesize(text="你好", reference_audio=voice_id, output_path=probe)
        finally:
            probe.unlink(missing_ok=True)
        entry = {"id": voice_id, "name": name or voice_id}
        self._managed.append(entry)
        self._save_managed()
        return {"id": entry["id"], "name": entry["name"], "source": "managed"}

    def remove_voice(self, voice_id: str) -> None:
        if any(str(item["id"]) == voice_id for item in self.settings.aliyun_voices):
            raise RuntimeError("该音色写在 config.json 的 aliyun_voices 中，请从配置文件移除")
        before = len(self._managed)
        self._managed = [item for item in self._managed if str(item["id"]) != voice_id]
        if len(self._managed) == before:
            raise RuntimeError("没有找到这个音色")
        self._save_managed()

    def _load_managed(self) -> list[dict[str, str]]:
        try:
            data = json.loads(self.voices_file.read_text(encoding="utf-8"))
        except Exception:
            return []
        return [
            {"id": str(item["id"]), "name": str(item.get("name") or item["id"])}
            for item in data
            if isinstance(item, dict) and item.get("id")
        ]

    def _save_managed(self) -> None:
        self.voices_file.parent.mkdir(parents=True, exist_ok=True)
        self.voices_file.write_text(
            json.dumps(self._managed, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def configuration_error(self) -> str:
        if not self.settings.aliyun_api_key:
            return "未配置阿里云 API Key（secrets.json 的 aliyun_api_key）"
        if not self.settings.aliyun_voice and not self.all_voices():
            return "未配置阿里云音色 ID（可在音色面板添加克隆音色，或填写 config.json 的 aliyun_voice）"
        return ""

    async def list_voices(self) -> list[dict[str, object]]:
        return [
            {
                "id": str(voice["id"]),
                "name": str(voice["name"]),
                "suffix": "阿里云" if voice["source"] == "config" else "克隆",
                "path": str(voice["id"]),
                "size": 0,
                "source": str(voice["source"]),
            }
            for voice in self.all_voices()
        ]

    def is_known_voice(self, voice_id: str) -> bool:
        voices = self.all_voices()
        return not voices or any(str(voice["id"]) == voice_id for voice in voices)

    async def health(self) -> dict[str, object]:
        problem = self.configuration_error()
        if problem:
            return self._state("unconfigured", problem)
        voices = await self.list_voices()
        return self._state("ready", f"阿里云语音就绪，共 {len(voices)} 个音色")

    async def ensure_started(self) -> dict[str, object]:
        return await self.health()

    async def synthesize(
        self,
        *,
        text: str,
        reference_audio: str,
        output_path: Path,
        speed: float = 1.0,
        stability: str = "natural",
        quality_steps: int = 12,
        language: str = "zh",
        seed: int = 0,
    ) -> Path:
        if len(text) > MAX_TEXT_CHARS:
            raise RuntimeError(f"文本超过 {MAX_TEXT_CHARS} 字符，请拆分后再合成")

        body: dict[str, object] = {
            "input": {
                "text": text,
                "voice": reference_audio or self.settings.aliyun_voice,
                "format": "wav",
                "sample_rate": SAMPLE_RATE,
                "rate": min(2.0, max(0.5, speed)),
                "language_hints": [language],
                "seed": seed % 65536,
            }
        }
        if self.settings.aliyun_model:
            body["model"] = self.settings.aliyun_model
        headers = {
            "Authorization": f"Bearer {self.settings.aliyun_api_key}",
            "Content-Type": "application/json",
            "X-TTS-TN": "enable",
        }

        try:
            async with httpx.AsyncClient(timeout=SYNTHESIS_TIMEOUT, trust_env=False) as client:
                response = await client.post(SYNTHESIS_URL, json=body, headers=headers)
                if response.status_code >= 400:
                    raise RuntimeError(self._describe_error(response))
                audio_url = str(response.json()["output"]["audio"]["url"])
                audio = await client.get(audio_url)
                audio.raise_for_status()
        except RuntimeError:
            raise
        except Exception as exc:
            self.last_error = str(exc)
            raise RuntimeError(f"阿里云语音合成失败：{exc}") from exc

        if len(audio.content) < 12 or audio.content[:4] != b"RIFF" or audio.content[8:12] != b"WAVE":
            self.last_error = "阿里云返回的音频无效"
            raise RuntimeError("阿里云返回的音频无效")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(audio.content)
        self.last_error = ""
        return output_path

    def stop(self) -> None:
        return None

    def _describe_error(self, response: httpx.Response) -> str:
        try:
            payload = response.json()
        except Exception:
            payload = {}
        error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        detail = str(error.get("message") or payload.get("message") or response.text.strip())
        summary = STATUS_MESSAGES.get(response.status_code, f"HTTP {response.status_code}")
        message = f"阿里云语音合成失败：{summary}｜{detail[:300]}"
        self.last_error = message
        return message

    def _state(self, state: str, message: str) -> dict[str, object]:
        return {
            "state": state,
            "message": message,
            "model_loaded": state == "ready",
            "device": "online",
            "url": "",
            "owned": False,
            "kind": "aliyun",
            "last_error": self.last_error,
        }
