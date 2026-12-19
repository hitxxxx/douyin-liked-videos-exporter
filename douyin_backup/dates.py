"""Publication-date queries in China Standard Time. No network or LLM."""

import calendar
import re
import unicodedata
from datetime import date, datetime, timedelta

from .library import CHINA

PART = r"([0-9]{4})(?:[-/.年]([0-9]{1,2})(?:[-/.月]([0-9]{1,2})[日号]?)?月?)?年?"


def endpoint(value, upper):
    found = re.fullmatch(PART, value)
    if not found:
        raise ValueError("请输入年份、年月或日期，例如 2024年1月到2024年3月")
    y, m, d = found.groups()
    try:
        year = int(y)
        month = int(m) if m else 12 if upper else 1
        last = calendar.monthrange(year, month)[1]
        result = date(year, month, int(d) if d else last if upper else 1)
    except ValueError as exc:
        raise ValueError("日期不存在，请检查年月日。") from exc
    if year < 1970:
        raise ValueError("请检查年份。")
    return result


def interval(query, today=None):
    today = today or datetime.now(CHINA).date()
    text = unicodedata.normalize("NFKC", query.strip())
    if text in ("全部", "所有", "全部作品"):
        return None, None
    if text in (
        "近7天",
        "最近7天",
        "最近一周",
        "近30天",
        "最近30天",
        "最近一个月",
        "最近一月",
    ):
        return today - timedelta(days=6 if "7" in text or "周" in text else 29), today
    if text == "本月":
        return today.replace(day=1), today
    if text == "上月":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if text in ("去年", "今年"):
        text = str(today.year - (text == "去年"))
    text = re.sub(r"\s+-\s+", "至", text)
    text = re.sub(r"\s+", "", text)
    parts = re.split(r"到|至|~|—|–|→", text)
    if len(parts) > 2:
        raise ValueError("请输入一个起止时间段。")
    start = endpoint(parts[0], False)
    right = parts[-1]
    if len(parts) == 2:
        if re.fullmatch(r"\d{1,2}月(\d{1,2}[日号]?)?", right):
            right = f"{start.year}年{right}"
        elif re.fullmatch(r"\d{1,2}[日号]", right):
            right = f"{start.year}年{start.month}月{right}"
    end = endpoint(right, True)
    if end < start:
        raise ValueError("结束日期早于开始日期，请调整范围。")
    return start, end


def search(works, query):
    start, end = interval(query)
    rows = []
    for index, work in enumerate(works, 1):
        t = datetime.fromtimestamp(work.published, CHINA) if work.published else None
        if start and (not t or not start <= t.date() <= end):
            continue
        rows.append(
            {
                "id": work.id,
                "url": work.record()["url"],
                "date": t.strftime("%Y-%m-%d %H:%M:%S") if t else "",
                "note": work.note,
                "order": index,
            }
        )
    rows.sort(key=lambda r: (r["date"], r["order"]), reverse=True)
    return {"rows": rows, "start": str(start or ""), "end": str(end or "")}


def lookup(works, query, metadata):
    """Prefer the longest valid date prefix, then match all remaining terms."""
    parts = unicodedata.normalize("NFKC", query).strip().split()
    date_query = "全部"
    if parts:
        for n in range(len(parts), 0, -1):
            candidate = " ".join(parts[:n])
            try:
                interval(candidate)
            except ValueError:
                continue
            date_query = candidate
            parts = parts[n:]
            break
        else:
            if re.match(r"^\d{4}(?:[-年./]|$)", parts[0]):
                raise ValueError("无效日期，请检查起止日期。日期与关键词之间请加空格。")
    terms = [part.casefold() for part in parts]
    result = search(works, date_query)
    relevant = []
    for row in result["rows"]:
        row.update(metadata.get(row["id"], {}))
        content = " ".join(
            (row.get("caption", ""), "@" + row.get("author", ""), row["id"])
        )
        normalized = unicodedata.normalize("NFKC", content).casefold()
        if all(term in normalized for term in terms):
            relevant.append(row)
    result.update(rows=relevant, keywords=" ".join(parts))
    return result
