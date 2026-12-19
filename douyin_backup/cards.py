"""Private, per-store metadata. No cookies, full pages or image URLs on disk."""

import asyncio
import base64
import io
import json
import re
import sqlite3
import time
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AGENT = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
)
BATCH = 120
SCHEMA = """CREATE TABLE IF NOT EXISTS cards (
  uid TEXT PRIMARY KEY, caption TEXT NOT NULL, author TEXT NOT NULL,
  seconds INTEGER NOT NULL, image BLOB
)"""


class Limited(Exception):
    """Do not continue after an explicit service limit."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def image_url(url):
    if not isinstance(url, str):
        return False
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        return (
            u.scheme == "https"
            and u.username is None
            and u.port in (443, None)
            and re.fullmatch(r"[a-z0-9.-]+", host) is not None
            and host.endswith((".douyinpic.com", ".douyin.com"))
        )
    except ValueError:
        return False


def download(url, limit):
    req = Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
    with build_opener(NoRedirect).open(req, timeout=12) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Response too large")
        return data


def parse_share(raw, uid):
    page = raw.decode("utf8", "replace")
    start = re.search(r"window\._ROUTER_DATA\s*=\s*", page)
    if not start:
        return None
    state = json.JSONDecoder().raw_decode(page, start.end())[0]
    for entry in state.get("loaderData", {}).values():
        if not isinstance(entry, dict):
            continue
        for name in ("videoInfoRes", "noteInfoRes"):
            for item in (entry.get(name) or {}).get("item_list") or []:
                if str(item.get("aweme_id")) == uid:
                    return item
    return None


def details(item, note):
    video = item.get("video") or {}
    author = item.get("author") or {}
    desc = str(item.get("desc") or item.get("item_title") or "").strip()[:4000]
    nickname = str(author.get("nickname") or "").strip()[:128]
    duration = int(video.get("duration") or item.get("duration") or 0)
    seconds = max(1, round(duration / 1000)) if not note and duration > 0 else 0
    covers = [video.get(k) for k in ("cover", "origin_cover", "dynamic_cover")]
    if note and item.get("images"):
        covers.insert(0, item["images"][0])
    urls = []
    for source in covers:
        if isinstance(source, dict):
            for url in source.get("url_list") or []:
                if image_url(url) and url not in urls:
                    urls.append(url)
    return desc, nickname, seconds, urls


def thumbnail(data):
    from PIL import Image

    try:
        with Image.open(
            io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "AVIF")
        ) as img:
            if img.width * img.height > 20_000_000:
                return None
            img.thumbnail((300, 360))
            small = img.convert("RGB")
            small.info.clear()
            buf = io.BytesIO()
            small.save(buf, format="JPEG", quality=81, optimize=True)
            return buf.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError, KeyError):
        return None


def read_one(work, material=None):
    uid = work.id
    if not re.fullmatch(r"[0-9]{1,24}", uid):
        raise ValueError("Invalid work id")
    if material is None:
        kind = "note" if work.note else "video"
        url = f"https://www.iesdouyin.com/share/{kind}/{uid}/"
        try:
            page = download(url, 3_000_000)
        except HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise Limited from exc
            raise
        item = parse_share(page, uid)
        if item is None:
            return None
        material = details(item, work.note)
    desc, author, seconds, urls = material
    image = None
    for url in urls[:2]:
        if not image_url(url):
            continue
        try:
            image = thumbnail(download(url, 5_000_000))
            if image:
                break
        except HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise Limited from exc
        except (HTTPException, OSError, ValueError):
            continue
    if not (desc or author or image):
        return None
    return (uid, desc, author, seconds, image)


class Catalog:
    def __init__(self, store):
        self.path = Path(store).with_suffix(".cards.sqlite3")

    def metadata(self):
        if not self.path.is_file():
            return {}
        with closing(sqlite3.connect(self.path)) as db:
            query = "SELECT uid,caption,author,seconds,image IS NOT NULL FROM cards"
            return {
                key: {
                    "caption": caption,
                    "author": author,
                    "seconds": seconds,
                    "cover": bool(cover),
                }
                for key, caption, author, seconds, cover in db.execute(query)
            }

    def image(self, uid):
        if not self.path.is_file():
            return ""
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT image FROM cards WHERE uid=?", (uid,)).fetchone()
        if not row or not row[0]:
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(row[0]).decode("ascii")

    def put(self, record):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(SCHEMA)
            db.execute(
                """INSERT INTO cards VALUES(?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET
             caption=coalesce(nullif(excluded.caption,''),cards.caption),
             author=coalesce(nullif(excluded.author,''),cards.author),
             seconds=max(excluded.seconds,cards.seconds),
             image=coalesce(excluded.image,cards.image)""",
                record,
            )

    async def fill(self, works, report, materials=None, *, on_saved=None):
        existing = self.metadata() if on_saved is None else {}
        pending = [w for w in works if not existing.get(w.id, {}).get("cover")]
        if on_saved is None:
            pending = pending[:BATCH]
        done = success = images = failures = 0
        total = len(pending)
        stop = False
        lock = asyncio.Lock()
        next_request = 0.0
        queue = iter(pending)

        async def worker():
            nonlocal done, success, images, failures, stop, next_request
            for work in queue:
                async with lock:
                    await asyncio.sleep(max(0, next_request - time.monotonic()))
                    if stop:
                        return
                    next_request = time.monotonic() + 1.4
                try:
                    record = await asyncio.to_thread(
                        read_one, work, (materials or {}).get(work.id)
                    )
                except Limited:
                    stop = True
                    record = None
                except (
                    ValueError,
                    TypeError,
                    AttributeError,
                    KeyError,
                    IndexError,
                    OSError,
                    HTTPException,
                    OverflowError,
                ):
                    record = None
                if record:
                    self.put(record)
                    success += 1
                    images += int(bool(record[-1]))
                ok = bool(record and record[-1])
                failures = 0 if ok else failures + 1
                done += 1
                if failures >= 5:
                    stop = True
                if on_saved:
                    await on_saved(work.id, ok)
                await report(
                    f"正在补充 {done}/{total} · 已获取 {success} 条资料、{images} 张封面"
                )
                if stop:
                    return

        tasks = [asyncio.create_task(worker()) for _ in range(2)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return {
            "total": total,
            "done": done,
            "success": success,
            "images": images,
            "stopped": stop,
        }
