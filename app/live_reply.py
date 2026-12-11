"""Danmaku -> spoken reply rules.

This replica has no LLM: a viewer message is answered only when it matches a
keyword preset. Enter/like/follow/gift events use their own reply pools with
per-event cooldowns.
"""
from __future__ import annotations

import json
import random
import re
import time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

EVENT_TYPES = ("enter", "like", "follow", "gift")
EVENT_COOLDOWN = {"enter": 20.0, "like": 25.0, "follow": 5.0, "gift": 5.0}
RHYTHM_RULES = {
    "calm": {"interval": 10.0, "per_viewer": 0.0},
    "low_comment_active": {"interval": 3.0, "per_viewer": 0.0},
    "high_comment_selective": {"interval": 8.0, "per_viewer": 30.0},
}
NAME_PLACEHOLDER = "{昵称}"
GIFT_PLACEHOLDER = "{礼物名}"
MASKED_NAME = re.compile(r"[*＊•·…]")

DEFAULT_CONFIG: dict = {
    "enabled": True,
    "rhythm": "low_comment_active",
    "mention_name": True,
    "max_reply_chars": 36,
    "max_queue_size": 1,
    "flow_strategy": "skip",
    "keyword_allowlist": [],
    "keyword_blocklist": ["抽奖", "互关"],
    "banned_words": [],
    "preset_replies": [
        {"keyword": "多少钱", "reply": "价格在左下角链接里，点开就能看到。", "enabled": True},
        {"keyword": "怎么买", "reply": "点左下角小黄车，选好规格直接下单就行。", "enabled": True},
        {"keyword": "在哪买", "reply": "左下角小黄车就是购买入口。", "enabled": True},
        {"keyword": "快递", "reply": "默认发顺丰，两到三天就能收到。", "enabled": True},
        {"keyword": "优惠", "reply": "今天下单有直播间专属价，链接里已经减好了。", "enabled": True},
        {"keyword": "便宜", "reply": "今天下单有直播间专属价，链接里已经减好了。", "enabled": True},
        {"keyword": "尺码", "reply": "链接里有尺码表，不确定就把你平时穿的码数打出来。", "enabled": True},
        {"keyword": "退货", "reply": "支持七天无理由，有问题随时找客服。", "enabled": True},
    ],
    "event_replies": [
        {
            "event_type": "enter",
            "enabled": True,
            "replies": [
                f"欢迎{NAME_PLACEHOLDER}进直播间",
                f"{NAME_PLACEHOLDER}来啦，快找个位置坐",
                f"哈喽{NAME_PLACEHOLDER}，今天想聊点什么",
                f"欢迎新朋友{NAME_PLACEHOLDER}",
                f"{NAME_PLACEHOLDER}晚上好呀",
            ],
        },
        {
            "event_type": "like",
            "enabled": True,
            "replies": [
                f"谢谢{NAME_PLACEHOLDER}的点赞",
                f"小红心收到啦，谢谢{NAME_PLACEHOLDER}",
                f"感谢{NAME_PLACEHOLDER}点亮屏幕",
                f"点赞收到，{NAME_PLACEHOLDER}手速真快",
            ],
        },
        {
            "event_type": "follow",
            "enabled": True,
            "replies": [
                f"谢谢{NAME_PLACEHOLDER}的关注",
                f"欢迎{NAME_PLACEHOLDER}成为粉丝",
                f"关注收到，{NAME_PLACEHOLDER}常来玩",
                f"谢谢{NAME_PLACEHOLDER}，以后开播见",
            ],
        },
        {
            "event_type": "gift",
            "enabled": True,
            "replies": [
                f"谢谢{NAME_PLACEHOLDER}送的{GIFT_PLACEHOLDER}",
                f"收到{GIFT_PLACEHOLDER}，感谢{NAME_PLACEHOLDER}",
                f"{NAME_PLACEHOLDER}太客气了，谢谢你的{GIFT_PLACEHOLDER}",
                f"感谢{NAME_PLACEHOLDER}的心意",
            ],
        },
    ],
}


def clean_viewer_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "", name or "")
    return cleaned[:8] or "这位朋友"


def gift_name_of(message: str, raw: dict | None = None) -> str:
    raw = raw or {}
    for key in ("gift_name", "GiftName", "gift", "Gift"):
        value = str(raw.get(key) or "").strip()
        if value:
            return value[:20]
    match = re.search(r"送出(?:了)?\s*([^，。！？!?,]{1,20})", message or "")
    return match.group(1).strip() if match else "礼物"


def detect_event_type(message: str, raw: dict | None = None) -> str:
    raw = raw or {}
    explicit = str(raw.get("event_type") or raw.get("EventType") or "").lower()
    if explicit in EVENT_TYPES:
        return explicit
    text = message or ""
    if "送出" in text or "礼物" in text:
        return "gift"
    if "关注" in text:
        return "follow"
    if "点赞" in text or "赞了" in text:
        return "like"
    if "进入" in text or "来了" in text:
        return "enter"
    return "comment"


def sanitize_reply(text: str, max_chars: int) -> str:
    content = re.sub(r"\s+", " ", (text or "").strip()).strip(" -，,。；;")
    if len(content) <= max_chars:
        return content
    cut = content[:max_chars]
    for mark in "。！？!?，,；;":
        index = cut.rfind(mark)
        if index >= max_chars // 2:
            return cut[: index + 1]
    return cut + "。"


class LiveReplyManager:
    def __init__(
        self,
        path: Path,
        dispatch: Callable[[str, str], Awaitable[None]],
        pending_count: Callable[[str], int],
    ) -> None:
        self.path = path
        self._dispatch = dispatch
        self._pending_count = pending_count
        self.config: dict = {}
        self.running = False
        self.events: deque[dict] = deque(maxlen=80)
        self.counters: dict[str, int] = {}
        self._last_event_time: dict[str, float] = {}
        self._last_candidate: dict[str, int] = {}
        self._last_comment_reply = 0.0
        self._last_viewer_reply: dict[str, float] = {}
        self._recent_messages: deque[str] = deque(maxlen=40)
        self.load()

    # ---- configuration ------------------------------------------------
    def load(self) -> None:
        if self.path.is_file():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    self.config = {**json.loads(json.dumps(DEFAULT_CONFIG)), **stored}
                    self._reset_counters()
                    return
            except Exception:
                pass
        self.config = json.loads(json.dumps(DEFAULT_CONFIG))
        self._reset_counters()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")

    def update(self, config: dict) -> dict:
        merged = {**self.config, **{key: value for key, value in config.items() if key in DEFAULT_CONFIG}}
        self.config = merged
        self.save()
        return self.config

    def _reset_counters(self) -> None:
        self.counters = {name: 0 for name in ("comment", "enter", "like", "follow", "gift", "replied", "skipped")}

    # ---- runtime ------------------------------------------------------
    def start(self) -> dict:
        self.running = True
        return self.status()

    def stop(self) -> dict:
        self.running = False
        return self.status()

    def status(self) -> dict:
        return {
            "running": self.running,
            "enabled": bool(self.config.get("enabled", True)),
            "counters": dict(self.counters),
        }

    async def ingest(self, danmaku: dict) -> dict:
        message = str(danmaku.get("message") or "").strip()
        viewer = str(danmaku.get("viewer") or "").strip()
        raw = danmaku.get("raw") if isinstance(danmaku.get("raw"), dict) else {}
        event_type = detect_event_type(message, raw)
        record = {
            "time": time.time(),
            "room_id": str(danmaku.get("room_id") or ""),
            "viewer": viewer,
            "message": message,
            "event_type": event_type,
            "gift_name": gift_name_of(message, raw) if event_type == "gift" else "",
            "accepted": False,
            "reason": "",
            "reply": "",
        }

        self.events.appendleft(record)
        if not self.running:
            record["reason"] = "自动回复未启动"
            return record
        if not self.config.get("enabled", True):
            record["reason"] = "自动回复已关闭"
            return record

        self.counters[event_type] = self.counters.get(event_type, 0) + 1
        if event_type == "comment":
            await self._handle_comment(record)
        else:
            await self._handle_event(record)
        return record

    async def _handle_comment(self, record: dict) -> None:
        message = record["message"]
        if not message:
            record["reason"] = "空消息"
            return

        lower = message.lower()
        banned = self._first_hit(lower, self.config.get("banned_words", []))
        if banned:
            self._skip(record, f"命中违禁词：{banned}")
            return
        blocked = self._first_hit(lower, self.config.get("keyword_blocklist", []))
        if blocked:
            self._skip(record, f"命中屏蔽词：{blocked}")
            return
        allowlist = self.config.get("keyword_allowlist", [])
        if allowlist and not self._first_hit(lower, allowlist):
            self._skip(record, "不在关键词白名单")
            return

        preset = self._match_preset(lower)
        if preset is None:
            self._skip(record, "未命中关键词预设")
            return
        if not self._rhythm_allows(record):
            self._skip(record, "节奏策略跳过")
            return

        reply = sanitize_reply(self._render(preset["reply"], record), int(self.config["max_reply_chars"]))
        if self.config.get("mention_name", True):
            reply = self._mention(record["viewer"], reply)
        if not reply:
            self._skip(record, "回复内容为空")
            return
        if not self._queue_allows():
            self._skip(record, "语音队列已满")
            return

        await self._dispatch(reply, "auto-reply-comment")
        record["accepted"] = True
        record["reply"] = reply
        self.counters["replied"] = self.counters.get("replied", 0) + 1
        now = time.time()
        self._last_comment_reply = now
        self._last_viewer_reply[clean_viewer_name(record["viewer"])] = now
        self._recent_messages.append(re.sub(r"\s+", "", lower))

    async def _handle_event(self, record: dict) -> None:
        event_type = record["event_type"]
        item = next(
            (
                entry
                for entry in self.config.get("event_replies", [])
                if entry.get("event_type") == event_type and entry.get("enabled", True)
            ),
            None,
        )
        candidates = [str(value).strip() for value in (item or {}).get("replies", []) if str(value).strip()]
        if not candidates:
            record["reason"] = "该事件未配置回复"
            return

        now = time.time()
        cooldown = EVENT_COOLDOWN[event_type]
        elapsed = now - self._last_event_time.get(event_type, 0.0)
        if elapsed < cooldown:
            record["reason"] = f"事件冷却中（{int(cooldown - elapsed) + 1} 秒）"
            return
        if self._pending_count("auto-reply-event") >= 1:
            record["reason"] = "上一条事件播报未完成"
            return

        index = self._pick_candidate(event_type, len(candidates))
        self._last_event_time[event_type] = now
        reply = sanitize_reply(
            self._render(candidates[index], record), int(self.config["max_reply_chars"])
        )
        if not reply:
            record["reason"] = "回复内容为空"
            return
        await self._dispatch(reply, "auto-reply-event")
        record["accepted"] = True
        record["reply"] = reply
        self.counters["replied"] = self.counters.get("replied", 0) + 1

    # ---- helpers ------------------------------------------------------
    @staticmethod
    def _first_hit(lower_message: str, words: list[str]) -> str:
        for word in words:
            candidate = str(word).strip()
            if candidate and candidate.lower() in lower_message:
                return candidate
        return ""

    def _match_preset(self, lower_message: str) -> dict | None:
        best: dict | None = None
        for item in self.config.get("preset_replies", []):
            keyword = str(item.get("keyword") or "").strip()
            reply = str(item.get("reply") or "").strip()
            if not item.get("enabled", True) or not keyword or not reply:
                continue
            if keyword.lower() in lower_message:
                if best is None or len(keyword) > len(str(best.get("keyword") or "")):
                    best = item
        return best

    def _rhythm_allows(self, record: dict) -> bool:
        rule = RHYTHM_RULES.get(self.config.get("rhythm", "low_comment_active"), RHYTHM_RULES["low_comment_active"])
        now = time.time()
        key = re.sub(r"\s+", "", record["message"].lower())
        if key in self._recent_messages:
            return False
        if now - self._last_comment_reply < rule["interval"]:
            return False
        if rule["per_viewer"] > 0:
            viewer_key = clean_viewer_name(record["viewer"])
            if now - self._last_viewer_reply.get(viewer_key, 0.0) < rule["per_viewer"]:
                return False
        return True

    def _queue_allows(self) -> bool:
        pending = self._pending_count("auto-reply-comment")
        limit = int(self.config.get("max_queue_size", 1))
        if pending < limit:
            return True
        if self.config.get("flow_strategy") == "queue" and pending < limit * 4:
            return True
        return False

    @staticmethod
    def _render(template: str, record: dict) -> str:
        return (
            str(template or "")
            .replace(NAME_PLACEHOLDER, clean_viewer_name(record["viewer"]))
            .replace(GIFT_PLACEHOLDER, record.get("gift_name") or "礼物")
        )

    @staticmethod
    def _mention(viewer: str, reply: str) -> str:
        raw = (viewer or "").strip()
        if not raw or raw in {"观众", "这位朋友", "用户"} or MASKED_NAME.search(raw):
            return reply
        name = clean_viewer_name(raw)
        return reply if reply.startswith(name) else f"{name}，{reply}"

    def _pick_candidate(self, event_type: str, size: int) -> int:
        if size <= 1:
            return 0
        previous = self._last_candidate.get(event_type)
        options = [index for index in range(size) if index != previous]
        index = random.choice(options)
        self._last_candidate[event_type] = index
        return index

    def _skip(self, record: dict, reason: str) -> None:
        record["reason"] = reason
        self.counters["skipped"] = self.counters.get("skipped", 0) + 1
