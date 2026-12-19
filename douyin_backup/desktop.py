"""An isolated, local Edge window. No HTTP server or public API."""

import asyncio
import subprocess
import sys
import webbrowser
from contextlib import suppress
from pathlib import Path

from playwright.async_api import Error, async_playwright

from .dates import search
from .library import load
from .locate import MESSAGES, Navigator

UI = Path(__file__).parent / "ui"
INDEX = (UI / "index.html").resolve().as_uri()
FILES = {
    (UI / name).resolve().as_uri() for name in ("index.html", "app.js", "style.css")
}


class Session:
    def __init__(self, page, navigator, args):
        self.page = page
        self.nav = navigator
        self.args = args
        self.works = []
        self.allowed = {}
        self.task = None
        self.kind = ""

    def read(self):
        self.works = load(self.args.store)["likes"] if self.args.store.exists() else []
        self.allowed = {w.id: w.record()["url"] for w in self.works}
        return {
            "count": len(self.works),
            "missing": sum(w.published is None for w in self.works),
        }

    async def report(self, text, done=False):
        if not self.page.is_closed() and self.page.url == INDEX:
            await self.page.evaluate(
                "info => window.showStatus(info)", {"text": text, "done": done}
            )

    async def update(self):
        script = UI.parents[1] / "douyin_export_enhanced.py"
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-X",
            "utf8",
            "-u",
            str(script),
            "--store",
            str(self.args.store),
            "--profile-dir",
            str(self.args.profile_dir),
            "--channel",
            self.args.channel,
            "--incremental",
            "--skip-favorites",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            code = await process.wait()
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                await process.wait()
        if code == 4:
            return "未确认列表结束，本次结果保存在 out，记录库未更新。"
        if code:
            return "更新失败，请检查登录、弹窗或浏览器配置是否被占用。"
        old = len(self.works)
        current = self.read()["count"]
        return f"更新完成 · 共 {current:,} 条，本次新增 {current - old} 条。"

    async def job(self, action, uid):
        try:
            if action == "update":
                message = await self.update()
            else:
                status = await self.nav.locate(uid, self.report)
                message = MESSAGES[status]
        except asyncio.CancelledError:
            message = "已停止。可继续搜索或直接打开作品。"
        except (Error, OSError, ValueError, TypeError, OverflowError):
            message = "未完成。请检查浏览器、登录状态或页面变化，也可直接打开作品。"
        finally:
            self.task = None
            self.kind = ""
        with suppress(Error):
            await self.report(message, True)

    async def call(self, source, action, value=""):
        if source["frame"] != self.page.main_frame or self.page.url != INDEX:
            return {"error": "无效窗口"}
        if not isinstance(value, str) or len(value) > 100:
            return {"error": "输入过长"}
        try:
            if action == "init":
                return self.read()
            if action == "query":
                try:
                    return search(self.works, value)
                except ValueError as exc:
                    return {"error": str(exc)}
            if action == "cancel":
                if self.task and self.kind == "locate":
                    self.task.cancel()
                return {}
            if action in ("open", "locate") and value not in self.allowed:
                return {"error": "作品不在当前记录库中"}
            if action == "open":
                if not await asyncio.to_thread(
                    webbrowser.open_new_tab, self.allowed[value]
                ):
                    return {"error": "未能打开浏览器，请复制链接。"}
                return {}
            if action not in ("locate", "update"):
                return {"error": "未知操作"}
            if self.task is not None:
                return {"error": "请先等待当前任务结束。"}
            if action == "update" and self.nav.context:
                return {"error": "请先关闭定位用的抖音窗口，再更新记录。"}
            self.kind = action
            self.task = asyncio.create_task(self.job(action, value))
            return {}
        except (OSError, TypeError, ValueError, OverflowError):
            return {"error": "无法读取本地记录库。请检查文件，原库不会被覆盖。"}

    async def close(self):
        if self.task:
            task = self.task
            task.cancel()
            with suppress(asyncio.CancelledError, Error):
                await task
        with suppress(Error):
            await self.nav.close()


async def mount(page, session):
    async def only_local(route):
        if route.request.url in FILES:
            await route.continue_()
        else:
            await route.abort()

    await page.context.route("**/*", only_local)
    await page.expose_binding("localApp", session.call)
    await page.goto(INDEX)


async def launch(args):
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            "",
            channel=args.channel,
            headless=False,
            no_viewport=True,
            service_workers="block",
            args=[
                "--app=about:blank",
                "--window-size=1130,800",
                "--disable-background-networking",
            ],
            ignore_default_args=["--enable-automation"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        session = Session(page, Navigator(pw, args.profile_dir, args.channel), args)
        closed = asyncio.Event()
        page.on("close", lambda *_: closed.set())
        context.on("close", lambda *_: closed.set())
        try:
            await mount(page, session)
            await page.bring_to_front()
            await closed.wait()
        finally:
            await session.close()
            with suppress(Error):
                await context.close()
