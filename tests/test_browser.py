"""Opt-in browser test. All page requests are fulfilled by synthetic fixtures."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from douyin_backup.sources import observe, replay

HTML = """
<meta charset="utf-8">
<button role="tab" onclick="fetch('/aweme/v1/web/aweme/favorite/')">喜欢</button>
<button role="tab" onclick="fetch('/aweme/v1/web/aweme/listcollection/', {method:'POST'})">收藏</button>
<script>
window.addEventListener('wheel', () => fetch('/aweme/v1/web/aweme/favorite/?page=2'), {once:true});
</script>
"""


def fixture(route):
    url = route.request.url
    if url.endswith("/user/self"):
        route.fulfill(content_type="text/html; charset=utf-8", body=HTML)
        return
    if "/aweme/" not in url:
        route.abort()
        return
    first = url.endswith("/favorite/")
    ids = [3, 2] if first else [2, 1] if "page=2" in url else [5]
    rows = [{"aweme_id": str(i), "create_time": 1700000000 + i} for i in ids]
    route.fulfill(json={"aweme_list": rows, "has_more": int(first)})


@unittest.skipUnless(os.getenv("TEST_BROWSER"), "Set TEST_BROWSER to msedge or chrome")
class BrowserTest(unittest.TestCase):
    def test_pagination(self):
        from playwright.sync_api import sync_playwright

        args = SimpleNamespace(
            incremental=False,
            max_scrolls=12,
            pause_ms=300,
            max_idle_scrolls=5,
        )
        with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
            browser = pw.chromium.launch(
                channel=os.environ["TEST_BROWSER"], headless=True
            )
            try:
                page = browser.new_page(service_workers="block")
                page.route("**/*", fixture)
                page.goto("https://www.douyin.com/user/self")
                for key, ids in (("likes", ["1", "2", "3"]), ("favorites", ["5"])):
                    feed, reason = observe(page, key, [], args, Path(directory))
                    self.assertEqual(reason, "end")
                    self.assertEqual([w.id for w in feed.ordered()], ids)
                    self.assertEqual(replay(Path(directory), [key])[key], feed)
            finally:
                browser.close()
