"""Command line and validation before writing any exports or the library."""

import argparse
import asyncio
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .cards import Catalog
from .library import (
    CHINA,
    LABELS,
    boundary,
    combine,
    export,
    load,
    persist,
    select,
    write_json,
)
from .sources import browser, replay


def positive(text):
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("必须为正整数")
    return n


def arguments(argv):
    p = argparse.ArgumentParser(
        description="备份自己的抖音喜欢和收藏，按作品发布时间筛选（UTC+8）"
    )
    p.add_argument("--version", action="version", version=__version__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--from-store", action="store_true", help="只读本地记录库")
    source.add_argument("--from-capture", type=Path, metavar="DIR", help="读取单次缓存")
    source.add_argument("--ask-dates", action="store_true", help="交互式离线筛选")
    p.add_argument("--store", type=Path, default=Path("data/store.json"))
    p.add_argument("--save-store", action="store_true", help="把缓存合并到记录库")
    p.add_argument("--start", help="开始日期或时间")
    p.add_argument("--end", help="结束日期或时间（包含）")
    p.add_argument("--formats", default="csv,json,txt")
    p.add_argument("--output-dir", type=Path, help="指定空目录，默认 out 下新建子目录")
    p.add_argument("--skip-favorites", action="store_true", help="只导出喜欢")
    p.add_argument("--expected-likes", type=int, help="校验筛选后的喜欢数量")
    p.add_argument("--expected-favorites", type=int, help="校验筛选后的收藏数量")
    p.add_argument(
        "--timestamp-field", choices=["auto", "create_time"], help="两者均只用发布时间"
    )
    p.add_argument("--no-gui", action="store_true", help="兼容旧命令，默认无保存弹窗")
    online = p.add_argument_group("在线选项")
    online.add_argument(
        "--with-cards", action="store_true", help="从喜欢列表缓存作品文案和缩略图"
    )
    online.add_argument(
        "--profile-dir", type=Path, default=Path("douyin_browser_profile")
    )
    online.add_argument("--channel", choices=["msedge", "chrome"], default="msedge")
    online.add_argument("--headless", action="store_true")
    online.add_argument(
        "--incremental", action="store_true", help="遇到足够多的连续旧作品即停止"
    )
    online.add_argument("--incremental-overlap", type=positive, default=40)
    online.add_argument("--pause-ms", type=positive, default=1200)
    online.add_argument("--max-idle-scrolls", type=positive, default=12)
    online.add_argument("--max-scrolls", type=positive, default=5000)
    online.add_argument("--capture-api-dir", type=Path, help="保存精简分页缓存的父目录")
    args = p.parse_args(argv)
    if args.ask_dates:
        args.start = input("开始日期 YYYY-MM-DD（留空不限）：").strip()
        args.end = input("结束日期 YYYY-MM-DD（留空不限）：").strip()
        args.from_store = True
    if args.save_store and (not args.from_capture or args.start or args.end):
        p.error("--save-store 仅用于未筛选的 --from-capture")
    if (args.from_capture or args.from_store) and (
        args.incremental or args.capture_api_dir or args.with_cards
    ):
        p.error("离线模式不能启用增量或在线缓存")
    if args.skip_favorites and args.expected_favorites is not None:
        p.error("跳过收藏时不能校验收藏数量")
    if any(
        x is not None and x < 0 for x in (args.expected_likes, args.expected_favorites)
    ):
        p.error("预期数量不能小于零")
    args.formats = {item.strip().lower() for item in args.formats.split(",")}
    if args.formats - {"csv", "json", "txt"}:
        p.error("格式仅支持 csv,json,txt")
    return args


def run(args):
    start, stop = boundary(args.start), boundary(args.end, end=True)
    filtered = start is not None or stop is not None
    if start is not None and stop is not None and start >= stop:
        raise ValueError("开始时间晚于结束时间")
    stamp = datetime.now(CHINA).strftime("%Y%m%d-%H%M%S-%f")
    folder = args.output_dir or Path("out") / stamp
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError("输出目录非空，请指定新目录或省略 --output-dir")
    keys = ["likes"] if args.skip_favorites else list(LABELS)
    targets = ["summary.json"] + [f"{k}.{fmt}" for k in keys for fmt in args.formats]
    if args.store.resolve() in {(folder / name).resolve() for name in targets}:
        raise ValueError("记录库路径不能与导出文件相同")

    library = {k: [] for k in LABELS}
    if args.from_store and not args.store.is_file():
        raise ValueError("找不到记录库。请先在线备份，或用 --store 指定旧库路径。")
    if args.from_store or (
        args.store.exists() and (not args.from_capture or args.save_store)
    ):
        library = load(args.store)
    mode = (
        "from_store"
        if args.from_store
        else "from_capture"
        if args.from_capture
        else "browser"
    )
    reasons = {}
    if args.from_store:
        works = library
        reasons = dict.fromkeys(keys, "local")
    else:
        if args.from_capture:
            feeds = replay(args.from_capture, keys)
            reasons = {
                k: "end" if f.ended else "partial" if f.pages else "absent"
                for k, f in feeds.items()
            }
        else:
            cache = args.capture_api_dir / stamp if args.capture_api_dir else None
            if cache:
                print("本次精简缓存目录：", cache)
            args.materials = {} if args.with_cards else None
            feeds, reasons = browser(args, library, keys, cache)
        works = {k: f.ordered() for k, f in feeds.items()}
        if args.incremental:
            for k in keys:
                if reasons[k] in ("overlap", "end"):
                    works[k] = combine(library[k], works[k])

    summary = {
        "mode": mode,
        "incremental": args.incremental,
        "start": args.start,
        "end": args.end,
        "filter_applied": filtered,
        "timezone": "UTC+08:00",
        "stop_reason": reasons,
        "store_updated": False,
        "exported_at": datetime.now(CHINA).isoformat(timespec="seconds"),
    }
    selected = {}
    incomplete = mode == "browser" and any(
        r not in ("overlap", "end") for r in reasons.values()
    )
    for key in keys:
        if reasons[key] == "absent":
            print(f"缓存中未找到{LABELS[key]}，跳过。")
            if getattr(args, "expected_" + key) is not None:
                raise ValueError(f"没有可校验的{LABELS[key]}缓存")
            continue
        missing = sum(w.published is None for w in works[key])
        if filtered and works[key] and missing == len(works[key]):
            print(f"{LABELS[key]}缺少发布时间，已停止筛选。", file=sys.stderr)
            return 3
        selected[key] = list(select(works[key], start, stop))
        total = len(selected[key])
        expected = getattr(args, "expected_" + key)
        if expected is not None and total != expected:
            print(
                f"{LABELS[key]}数量不符，预期 {expected}，实际 {total}。",
                file=sys.stderr,
            )
            return 2
        summary[key] = total
        summary[key + "_complete"] = (
            reasons[key] == "end" if mode != "from_store" else None
        )
        summary[key + "_incremental_stopped"] = reasons[key] == "overlap"
        summary[key + "_missing_time"] = missing
        print(f"{LABELS[key]}：导出 {total} 条，源数据缺少发布时间 {missing} 条。")

    folder.mkdir(parents=True, exist_ok=True)
    for key, rows in selected.items():
        export(folder, key, rows, args.formats)
    print("导出目录：", folder.resolve())
    if not filtered and not incomplete and (mode == "browser" or args.save_store):
        for k in selected:
            library[k] = combine(library[k], works[k])
        if any(works[k] for k in selected):
            persist(args.store, library)
            summary["store_updated"] = True
            print("已合并记录库：", args.store)
            if mode == "browser" and args.materials:
                try:
                    summary["cards"] = asyncio.run(
                        cache_list(args, feeds["likes"].ordered())
                    )
                except (ImportError, OSError, sqlite3.Error):
                    print("已保存链接，附加资料缓存未完成。", file=sys.stderr)
    write_json(folder / "summary.json", summary)
    if incomplete:
        print("列表未确认结束，仅保存本次结果，记录库未更新。", file=sys.stderr)
        return 4
    if "partial" in reasons.values():
        print("缓存未见末页，本次仅重建可见部分。")
    return 0


async def cache_list(args, rows):
    catalog = Catalog(args.store)
    fresh = [w for w in reversed(rows) if w.id in args.materials]
    for w in fresh:
        caption, author, seconds, _ = args.materials[w.id]
        if caption or author:
            catalog.put((w.id, caption, author, seconds, None))

    async def report(text):
        print(text, flush=True)

    return await catalog.fill(fresh, report, args.materials)


def main(argv=None):
    try:
        return run(arguments(argv))
    except (OSError, ValueError, TypeError, OverflowError, EOFError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130
