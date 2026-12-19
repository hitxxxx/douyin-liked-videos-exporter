"""All browser tests use synthetic data in isolated browser contexts."""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from douyin_backup.dates import interval, search
from douyin_backup.library import Work, boundary, persist


class Dates(unittest.TestCase):
    def test_range(self):
        expected = (date(2024, 1, 1), date(2024, 2, 29))
        for q in (
            "2024年1月到2024年2月29日",
            "2024年1月至2月",
            "2024-01-01 - 2024-02-29",
            "2024/1 ~ 2024/2",
        ):
            self.assertEqual(interval(q), expected)

    def test_relative(self):
        today = date(2025, 1, 1)
        self.assertEqual(interval("近7天", today), (date(2024, 12, 26), today))
        self.assertEqual(
            interval("去年", today), (date(2024, 1, 1), date(2024, 12, 31))
        )
        self.assertEqual(
            interval("2024年5月3日到8日"), (date(2024, 5, 3), date(2024, 5, 8))
        )

    def test_errors(self):
        for query in ("2023-02-29", "2025至2024", "一段日期", "2024-13", "2024到"):
            with self.assertRaises(ValueError):
                interval(query)

    def test_exact_time_and_order(self):
        t = boundary("2024-04-01")
        works = [
            Work(str(i), False, time)
            for i, time in enumerate([t, t + 86399, None, t + 86400])
        ]
        self.assertEqual(
            [r["id"] for r in search(works, "2024-04-01")["rows"]], ["1", "0"]
        )
        self.assertEqual(len(search(works, "全部")["rows"]), 4)


FIXTURE = """
<meta charset="utf-8">
<button role=tab aria-selected=true aria-controls=panel>喜欢 99</button>
<div role=tabpanel id=panel><div data-e2e="user-like-list" style="overflow:auto;height:245px">
<ul style="margin:0"></ul></div></div>
<footer><a href="/video/888">Unrelated</a></footer>
<script>
const list=document.querySelector('ul');
const add=(a,b)=>{for(let i=a;i<b;i++)list.insertAdjacentHTML('beforeend',
  '<li><a style="display:block;height:86px" href="/video/'+i+'?ref=sample">'+i+'</a></li>')};
setTimeout(()=>add(10,20),120);
list.parentNode.addEventListener('scroll',()=>{
  if(list.children.length===10 && list.parentNode.scrollTop>340) add(20,36);
});
</script>"""


@unittest.skipUnless(os.getenv("TEST_BROWSER"), "Set TEST_BROWSER to msedge or chrome")
class GUI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        self.addAsyncCleanup(pw.stop)
        self.browser = await pw.chromium.launch(
            channel=os.environ["TEST_BROWSER"], headless=True
        )
        self.addAsyncCleanup(self.browser.close)

    async def test_location(self):
        from douyin_backup.locate import HOME, find_card

        page = await self.browser.new_page()
        await page.route(
            "**/*",
            lambda route: route.fulfill(
                body=FIXTURE, content_type="text/html; charset=utf-8"
            ),
        )
        await page.goto(HOME)

        async def locate(target):
            return await find_card(
                page, target, AsyncMock(), delay=0.045, limit=40, stalls=4
            )

        self.assertEqual(await locate("32"), "found")
        self.assertTrue(
            await page.locator("li")
            .filter(has_text="32")
            .evaluate("x=>x.style.outline.includes('solid')")
        )
        self.assertEqual(await locate("888"), "stalled")
        await page.evaluate(
            "document.body.insertAdjacentHTML('beforeend','<div style=\"position:fixed;inset:0;background:white\"></div>')"
        )
        self.assertEqual(await locate("32"), "covered")

    async def test_search_window(self):
        from douyin_backup.desktop import Session, mount

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name) / "store.json"
        works = [
            Work(str(100 + i), i == 1, boundary("2024-04-01") + i) for i in range(25)
        ]
        persist(store, {"likes": works, "favorites": []})
        page = await self.browser.new_page(viewport={"width": 1120, "height": 760})
        page.set_default_timeout(4500)
        nav = AsyncMock()
        nav.locate.return_value = "found"
        session = Session(page, nav, SimpleNamespace(store=store))
        await mount(page, session)
        await page.locator("#count").filter(has_text="25").wait_for()
        await page.fill("#q", "2024年4月")
        await page.press("#q", "Enter")
        await page.wait_for_selector("article")
        self.assertEqual(await page.locator("article").count(), 20)
        await page.locator(".url").first.click()
        await page.locator("#msg").filter(has_text="已定位").wait_for()
        self.assertEqual(nav.locate.call_args.args[0], "124")
        await page.click("#forwardOne")
        self.assertEqual(await page.locator(".active").get_attribute("data-id"), "123")
        await page.click("#next")
        self.assertEqual(await page.locator("article").count(), 5)
        await page.select_option("#kind", "note")
        self.assertEqual(await page.locator("article").count(), 1)
        await page.set_viewport_size({"width": 390, "height": 760})
        self.assertTrue(await page.evaluate("document.body.scrollWidth<=innerWidth"))
        await page.click("#dates")
        await page.fill("#from", "2024-02-01")
        await page.fill("#to", "2024-02-02")
        await page.click("#choose .primary")
        await page.wait_for_selector(".empty")
        self.assertIn("error", await page.evaluate("localApp('open','different')"))
