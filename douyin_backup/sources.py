"""Read legacy captures or observe the signed-in user's list responses."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .cards import details
from .library import LABELS, Feed, Work, write_json


def list_name(path):
    parts = re.split(r"[/_.-]+", path.lower())
    if "favorite" in parts:
        return "likes"
    if "collection" in parts or "listcollection" in parts:
        return "favorites"
    return None


def replay(directory: Path, keys):
    if not directory.is_dir():
        raise ValueError(f"找不到缓存目录：{directory}")
    feeds = {k: Feed() for k in keys}
    for file in sorted(directory.glob("*.json")):
        # Ignore the many unrelated responses saved by older versions.
        key = list_name(file.stem)
        if key in feeds:
            body = json.loads(file.read_text(encoding="utf-8-sig"))
            feeds[key].ingest(body)
    if not any(feed.pages for feed in feeds.values()):
        raise ValueError("未找到列表缓存，请选择包含列表 JSON 的单次运行目录")
    return feeds


def endpoint(url):
    address = urlsplit(url)
    host = address.hostname or ""
    if address.scheme != "https" or not host.endswith(".douyin.com"):
        return None
    if not address.path.startswith("/aweme/v1/web/"):
        return None
    return list_name(address.path)


def snapshot(directory, key, feed, body):
    rows = []
    for obj in body.get("aweme_list") or []:
        w = Work.from_api(obj)
        rows.append(
            {
                "aweme_id": w.id,
                "images": [1] if w.note else [],
                "create_time": w.published,
            }
        )
    label = "favorite" if key == "likes" else "collection"
    write_json(
        directory / f"{feed.pages:07d}_{label}.json",
        {"aweme_list": rows, "has_more": body.get("has_more")},
    )


def scroll(page, feed, args):
    idle = 0
    previous = -1
    for _ in range(args.max_scrolls):
        page.wait_for_timeout(args.pause_ms)
        if feed.ended:
            return "end"
        if args.incremental and feed.overlap >= args.incremental_overlap:
            return "overlap"
        count = len(feed.items)
        idle = idle + 1 if previous == count else 0
        if idle >= args.max_idle_scrolls:
            return "idle"
        if count != previous:
            print(f"\r已读取 {count} 条", end="", flush=True)
        previous = count
        # Wheel over the content area to support a nested scroll container.
        area = page.viewport_size
        page.mouse.move(area["width"] * 0.65, area["height"] * 0.7)
        page.mouse.wheel(0, area["height"] * 1.6)
    return "limit"


def observe(page, key, old, args, cache):
    from playwright.sync_api import Error

    feed = Feed()
    known = {w.id for w in old} if args.incremental else set()
    errors = []

    def receive(response):
        if endpoint(response.url) != key or response.request.method not in (
            "GET",
            "POST",
        ):
            return
        try:
            body = response.json()
            if not isinstance(body, dict) or "aweme_list" not in body:
                return
            feed.ingest(body, known)
            materials = getattr(args, "materials", None)
            if key == "likes" and materials is not None:
                for item in body.get("aweme_list") or []:
                    uid = str(item["aweme_id"])
                    if uid in known:
                        continue
                    try:
                        materials[uid] = details(item, bool(item.get("images")))
                    except (AttributeError, TypeError, ValueError, OverflowError):
                        # Broken optional fields must never break the link backup.
                        continue
            if cache is not None:
                snapshot(cache, key, feed, body)
        except (Error, ValueError, TypeError, OSError, OverflowError):
            # Never include request URLs, account details or response bodies in logs.
            errors.append("无法读取列表响应或保存缓存")

    print(f"\n打开「{LABELS[key]}」")
    page.on("response", receive)
    try:
        page.get_by_role("tab", name=LABELS[key], exact=True).first.click(
            timeout=180_000
        )
        if key == "favorites":
            page.wait_for_timeout(1200)
            videos = page.get_by_role("tab", name="视频", exact=True).first
            if videos.is_visible():
                videos.click()
        reason = scroll(page, feed, args)
    finally:
        page.remove_listener("response", receive)
    print(f"\n{LABELS[key]}：{len(feed.items)} 条，停止原因 {reason}")
    if errors:
        raise ValueError(errors[0])
    return feed, reason


def browser(args, library, keys, cache):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise ValueError(
            "在线模式需要先运行 python -m pip install -r requirements.txt"
        ) from exc

    feeds, reasons = {}, {}
    try:
        with sync_playwright() as pw:
            profile = pw.chromium.launch_persistent_context(
                str(args.profile_dir.resolve()),
                channel=args.channel,
                headless=args.headless,
                viewport={"width": 1366, "height": 850},
            )
            try:
                page = profile.new_page()
                print(
                    "请在浏览器中登录自己的抖音账号并关闭遮挡页面的弹窗。等待登录最多 180 秒。"
                )
                page.goto(
                    "https://www.douyin.com/user/self", wait_until="domcontentloaded"
                )
                for key in keys:
                    feeds[key], reasons[key] = observe(
                        page, key, library[key], args, cache
                    )
            finally:
                profile.close()
    except Error as exc:
        raise ValueError(
            "浏览器操作失败。请检查浏览器安装、登录、弹窗和页面标签，关闭占用配置目录的窗口。"
        ) from exc
    return feeds, reasons
