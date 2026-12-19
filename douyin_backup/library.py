"""Local data model. Stored lists are oldest first, API pages newest first."""

import csv
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

CHINA = timezone(timedelta(hours=8))
LABELS = {"likes": "喜欢", "favorites": "收藏"}
COLUMNS = ("order_earliest_to_latest", "time", "time_field", "time_kind", "url")
LINK = re.compile(r"https://www\.douyin\.com/(video|note)/([0-9]+)")


def boundary(value: str | None, *, end=False):
    """Dates include the whole day. Internally use a half-open interval."""
    if not value:
        return None
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9]{2}:[0-9]{2}(:[0-9]{2})?)?", value
    ):
        raise ValueError("日期示例：2025-03-01 或 2025-03-01 15:30:00")
    moment = datetime.fromisoformat(value).replace(tzinfo=CHINA)
    if end:
        moment += timedelta(seconds=86400 if len(value) == 10 else 1)
    return int(moment.timestamp())


def timestamp(raw):
    if raw is None or raw == "":
        return None
    number = float(raw)
    if number >= 10**12:
        number /= 1000
    if not 0 < number < 253402272000:
        raise ValueError("发布时间超出范围")
    return int(number)


@dataclass(frozen=True)
class Work:
    id: str
    note: bool
    published: int | None

    @classmethod
    def from_api(cls, obj):
        if not isinstance(obj, dict) or not re.fullmatch(
            "[0-9]+", str(obj.get("aweme_id"))
        ):
            raise ValueError("无法识别作品 ID")
        return cls(
            str(obj["aweme_id"]),
            bool(obj.get("images")),
            timestamp(obj.get("create_time")),
        )

    @classmethod
    def from_store(cls, obj):
        link = LINK.fullmatch(str(obj.get("url"))) if isinstance(obj, dict) else None
        if not link:
            raise ValueError("记录库包含无效的作品链接")
        if obj.get("ts") is not None and (
            obj.get("time_kind") not in (None, "", "publish")
            or obj.get("time_field") not in (None, "", "create_time")
        ):
            raise ValueError("记录库含其他时间类型，无法作为发布时间导入")
        return cls(link[2], link[1] == "note", timestamp(obj.get("ts")))

    def record(self):
        kind = "note" if self.note else "video"
        known = self.published is not None
        return {
            "url": f"https://www.douyin.com/{kind}/{self.id}",
            "ts": self.published,
            "time_field": "create_time" if known else "",
            "time_kind": "publish" if known else "",
        }


@dataclass
class Feed:
    items: dict[str, Work] = field(default_factory=dict)
    pages: int = 0
    ended: bool = False
    overlap: int = 0

    def ingest(self, body, known=()):
        if not isinstance(body, dict) or body.get("status_code", 0) != 0:
            raise ValueError("列表响应异常，请检查登录状态")
        rows = body.get("aweme_list")
        last = body.get("has_more") in (0, "0")
        if rows is None and last and "aweme_list" in body:
            rows = []
        if not isinstance(rows, list):
            raise TypeError("响应缺少作品列表")
        for obj in rows:
            work = Work.from_api(obj)
            if work.id not in self.items:
                self.items[work.id] = work
                self.overlap = self.overlap + 1 if work.id in known else 0
        self.pages += 1
        self.ended = last

    def ordered(self):
        return list(reversed(self.items.values()))


def combine(old, current):
    """Retain history and append new IDs without moving the overlap."""
    index = {w.id: w for w in old}
    for work in current:
        if work.id not in index or work.published is not None:
            index[work.id] = work
    return list(index.values())


def load(path: Path):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError("记录库格式或版本不受支持")
    result = {}
    for key in LABELS:
        if not isinstance(raw.get(key), list):
            raise TypeError(f"记录库缺少 {key} 列表")
        result[key] = [Work.from_store(row) for row in raw[key]]
        if len({w.id for w in result[key]}) != len(result[key]):
            raise ValueError(f"记录库 {key} 有重复 ID")
    return result


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def persist(path, library):
    value = {k: [w.record() for w in works] for k, works in library.items()}
    value.update(
        version=1, updated_at=datetime.now(CHINA).isoformat(timespec="seconds")
    )
    write_json(path, value)


def select(works, start, stop):
    for pos, w in enumerate(works, 1):
        t = w.published
        if start is not None and (t is None or t < start):
            continue
        if stop is not None and (t is None or t >= stop):
            continue
        info = w.record()
        info.pop("ts")
        info["order_earliest_to_latest"] = pos
        info["time"] = (
            datetime.fromtimestamp(t, CHINA).strftime("%Y-%m-%d %H:%M:%S") if t else ""
        )
        yield info


def export(folder, name, rows, formats):
    if "csv" in formats:
        with (folder / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
    if "txt" in formats:
        (folder / f"{name}.txt").write_text(
            "".join(r["url"] + "\n" for r in rows), encoding="utf-8"
        )
    if "json" in formats:
        write_json(folder / f"{name}.json", rows)
