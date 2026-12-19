"""User-initiated Likes sync. Never persist raw pages or temporary image URLs."""

import asyncio
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error

from .cards import Catalog, details
from .library import CHINA, Feed, combine, export, load, persist, select, write_json
from .locate import HOME
from .sources import endpoint


class Paused(Exception):
    """Only use local, non-sensitive status messages."""


def remaining(seconds):
    if seconds < 60:
        return "预计不到 1 分钟"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"预计还需 {minutes} 分钟"
    return f"预计还需 {minutes // 60} 小时 {minutes % 60} 分钟"


class Sync:
    def __init__(self, store, report, output=Path("out")):
        self.store = store
        self.output = output
        self.report = report
        self.catalog = Catalog(store)
        self.marker = store.with_suffix(".sync.json")
        self.library = load(store) if store.exists() else {"likes": [], "favorites": []}
        self.known = {w.id for w in self.library["likes"]}
        self.cached = {k for k, v in self.catalog.metadata().items() if v["cover"]}
        self.pending = self.known - self.cached
        self.feed = Feed()
        self.committed = False
        self.added = self.saved = self.failed = 0
        self.started = None
        self.errors = 0
        self.blocked = False

    def check_access(self):
        if self.blocked:
            raise Paused("列表访问受限，请稍后手动继续。")

    async def status(self, note=""):
        count = len(self.feed.items)
        total = len(self.known | self.feed.items.keys())
        have = total - len(self.pending)
        phase = "补齐历史资料" if self.committed else "检查新增点赞"
        eta = "正在估算用时"
        if self.started is not None and self.saved >= 3 and self.known:
            eta = remaining(
                (time.monotonic() - self.started) * len(self.pending) / self.saved
            )
        if not self.pending:
            eta = "正在核对列表"
        await self.report(
            f"{phase} · 已读取 {count:,} 条 · 已有封面 {have:,}/{total:,} · {eta}"
            + (f" · {note}" if note else ""),
            progress=(have, total),
        )

    def commit(self):
        # Another export may have updated the file while the browser was open.
        latest = (
            load(self.store) if self.store.exists() else {"likes": [], "favorites": []}
        )
        if latest != self.library:
            raise Paused("记录库已被其他任务修改，未覆盖。请稍后重新同步。")
        ordered = self.feed.ordered()
        if self.known and ordered and not self.known.intersection(self.feed.items):
            raise Paused("与本地记录没有重合，请核对登录账号。")
        merged = combine(latest["likes"], ordered)
        if ordered:
            latest["likes"] = merged
            persist(self.store, latest)
            self.library = latest
        self.added = len(merged) - len(self.known)
        self.committed = True

    async def consume(self, body):
        self.check_access()
        if not isinstance(body, dict) or body.get("status_code", 0) != 0:
            raise Paused("列表响应异常，请在抖音中确认登录状态。")
        if self.started is None:
            self.started = time.monotonic()
        self.feed.ingest(body, self.known)
        if not self.committed and (self.feed.ended or self.feed.overlap >= 40):
            self.commit()
        materials = {}
        for item in body.get("aweme_list") or []:
            key = str(item["aweme_id"])
            if key in self.cached or key in materials:
                continue
            self.pending.add(key)
            work = self.feed.items[key]
            try:
                material = details(item, work.note)
            except (ValueError, TypeError, AttributeError, OverflowError):
                continue
            materials[key] = material
            desc, author, seconds, _ = material
            if desc or author:
                self.catalog.put((key, desc, author, seconds, None))
        await self.status()

        async def saved(key, ok):
            self.check_access()
            if ok:
                self.pending.discard(key)
                self.cached.add(key)
                self.saved += 1
                self.errors = 0
            else:
                self.errors += 1
                self.failed += 1
            await self.status()
            if self.errors >= 5:
                raise Paused("连续 5 张封面未能获取，请稍后继续。")

        async def silent(_):
            pass

        if materials:
            self.check_access()
            rows = [self.feed.items[key] for key in materials]
            result = await self.catalog.fill(rows, silent, materials, on_saved=saved)
            if result["stopped"]:
                raise Paused("图片服务受限或连续失败，请稍后继续。")

    async def scan(self, page, *, delay=1200, limit=5000, stalls=24):
        incoming = asyncio.Queue()

        def received(response):
            if endpoint(response.url) != "likes" or response.request.method not in (
                "GET",
                "POST",
            ):
                return
            if response.status in (401, 403, 429):
                self.blocked = True
            else:
                incoming.put_nowait(response)

        await self.report("请在专用浏览器中确认账号并登录，关闭遮挡列表的弹窗。")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        page.on("response", received)
        try:
            tab = page.get_by_role("tab", name="喜欢", exact=True).first
            await tab.click(timeout=180000)
            idle = 0
            for _ in range(limit):
                await page.wait_for_timeout(delay)
                self.check_access()
                current = urlsplit(page.url)
                if current.hostname != "www.douyin.com" or not current.path.startswith(
                    "/user/"
                ):
                    raise Paused("已离开抖音个人页。")
                if await tab.get_attribute("aria-selected", timeout=3000) == "false":
                    raise Paused("已切换到其他标签。")
                before = len(self.feed.items)
                while not incoming.empty():
                    self.check_access()
                    response = incoming.get_nowait()
                    await self.consume(await response.json())
                    self.check_access()
                    if self.feed.ended or (self.committed and not self.pending):
                        # A full pass can also recover old items below the overlap.
                        if len(self.feed.items.keys() - self.known) > self.added:
                            self.commit()
                        return
                idle = 0 if len(self.feed.items) > before else idle + 1
                if idle >= stalls:
                    raise Paused("列表加载停滞，请检查网络或弹窗。")
                if not self.feed.pages:
                    continue
                area = page.viewport_size
                await page.mouse.move(area["width"] * 0.65, area["height"] * 0.7)
                await page.mouse.wheel(0, area["height"] * 1.6)
        finally:
            page.remove_listener("response", received)
        raise Paused("已达到本次滚动上限。")

    def finish(self):
        records = list(select(self.library["likes"], None, None))
        directory = self.output / datetime.now(CHINA).strftime("%Y%m%d-%H%M%S-%f")
        directory.mkdir(parents=True)
        export(directory, "likes", records, {"csv", "txt", "json"})
        write_json(
            directory / "summary.json",
            {
                "mode": "sync",
                "likes": len(records),
                "likes_complete": self.feed.ended,
                "added": self.added,
                "new_covers": self.saved,
                "missing_covers": len(self.pending),
            },
        )
        self.marker.unlink(missing_ok=True)
        return f"同步结束 · 新增 {self.added} 条喜欢，补充 {self.saved} 张封面。" + (
            f"还有 {len(self.pending)} 条未取得封面，可筛选后单独补充。"
            if self.pending
            else "封面已齐。"
        )

    async def run(self, engine, args):
        write_json(self.marker, {"paused": True})
        context = await engine.launch_persistent_context(
            str(args.profile_dir.resolve()),
            channel=args.channel,
            headless=False,
            viewport={"width": 1366, "height": 850},
        )
        try:
            page = await context.new_page()
            await self.scan(page)
            return self.finish()
        finally:
            with suppress(Error):
                await context.close()
