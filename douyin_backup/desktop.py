"""An isolated, local Edge window. No HTTP server or public API."""

import asyncio
import sqlite3
import webbrowser
from contextlib import suppress
from pathlib import Path

from playwright.async_api import Error, async_playwright

from .cards import BATCH, Catalog
from .dates import lookup
from .library import load
from .locate import MESSAGES, Navigator
from .sync import Paused, Sync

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
        self.catalog = Catalog(args.store)
        self.metadata = {}
        self.visible_ids = set()
        self.task = None
        self.kind = ""

    def read(self):
        self.works = load(self.args.store)["likes"] if self.args.store.exists() else []
        self.allowed = {w.id: w.record()["url"] for w in self.works}
        self.metadata = {
            key: info
            for key, info in self.catalog.metadata().items()
            if key in self.allowed
        }
        return {
            "count": len(self.works),
            "paused": self.args.store.with_suffix(".sync.json").exists(),
            "cached": len(self.metadata),
            "covers": sum(m["cover"] for m in self.metadata.values()),
            "missing": sum(w.published is None for w in self.works),
        }

    async def report(self, text, done=False, progress=None):
        if not self.page.is_closed() and self.page.url == INDEX:
            await self.page.evaluate(
                "info => window.showStatus(info)",
                {"text": text, "done": done, "progress": progress},
            )

    async def job(self, action, uid):
        message = "任务未完成，可重试。"
        try:
            if action == "sync":
                message = await Sync(self.args.store, self.report).run(
                    self.nav.engine, self.args
                )
            elif action == "fill":
                index = {work.id: work for work in self.works}
                stats = await self.catalog.fill(
                    [index[key] for key in uid], self.report
                )
                self.read()
                prefix = (
                    "服务受限或连续失败，已暂停" if stats["stopped"] else "本批完成"
                )
                message = f"{prefix} · 处理 {stats['done']} 条，获取 {stats['success']} 条资料、{stats['images']} 张封面。"
            else:
                status = await self.nav.locate(uid, self.report)
                message = MESSAGES[status]
        except asyncio.CancelledError:
            message = (
                "已停止，已保存的资料会保留。"
                if action in ("fill", "sync")
                else "已停止。可继续搜索或直接打开作品。"
            )
        except Paused as exc:
            message = f"同步已暂停。{exc} 已保存的内容会保留。"
        except ImportError:
            message = "请先安装 Pillow 后再补充资料。"
        except (Error, OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
            message = "未完成。请检查浏览器、登录状态或页面变化，也可直接打开作品。"
        finally:
            self.task = None
            self.kind = ""
        with suppress(Error):
            await self.report(message, True)

    async def call(self, source, action, value=""):
        if source["frame"] != self.page.main_frame or self.page.url != INDEX:
            return {"error": "无效窗口"}
        if action == "fill":
            if (
                not isinstance(value, list)
                or not 1 <= len(value) <= BATCH
                or any(
                    not isinstance(key, str)
                    or key not in self.visible_ids
                    or key not in self.allowed
                    for key in value
                )
                or len(set(value)) != len(value)
            ):
                return {"error": "请重新搜索后再补充当前结果。"}
        elif not isinstance(value, str) or len(value) > 100:
            return {"error": "输入过长"}
        try:
            if action == "init":
                return self.read()
            if action == "query":
                try:
                    result = lookup(self.works, value, self.metadata)
                    self.visible_ids = {row["id"] for row in result["rows"]}
                    return result
                except ValueError as exc:
                    return {"error": str(exc)}
            if action == "cover":
                if value not in self.visible_ids or value not in self.allowed:
                    return {"error": "未知作品"}
                return {"src": self.catalog.image(value)}
            if action == "cancel":
                if self.task and self.kind in ("locate", "fill", "sync"):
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
            if action not in ("locate", "sync", "fill"):
                return {"error": "未知操作"}
            if self.task is not None:
                return {"error": "请先等待当前任务结束。"}
            if action == "sync" and self.nav.context:
                return {"error": "请先关闭定位用的抖音窗口，再同步记录。"}
            self.kind = action
            self.task = asyncio.create_task(self.job(action, value))
            return {}
        except (OSError, TypeError, ValueError, OverflowError, sqlite3.Error):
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
