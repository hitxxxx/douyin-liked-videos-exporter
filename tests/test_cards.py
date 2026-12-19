"""Synthetic fixtures. No requests to any live site."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from douyin_backup.cards import (
    Catalog,
    Limited,
    details,
    image_url,
    parse_share,
    read_one,
    thumbnail,
)
from douyin_backup.dates import lookup
from douyin_backup.library import Work, boundary, persist


def fake_image():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (900, 600), "#b77382").save(
        buf, "JPEG", exif=b"Exif\x00\x00private"
    )
    return buf.getvalue()


class Metadata(unittest.TestCase):
    def test_id_match(self):
        root = {
            "loaderData": {
                "empty": None,
                "entry": {
                    "videoInfoRes": {
                        "item_list": [
                            {"aweme_id": "11"},
                            {"aweme_id": "12", "desc": "demo"},
                        ]
                    }
                },
            }
        }
        page = ("window._ROUTER_DATA = " + json.dumps(root) + ";</script>").encode()
        self.assertEqual(parse_share(page, "12")["desc"], "demo")
        self.assertIsNone(parse_share(page, "13"))
        self.assertIsNone(parse_share(b"unavailable", "12"))

    def test_hosts(self):
        self.assertTrue(image_url("https://example.douyinpic.com/thumbnail"))
        for url in [
            "http://test.douyinpic.com/a",
            "https://bad.example/x",
            "https://user:pass@test.douyin.com/a",
            "https://test.douyin.com.example.org/a",
            "file:///etc/example",
            "https://img.douyin.com:8123/file",
        ]:
            self.assertFalse(image_url(url))

    def test_keyword(self):
        works = [
            Work("101", False, boundary("2024-03-30")),
            Work("103", True, boundary("2025-03-01")),
        ]
        meta = {"101": {"caption": "周末去看海 #Island", "author": "小贝"}}
        for q in (
            "2024年3月 看海",
            "2024-03-01 至 2024-04-01 海",
            "@小贝",
            "小贝 海",
            "island",
        ):
            self.assertEqual([r["id"] for r in lookup(works, q, meta)["rows"]], ["101"])
        self.assertFalse(lookup(works, "2025年 海", meta)["rows"])
        self.assertEqual(len(lookup(works, "全部", meta)["rows"]), 2)
        with self.assertRaises(ValueError):
            lookup(works, "2024年13月 海", meta)

    def test_note(self):
        raw = {
            "images": [{"url_list": ["https://img.douyinpic.com/one"]}],
            "author": {"nickname": "例子", "secret": "omit"},
            "desc": "春天",
            "video": {
                "duration": 8300,
                "cover": {"url_list": ["https://bad.example/image"]},
            },
        }
        self.assertEqual(
            details(raw, True), ("春天", "例子", 0, ["https://img.douyinpic.com/one"])
        )
        self.assertEqual(details(raw, False)[2], 8)

    def test_thumbnail(self):
        from PIL import Image

        blob = thumbnail(fake_image())
        self.assertNotIn(b"private", blob)
        self.assertEqual(Image.open(io.BytesIO(blob)).size, (300, 200))
        self.assertIsNone(thumbnail(b"invalid"))

    def test_incremental_uses_list_payload(self):
        with patch("douyin_backup.cards.download", return_value=fake_image()) as fetch:
            record = read_one(
                Work("10", False, None),
                ("测试", "作者", 42, ["https://img.douyinpic.com/one"]),
            )
            fetch.assert_called_once_with("https://img.douyinpic.com/one", 5000000)
            self.assertEqual(record[:4], ("10", "测试", "作者", 42))


class Persistence(unittest.IsolatedAsyncioTestCase):
    async def test_resume(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "store.json"
            cache = Catalog(store)
            cache.put(("10", "旧文案", "作者", 12, b"old"))
            cache.put(("10", "", "", 0, None))
            self.assertEqual(cache.metadata()["10"]["caption"], "旧文案")
            rows = [Work(str(i), False, None) for i in (10, 11)]
            with patch(
                "douyin_backup.cards.read_one",
                return_value=("11", "示例", "作者", 0, b"new"),
            ) as fetch:
                await cache.fill(rows, AsyncMock())
                await cache.fill(rows, AsyncMock())
                fetch.assert_called_once_with(rows[1], None)
            self.assertFalse(store.exists())
            self.assertEqual(len(cache.metadata()), 2)

    async def test_limit(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Catalog(Path(d) / "store.json")
            with patch("douyin_backup.cards.read_one", side_effect=Limited):
                stats = await cache.fill([Work("10", False, None)], AsyncMock())
            self.assertTrue(stats["stopped"])
            self.assertEqual(stats["success"], 0)


@unittest.skipUnless(os.getenv("TEST_BROWSER"), "Set TEST_BROWSER to msedge or chrome")
class Interface(unittest.IsolatedAsyncioTestCase):
    async def test_cards_window(self):
        from playwright.async_api import async_playwright

        from douyin_backup.desktop import Session, mount

        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "store.json"
            works = [
                Work(str(n), False, boundary("2024-06-15") + n) for n in range(10, 40)
            ]
            persist(store, {"likes": works, "favorites": []})
            cache = Catalog(store)
            jpeg = thumbnail(fake_image())
            for w in works:
                cache.put((w.id, "海边散步 <b>非标签</b>", "小贝", 99, jpeg))
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    channel=os.environ["TEST_BROWSER"], headless=True
                )
                try:
                    page = await browser.new_page()
                    page.set_default_timeout(5000)
                    session = Session(page, AsyncMock(), SimpleNamespace(store=store))
                    await mount(page, session)
                    await page.click("#cached")
                    await page.wait_for_selector(".type.loaded")
                    self.assertLess(await page.locator(".type.loaded").count(), 20)
                    self.assertEqual(await page.locator(".caption b").count(), 0)
                    self.assertEqual(
                        await page.locator(".duration").first.text_content(), "01:39"
                    )
                    await page.fill("#q", "2024年6月 海边 小贝")
                    await page.press("#q", "Enter")
                    await (
                        page.locator("#range").filter(has_text="2024-06-01").wait_for()
                    )
                    self.assertEqual(await page.locator("#found").inner_text(), "30 条")
                    self.assertTrue(await page.is_disabled("#fill"))
                    self.assertIn(
                        "error",
                        await page.evaluate("localApp('fill',['not-in-results'])"),
                    )
                    self.assertIn(
                        "error",
                        await page.evaluate("localApp('cover','not-in-results')"),
                    )
                    await page.locator(".caption").first.click()
                    await page.wait_for_selector(".caption.expanded")
                    await page.select_option("#coverage", "pending")
                    await page.wait_for_selector(".empty")
                finally:
                    await browser.close()
