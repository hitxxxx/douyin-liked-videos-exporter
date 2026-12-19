"""Synthetic fixtures only. No profile, network, or personal library required."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from douyin_backup.cli import main
from douyin_backup.library import Feed, Work, boundary, combine, load, persist, select
from douyin_backup.sources import endpoint, replay, scroll, snapshot


def item(i):
    return {
        "aweme_id": str(i),
        "images": [] if i % 2 else [1],
        "create_time": 1700000000 + i,
    }


def batch(*ids, more=1):
    return {"aweme_list": [item(i) for i in ids], "has_more": more}


class Logic(unittest.TestCase):
    def test_local_date_includes_last_second(self):
        start = boundary("2024-02-29")
        stop = boundary("2024-02-29", end=True)
        self.assertEqual(stop, boundary("2024-03-01 00:00:00"))
        works = [
            Work(str(i), False, t)
            for i, t in enumerate([None, start - 1, start, stop - 1, stop])
        ]
        rows = list(select(works, start, stop))
        self.assertEqual(
            [r["time"] for r in rows], ["2024-02-29 00:00:00", "2024-02-29 23:59:59"]
        )
        self.assertEqual(rows[0]["order_earliest_to_latest"], 3)

    def test_milliseconds(self):
        w = Work.from_api({"aweme_id": "12", "create_time": "1700000000000"})
        self.assertEqual(w.published, 1700000000)

    def test_order_overlap_and_duplicate(self):
        feed = Feed()
        known = {"1", "2", "3"}
        feed.ingest(batch(5, 3, 4, 2), known)
        self.assertEqual(feed.overlap, 1)
        feed.ingest(batch(2, 1), known)
        self.assertEqual(feed.overlap, 2)
        self.assertEqual([w.id for w in feed.ordered()], ["1", "2", "4", "3", "5"])
        old = [Work.from_api(item(i)) for i in range(1, 4)]
        self.assertEqual([w.id for w in combine(old, feed.ordered())], list("12345"))
        self.assertIn("/note/", feed.items["4"].record()["url"])

    def test_incomplete_response(self):
        with self.assertRaises(ValueError):
            Feed().ingest({"status_code": 1})

    def test_origin_and_path(self):
        route = "/aweme/v1/web/aweme/favorite/"
        self.assertIsNone(endpoint("https://douyin.com.example.org" + route))
        self.assertIsNone(endpoint("https://www.douyin.com/user?favorite=1"))
        self.assertEqual(endpoint("https://www.douyin.com" + route), "likes")
        self.assertEqual(
            endpoint("https://www.douyin.com/aweme/v1/web/aweme/listcollection/"),
            "favorites",
        )

    def test_stop_conditions(self):
        args = Mock(
            incremental=True,
            incremental_overlap=2,
            max_idle_scrolls=2,
            max_scrolls=10,
            pause_ms=1,
        )
        page = Mock(viewport_size={"width": 960, "height": 600})
        feed = Feed()
        feed.ingest(batch(3, 2, 1), {"1", "2"})
        self.assertEqual(scroll(page, feed, args), "overlap")
        page.mouse.wheel.assert_not_called()
        args.incremental = False
        with redirect_stdout(io.StringIO()):
            self.assertEqual(scroll(page, feed, args), "idle")
        feed.ended = True
        self.assertEqual(scroll(page, feed, args), "end")


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.root / "store.json"
        self.out = self.root / "out"
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.old = {
            "likes": [Work.from_api(item(1))],
            "favorites": [Work.from_api(item(2))],
        }
        persist(self.store, self.old)

    def invoke(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main(
                [
                    "--store",
                    str(self.store),
                    "--output-dir",
                    str(self.out),
                    *map(str, args),
                ]
            )

    def test_private_data_not_in_snapshot(self):
        body = batch(4, 1, more=0)
        body["aweme_list"][0]["author"] = {"name": "redacted-example"}
        body["aweme_list"][0]["images"] = ["private-image-url"]
        feed = Feed()
        feed.ingest(body)
        snapshot(self.cache, "likes", feed, body)
        saved = next(self.cache.glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("redacted-example", saved)
        self.assertNotIn("private-image-url", saved)
        self.assertEqual(replay(self.cache, ["likes"])["likes"], feed)

    def test_partial_merge_keeps_both_lists(self):
        (self.cache / "0001_aweme_favorite_.json").write_text(json.dumps(batch(3)))
        (self.cache / "unrelated.json").write_text("not a response")
        self.assertEqual(self.invoke("--from-capture", self.cache, "--save-store"), 0)
        db = load(self.store)
        self.assertEqual(db["favorites"], self.old["favorites"])
        self.assertEqual([w.id for w in db["likes"]], ["1", "3"])
        self.assertFalse(
            json.loads((self.out / "summary.json").read_text())["likes_complete"]
        )

    def test_validation_before_write(self):
        (self.cache / "0001_favorite.json").write_text(json.dumps(batch(4)))
        original = self.store.read_bytes()
        self.assertEqual(
            self.invoke(
                "--from-capture", self.cache, "--save-store", "--expected-likes", 5
            ),
            2,
        )
        self.assertEqual(self.store.read_bytes(), original)
        self.assertFalse(self.out.exists())

    def test_corrupt_library_is_preserved(self):
        self.store.write_text("{")
        self.assertEqual(self.invoke("--from-store"), 1)
        self.assertEqual(self.store.read_text(), "{")

    def test_no_overwrite(self):
        self.assertEqual(
            self.invoke("--from-store", "--skip-favorites", "--formats", "csv"), 0
        )
        self.assertFalse((self.out / "favorites.csv").exists())
        self.assertTrue(
            (self.out / "likes.csv").read_bytes().startswith(b"\xef\xbb\xbf")
        )
        self.assertEqual(self.invoke("--from-store"), 1)

    def test_dates_and_missing_time(self):
        self.assertEqual(
            self.invoke("--from-store", "--start", "2024-03-02", "--end", "2024-03-01"),
            1,
        )
        self.old["likes"] = [Work("1", False, None)]
        persist(self.store, self.old)
        self.assertEqual(self.invoke("--from-store", "--end", "2024-01-01"), 3)
        self.assertFalse(self.out.exists())

    def test_atomic_write_failure(self):
        with (
            patch.object(Path, "replace", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            persist(self.store, {"likes": [], "favorites": []})
        self.assertEqual(load(self.store), self.old)

    @patch("douyin_backup.cli.browser")
    def test_stalled_browser_does_not_update_library(self, browser):
        feed = Feed()
        feed.ingest(batch(5))
        browser.return_value = ({"likes": feed}, {"likes": "idle"})
        self.assertEqual(self.invoke("--skip-favorites", "--incremental"), 4)
        self.assertEqual(load(self.store), self.old)

    @patch("douyin_backup.cli.browser")
    def test_incremental_preserves_other_list(self, browser):
        feed = Feed()
        feed.ingest(batch(5, 1), {"1"})
        browser.return_value = ({"likes": feed}, {"likes": "overlap"})
        self.assertEqual(self.invoke("--skip-favorites", "--incremental"), 0)
        db = load(self.store)
        self.assertEqual([w.id for w in db["likes"]], ["1", "5"])
        self.assertEqual(db["favorites"], self.old["favorites"])
