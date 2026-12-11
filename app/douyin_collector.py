"""Douyin live room connection driven over a local Chromium/Edge debug session."""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlparse

import httpx
from websockets.asyncio.client import connect

from .settings import Settings

ALLOWED_HOSTS = ("douyin.com", "iesdouyin.com")
LOCAL_TEST_HOSTS = ("localhost", "127.0.0.1")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
WEB_RID_PATTERN = re.compile(r"(?:webRid|web_rid)[\"'\s:=]+(\d{6,})")
LIVE_PATH_PATTERN = re.compile(r"(?:^|/)live/(\d{6,})(?:$|/)")

ENDED_MARKERS = ("直播已结束", "当前直播已结束")
RETRY_MARKERS = ("服务器开小差了", "点击刷新重试", "页面加载失败", "网络异常")
LOGIN_MARKERS = ("扫码登录", "登录后观看", "登录抖音")
READY_MARKERS = ("在线观众", "小时榜", "人气榜", "欢迎来到直播间", "贡献用户")

POLL_INTERVAL = 0.65
MAX_RELOADS = 2
CREATE_NO_WINDOW = 0x08000000


def allowed_host(host: str) -> bool:
    host = (host or "").casefold()
    if host in LOCAL_TEST_HOSTS:
        return True
    return any(host == item or host.endswith("." + item) for item in ALLOWED_HOSTS)


def extract_web_rid(value: str) -> str:
    match = WEB_RID_PATTERN.search(value or "")
    if match:
        return match.group(1)
    parsed = urlparse(value if "://" in (value or "") else "https://" + (value or ""))
    path_match = LIVE_PATH_PATTERN.search(parsed.path or "")
    if path_match:
        return path_match.group(1)
    for pair in (parsed.query or "").split("&"):
        key, _, item = pair.partition("=")
        if key in {"web_rid", "webRid", "room_id"} and item.isdigit() and len(item) >= 6:
            return item
    return ""


def normalize_live_url(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        raise ValueError("请输入抖音直播间链接")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("只支持 http/https 直播间链接")
    if not allowed_host(parsed.hostname or ""):
        raise ValueError("只支持抖音直播间链接（douyin.com / iesdouyin.com）")
    web_rid = extract_web_rid(value)
    if web_rid:
        return f"https://live.douyin.com/{web_rid}"
    if (parsed.hostname or "").casefold() == "live.douyin.com":
        room = parsed.path.strip("/").split("/")[0] if parsed.path.strip("/") else ""
        if room.isdigit():
            return f"https://live.douyin.com/{room}"
    return value


async def resolve_live_url(raw: str) -> tuple[str, str]:
    url = normalize_live_url(raw)
    if (urlparse(url).hostname or "") in LOCAL_TEST_HOSTS:
        # Built-in test room served by this backend.
        return url, "local-test"
    web_rid = extract_web_rid(url)
    if web_rid:
        return url, web_rid
    async with httpx.AsyncClient(
        timeout=12.0,
        follow_redirects=True,
        trust_env=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        response = await client.get(url)
    final_url = str(response.url)
    web_rid = extract_web_rid(final_url) or extract_web_rid(response.text[:40000])
    if web_rid:
        return f"https://live.douyin.com/{web_rid}", web_rid
    raise ValueError("无法从该链接解析出抖音直播间编号")


class CdpSession:
    """Minimal Chrome DevTools Protocol client over one websocket."""

    def __init__(self, websocket) -> None:
        self._ws = websocket
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self.handlers: list[Callable[[str, dict], None]] = []

    async def start(self) -> None:
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                message = json.loads(raw)
                if "id" in message:
                    future = self._pending.pop(message["id"], None)
                    if future is None or future.done():
                        continue
                    error = message.get("error")
                    if error:
                        future.set_exception(RuntimeError(str(error.get("message") or "CDP 调用失败")))
                    else:
                        future.set_result(message.get("result") or {})
                    continue
                method = str(message.get("method") or "")
                params = message.get("params") or {}
                for handler in list(self.handlers):
                    try:
                        handler(method, params)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(RuntimeError("调试连接已断开"))
            self._pending.clear()

    async def send(self, method: str, params: dict | None = None, timeout: float = 15.0) -> dict:
        self._next_id += 1
        future = asyncio.get_running_loop().create_future()
        self._pending[self._next_id] = future
        await self._ws.send(json.dumps({"id": self._next_id, "method": method, "params": params or {}}))
        return await asyncio.wait_for(future, timeout=timeout)

    async def evaluate(self, expression: str, timeout: float = 8.0) -> object:
        result = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            timeout=timeout,
        )
        details = result.get("exceptionDetails")
        if details:
            raise RuntimeError(str(details.get("text") or "页面脚本执行失败"))
        return (result.get("result") or {}).get("value")

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None
        try:
            await self._ws.close()
        except Exception:
            pass


class DouyinCollector:
    def __init__(self, settings: Settings, on_danmaku: Callable[[dict], Awaitable[None]]) -> None:
        self.settings = settings
        self._on_danmaku = on_danmaku
        self.state: dict[str, object] = {
            "room_id": "",
            "url": "",
            "page_state": "idle",
            "error": "",
            "visible": True,
            "started_at": 0.0,
            "received": 0,
        }
        self._browser: subprocess.Popen | None = None
        self._session: CdpSession | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        self._script = (Path(__file__).parent / "collector_script.js").read_text(encoding="utf-8")

    def status(self) -> dict[str, object]:
        state = dict(self.state)
        page_state = str(state.get("page_state") or "idle")
        state["connected"] = page_state in {"connecting", "loading", "live", "login_required", "retrying"}
        state["running"] = self._task is not None and not self._task.done()
        return state

    async def connect(self, url: str, visible: bool = True) -> dict[str, object]:
        async with self._lock:
            await self._teardown()
            self.state.update(
                url="",
                room_id="",
                error="",
                visible=visible,
                page_state="connecting",
                started_at=time.time(),
                received=0,
            )
            try:
                room_url, room_id = await resolve_live_url(url)
                self.state.update(url=room_url, room_id=room_id)
                await self._ensure_browser(visible)
                target = await self._open_target(room_url)
                self._session = await self._attach(target)
                if str(target.get("url") or "") != room_url:
                    await self._session.send("Page.navigate", {"url": room_url})
                await self._install()
            except Exception as exc:
                self.state.update(page_state="error", error=str(exc))
                await self._teardown()
                return self.status()

            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._poll_loop())
            return self.status()

    async def disconnect(self) -> dict[str, object]:
        async with self._lock:
            await self._teardown()
            self.state.update(page_state="idle", error="")
            return self.status()

    # ---- browser ------------------------------------------------------
    async def _debugger_alive(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                response = await client.get(
                    f"http://127.0.0.1:{self.settings.browser_debug_port}/json/version"
                )
            return response.status_code == 200
        except Exception:
            return False

    async def _ensure_browser(self, visible: bool) -> None:
        if await self._debugger_alive():
            return
        path = self.settings.browser_path
        if not path or not Path(path).is_file():
            raise RuntimeError("未找到 Edge/Chrome 浏览器，请检查 config.json 的 browser_path")
        self.settings.profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            path,
            f"--remote-debugging-port={self.settings.browser_debug_port}",
            f"--user-data-dir={self.settings.profile_dir}",
            "--remote-allow-origins=*",
            "--mute-audio",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            f"--window-size={1180 if visible else 640},{800 if visible else 420}",
            "about:blank",
        ]
        self._browser = subprocess.Popen(
            args,
            creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        for _ in range(60):
            await asyncio.sleep(0.5)
            if await self._debugger_alive():
                return
        raise RuntimeError("浏览器调试端口未就绪")

    async def _open_target(self, url: str) -> dict:
        base = f"http://127.0.0.1:{self.settings.browser_debug_port}"
        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            # Chrome takes the target URL as the raw query string.
            response = await client.put(f"{base}/json/new?{url}")
            if response.status_code < 400:
                return response.json()
            listing = await client.get(f"{base}/json/list")
            if listing.status_code >= 400:
                raise RuntimeError(f"无法打开直播间页面（HTTP {response.status_code}）")
            for target in listing.json():
                if target.get("type") == "page":
                    return target
        raise RuntimeError("浏览器没有可用的页面标签")

    async def _attach(self, target: dict) -> CdpSession:
        ws_url = str(target.get("webSocketDebuggerUrl") or "")
        if not ws_url:
            raise RuntimeError("浏览器未返回调试地址")
        websocket = await connect(
            ws_url,
            proxy=None,
            max_size=8 * 1024 * 1024,
            open_timeout=10,
            ping_interval=30,
        )
        session = CdpSession(websocket)
        await session.start()
        session.handlers.append(self._on_cdp_event)
        await session.send("Page.enable")
        await session.send("Runtime.enable")
        await session.send("Page.addScriptToEvaluateOnNewDocument", {"source": self._script})
        await session.send(
            "Fetch.enable",
            {"patterns": [{"urlPattern": "*", "requestStage": "Request", "resourceType": "Document"}]},
        )
        return session

    def _on_cdp_event(self, method: str, params: dict) -> None:
        if method != "Fetch.requestPaused":
            return
        request_id = params.get("requestId")
        if not request_id:
            return
        url = str((params.get("request") or {}).get("url") or "")
        host = urlparse(url).hostname or ""
        allowed = url.startswith("about:") or allowed_host(host)
        asyncio.create_task(self._answer_fetch(str(request_id), allowed))

    async def _answer_fetch(self, request_id: str, allowed: bool) -> None:
        if self._session is None:
            return
        try:
            if allowed:
                await self._session.send("Fetch.continueRequest", {"requestId": request_id})
            else:
                await self._session.send(
                    "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                )
        except Exception:
            pass

    async def _install(self) -> None:
        if self._session is None:
            raise RuntimeError("调试连接未建立")
        # The script is already registered for future documents; this covers the
        # document that is open right now.
        await self._session.evaluate(self._script)

    # ---- polling ------------------------------------------------------
    async def _poll_loop(self) -> None:
        reloads = 0
        while not self._stop.is_set():
            try:
                state = await self._read_page_state()
                if state == "ended":
                    self.state.update(page_state="ended")
                    return
                if state == "retry":
                    if reloads >= MAX_RELOADS:
                        self.state.update(page_state="error", error="直播间页面多次加载失败")
                        return
                    reloads += 1
                    self.state.update(page_state="retrying")
                    if self._session is not None:
                        await self._session.send("Page.reload", {"ignoreCache": True})
                    await asyncio.sleep(2.0)
                    continue
                self.state.update(page_state=state, error="")

                items = await self._evaluate(
                    "window.__soloCloneCollector ? JSON.stringify(window.__soloCloneCollector.drain(40)) : '[]'"
                )
                for item in json.loads(str(items or "[]")):
                    if not isinstance(item, dict):
                        continue
                    self.state["received"] = int(self.state["received"]) + 1
                    await self._on_danmaku(
                        {
                            "platform": "抖音",
                            "room_id": str(self.state.get("room_id") or ""),
                            "viewer": item.get("viewer") or "",
                            "message": item.get("message") or "",
                            "event_type": item.get("event_type") or "comment",
                            "raw": {
                                "adapter": "douyin_page",
                                "gift_name": item.get("gift_name") or "",
                            },
                        }
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.state.update(page_state="error", error=str(exc))
                return
            await asyncio.sleep(POLL_INTERVAL)

    async def _evaluate(self, expression: str) -> object:
        if self._session is None:
            raise RuntimeError("调试连接未建立")
        return await self._session.evaluate(expression)

    async def _read_page_state(self) -> str:
        payload = await self._evaluate(
            "JSON.stringify({text: document.body ? document.body.innerText.slice(0, 4000) : '',"
            " ready: !!window.__soloCloneCollector})"
        )
        data = json.loads(str(payload or "{}"))
        text = str(data.get("text") or "")
        if any(marker in text for marker in ENDED_MARKERS):
            return "ended"
        if any(marker in text for marker in RETRY_MARKERS):
            return "retry"
        if any(marker in text for marker in LOGIN_MARKERS):
            return "login_required"
        if data.get("ready") and any(marker in text for marker in READY_MARKERS):
            return "live"
        return "loading"

    async def _teardown(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        if self._session is not None:
            if self._browser is None:
                try:
                    await self._session.send("Page.close", timeout=3.0)
                except Exception:
                    pass
            await self._session.close()
            self._session = None
        if self._browser is not None:
            if self._browser.poll() is None:
                self._browser.terminate()
            self._browser = None
