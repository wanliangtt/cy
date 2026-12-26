# -*- coding: utf-8 -*-
"""抓取聚玩盒子数据源列表 -> sources.json
- 失败自动重试 2 次（共 3 次尝试）
- 解析到 0 条直接非零退出，不覆盖已有文件
- 原子写入，避免写一半留下坏 json
"""
import datetime
import json
import os
import re
import ssl
import sys
import time
import urllib.request

URL = "https://www.juwanhezi.com/jsonlist?type=one"
HEAD = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
    "Referer": "https://www.juwanhezi.com/",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
OUT = "sources.json"

PAT = re.compile(
    r'col-form-label">(?P<name>[^<]*)</label>.*?value="(?P<api>[^"]+)".*?'
    r'data-status="(?P<status>\d+)"\s+data-speed="(?P<speed>\d+)"\s+'
    r'data-time="(?P<time>[^"]*)"',
    re.S,
)


def fetch(url, tries=3):
    last = None
    for i in range(1, tries + 1):
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            req = urllib.request.Request(url, headers=HEAD)
            with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
                html = r.read().decode("utf-8", "replace")
            if html and "form-control" in html:
                return html
            last = RuntimeError("返回内容不含预期结构，可能被拦或改版")
        except Exception as e:  # noqa: BLE001
            last = e
        print(f"[warn] 第 {i} 次抓取失败: {last}", flush=True)
        if i < tries:
            time.sleep(5 * i)
    raise SystemExit(f"[fail] 抓取失败，已重试 {tries} 次: {last}")


def parse(html):
    items = []
    for m in PAT.finditer(html):
        items.append({
            "name": m.group("name").strip(),
            "api": m.group("api").strip(),
            "status": int(m.group("status")),
            "speed_ms": int(m.group("speed")),
            "checked_at": m.group("time").strip(),
        })
    return items


def main():
    html = fetch(URL)
    items = parse(html)
    if not items:
        raise SystemExit("[fail] 解析到 0 条，站点可能改版，本次不覆盖旧文件")

    for it in items:
        it["ok"] = it["status"] == 0
    # 正常的排前面，再按响应速度升序
    items.sort(key=lambda x: (not x["ok"], x["speed_ms"]))

    out = {
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": URL,
        "count": len(items),
        "ok_count": sum(1 for i in items if i["ok"]),
        "sites": [
            {"key": f"src{i + 1}", "name": it["name"], "api": it["api"]}
            for i, it in enumerate(items)
        ],
        "raw": items,
    }

    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)

    print(f"条目数: {len(items)} | 正常: {out['ok_count']} | 已写入 {OUT}")
    for it in items[:5]:
        print(f"  {it['name']} -> {it['api']} ({it['speed_ms']}ms)")


if __name__ == "__main__":
    main()
