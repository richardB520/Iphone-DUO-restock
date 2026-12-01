"""Summarise history.jsonl: when restocks appear, how long they last, where."""

from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

WEEKDAYS = "一二三四五六日"


def load(path: Path) -> list[dict]:
    events = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except FileNotFoundError:
        pass
    return events


def summarize(events: list[dict]) -> dict:
    restocks = [e for e in events if e.get("kind") == "in_stock"]
    lasted = [e["lasted"] for e in events if e.get("kind") == "sold_out" and e.get("lasted")]
    # Several stores and models often turn up in the same check: that is one
    # restock moment, so count distinct minutes rather than rows.
    moments = sorted({datetime.fromtimestamp(e["time"]).replace(second=0, microsecond=0) for e in restocks})
    quarter = Counter(f"{m.hour:02d}:{m.minute // 15 * 15:02d}" for m in moments)
    first_of_day: dict[str, datetime] = {}
    for m in moments:
        first_of_day.setdefault(m.strftime("%m-%d"), m)
    return {
        "rows": len(restocks),
        "moments": len(moments),
        "days": len(first_of_day),
        "by_quarter_hour": sorted(quarter.items()),
        "first_of_day": [m.strftime("%m-%d 周") + WEEKDAYS[m.weekday()] + m.strftime(" %H:%M") for m in first_of_day.values()],
        "lasted_median": statistics.median(lasted) if lasted else None,
        "lasted_under_10min": sum(x < 600 for x in lasted),
        "lasted_count": len(lasted),
        "stores": Counter(e.get("store") or e.get("store_number") for e in restocks).most_common(),
        "models": Counter(e.get("name") for e in restocks).most_common(),
    }


def report(path: Path) -> int:
    events = load(path)
    if not events:
        print(f"{path} 里还没有补货记录。监控跑几天后再来看。")
        return 0
    s = summarize(events)
    print(f"共 {s['days']} 天、{s['moments']} 次放货（{s['rows']} 个门店×型号）\n")
    print("放货时间（按 15 分钟统计，同一分钟算一次）：")
    peak = max(n for _, n in s["by_quarter_hour"])
    for slot, n in s["by_quarter_hour"]:
        print(f"  {slot}  {'█' * round(n / peak * 20):<20} {n}")
    print("\n每天第一次看到有货：")
    for line in s["first_of_day"]:
        print("  " + line)
    if s["lasted_median"]:
        print(
            f"\n货能留多久：中位数 {s['lasted_median'] / 60:.0f} 分钟；"
            f"{s['lasted_count']} 批里有 {s['lasted_under_10min']} 批不到 10 分钟就没了"
        )
    print("\n门店：" + "，".join(f"{name} {n}" for name, n in s["stores"]))
    print("型号：" + "，".join(f"{name} {n}" for name, n in s["models"]))
    print(
        "\n注意：程序只在查询的那一刻知道有没有货。查询停下的时段（不在监控时段、"
        "额度用完、被拦截）里出现的补货，会被记到恢复查询的那一刻，"
        "留存时间也只精确到查询间隔。"
    )
    return 0
