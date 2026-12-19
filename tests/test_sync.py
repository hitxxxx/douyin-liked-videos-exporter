"""Offline sync tests. Neither the feed nor images are fetched from the network."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from douyin_backup.cards import Catalog, Limited
from douyin_backup.library import Work, load, persist
from douyin_backup.sync import Paused, Sync, remaining


def page_data(ids, more=1):
    return {
        "status_code": 0,
        "has_more": more,
        "aweme_list": [
            {
                "aweme_id": str(i),
                "create_time": 1700000000 + i,
                "desc": "测试文案",
                "author": {"nickname": "样本"},
            }
            for i in ids
        ],
    }


def synthetic_cover(work, material):
    assert material is not None
    return (work.id, *material[:3], b"local")


class FeedPage:
    url = "https://www.douyin.com/user/self"

    def __init__(self, pages):
        self.viewport_size = {"width": 900, "height": 640}
        self.pages = iter(pages)
        self.goto = AsyncMock()
        self.mouse = AsyncMock()
        self.tab = AsyncMock()
        self.tab.get_attribute.return_value = "true"

    def get_by_role(self, *args, **kwargs):
        return SimpleNamespace(first=self.tab)

    def on(self, event, callback):
        self.callback = callback

    def remove_listener(self, event, callback):
        self.callback = None

    async def wait_for_timeout(self, delay):
        data = next(self.pages, None)
        if data is not None:
            self.callback(
                SimpleNamespace(
                    status=data if isinstance(data, int) else 200,
                    url="https://www.douyin.com/aweme/v1/web/aweme/favorite/",
                    request=SimpleNamespace(method="GET"),
                    json=AsyncMock(return_value=data),
                )
            )


class SyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.root / "store.json"
        self.cache = Catalog(self.store)
        self.args = SimpleNamespace(profile_dir=self.root / "profile", channel="msedge")
        self.old = [Work(str(i), False, 1700000000 + i) for i in range(1, 43)]
        self.saved = [Work("89", False, None)]
        persist(self.store, {"likes": self.old, "favorites": self.saved})
        self.report = AsyncMock()
        self.engine = AsyncMock()
        self.image = patch("douyin_backup.cards.read_one", side_effect=synthetic_cover)
        self.reader = self.image.start()
        self.addCleanup(self.image.stop)

    def sync(self):
        return Sync(self.store, self.report, self.root / "out")

    async def test_new_and_history(self):
        for row in self.old[1:]:
            self.cache.put((row.id, "已缓存", "昵称", 1, b"existing"))
        page = FeedPage([page_data(range(43, 2, -1)), page_data([2, 1], 0)])
        self.engine.launch_persistent_context.return_value.new_page.return_value = page
        sync = self.sync()
        await sync.run(self.engine, self.args)
        self.assertEqual(self.reader.call_count, 2)
        latest = load(self.store)
        self.assertEqual(latest["favorites"], self.saved)
        self.assertEqual(latest["likes"][:-1], self.old)
        self.assertEqual(latest["likes"][-1].id, "43")
        self.assertFalse(sync.marker.exists())
        self.assertEqual(sync.saved, 2)
        self.assertEqual(sync.added, 1)
        self.assertEqual(self.report.call_args.kwargs["progress"], (43, 43))
        self.assertTrue(list((self.root / "out").glob("*/likes.csv")))

    async def test_pause_and_restart(self):
        original = self.store.read_bytes()
        ready = asyncio.Event()

        async def pause(_text, **_kw):
            if self.cache.path.exists() and self.cache.metadata()["42"]["cover"]:
                ready.set()
                await asyncio.Event().wait()

        sync = self.sync()
        sync.report = pause
        self.engine.launch_persistent_context.return_value.new_page.return_value = (
            FeedPage([page_data([42])])
        )
        task = asyncio.create_task(sync.run(self.engine, self.args))
        await asyncio.wait_for(ready.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(sync.marker.exists())
        self.assertEqual(original, self.store.read_bytes())
        self.engine.launch_persistent_context.return_value.close.assert_awaited_once()
        self.engine.launch_persistent_context.return_value.new_page.return_value = (
            FeedPage([page_data([42], 0)])
        )
        await self.sync().run(self.engine, self.args)
        self.reader.assert_called_once()
        self.assertFalse(sync.marker.exists())

    async def test_service_limit(self):
        for code in [401, 403, 429]:
            with self.assertRaises(Paused):
                await self.sync().scan(FeedPage([code]))
        self.reader.assert_not_called()

    async def test_list_restricted_during_progress(self):
        sync = self.sync()
        page = FeedPage([page_data([42], 0)])

        async def restrict(_text, **kwargs):
            if "progress" in kwargs:
                page.callback(
                    SimpleNamespace(
                        status=429,
                        url="https://www.douyin.com/aweme/v1/web/aweme/favorite/",
                        request=SimpleNamespace(method="GET"),
                    )
                )

        sync.report = restrict
        with self.assertRaises(Paused):
            await sync.scan(page)
        self.reader.assert_not_called()

    async def test_cover_limit(self):
        self.reader.side_effect = Limited
        with self.assertRaises(Paused):
            await self.sync().consume(page_data([42]))
        self.assertEqual(self.cache.metadata()["42"]["caption"], "测试文案")

    async def test_stall_and_account_mismatch(self):
        original = self.store.read_bytes()
        with self.assertRaises(Paused):
            await self.sync().scan(FeedPage([]), stalls=2)
        with self.assertRaises(Paused):
            await self.sync().consume(page_data([99], 0))
        self.assertEqual(original, self.store.read_bytes())

    async def test_unchanged_stops_at_overlap(self):
        for work in self.old:
            self.cache.put((work.id, "x", "", 0, b"existing"))
        page = FeedPage([page_data(range(42, 2, -1)), 429])
        sync = self.sync()
        await sync.scan(page)
        self.assertTrue(sync.committed)
        self.reader.assert_not_called()
        page.mouse.wheel.assert_not_awaited()

    async def test_prevent_concurrent_overwrite(self):
        sync = self.sync()
        persist(self.store, {"likes": self.old, "favorites": []})
        with self.assertRaises(Paused):
            await sync.consume(page_data([42], 0))
        self.assertFalse(load(self.store)["favorites"])

    def test_estimate(self):
        self.assertIn("分钟", remaining(125))
        self.assertIn("小时", remaining(4100))


@unittest.skipUnless(os.getenv("TEST_BROWSER"), "Set TEST_BROWSER to msedge or chrome")
class DesktopSync(unittest.IsolatedAsyncioTestCase):
    async def test_ui_confirmation_pause(self):
        from playwright.async_api import async_playwright

        from douyin_backup.desktop import Session, mount

        with tempfile.TemporaryDirectory() as d:
            args = SimpleNamespace(store=Path(d) / "store.json")
            nav = SimpleNamespace(context=None, engine=None, close=AsyncMock())

            async def fake(run, engine, args):
                run.marker.write_text("{}")
                await run.report("模拟同步", progress=(3, 10))
                await asyncio.Event().wait()

            persist(
                args.store, {"likes": [Work("1", False, 1700000000)], "favorites": []}
            )
            fill = AsyncMock(
                return_value={"stopped": False, "done": 1, "success": 1, "images": 1}
            )
            with patch.object(Sync, "run", fake), patch.object(Catalog, "fill", fill):
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(
                        channel=os.environ["TEST_BROWSER"], headless=True
                    )
                    try:
                        page = await browser.new_page()
                        page.set_default_timeout(5000)
                        session = Session(page, nav, args)
                        await mount(page, session)
                        await page.click("#update")
                        self.assertTrue(await page.is_visible("#confirmTask"))
                        self.assertIsNone(session.task)
                        await page.click("#cancelTask")
                        self.assertIsNone(session.task)
                        await page.click("#update")
                        await page.click("#startTask")
                        await (
                            page.locator("#msg").filter(has_text="模拟同步").wait_for()
                        )
                        self.assertEqual(
                            await page.locator("#meter").get_attribute("value"), "3"
                        )
                        await page.click("#stop")
                        await (
                            page.locator("#update")
                            .filter(has_text="继续同步")
                            .wait_for()
                        )
                        self.assertIsNone(session.task)
                        await page.click("#update")
                        self.assertEqual(
                            await page.inner_text("#startTask"), "继续同步"
                        )
                        await page.keyboard.press("Escape")
                        await page.wait_for_selector("#confirmTask", state="hidden")
                        await page.wait_for_timeout(80)
                        self.assertIsNone(session.task)
                        self.assertTrue(await page.is_enabled("#update"))
                        await page.click("#quick button:last-child")
                        await page.click("#fill")
                        self.assertTrue(await page.is_visible("#confirmTask"))
                        self.assertIn("1 条", await page.inner_text("#taskScope"))
                        await page.click("#cancelTask")
                        fill.assert_not_awaited()
                        await page.click("#fill")
                        await page.click("#startTask")
                        await (
                            page.locator("#msg").filter(has_text="本批完成").wait_for()
                        )
                        fill.assert_awaited_once()
                        await session.close()
                    finally:
                        await browser.close()
