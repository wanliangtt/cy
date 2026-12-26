# -*- coding: utf-8 -*-
"""抓取聚玩盒子单仓数据源列表 -> sources.json（TVbox 标准 jsonlist 格式）

输出格式（与 TVbox 的 urls 单仓完全一致）：
{
  "urls": [
    {"url": "https://xxx.json", "name": "琉璃❤-小盒子4K"},
    ...
  ]
}

- 失败自动重试（共 3 次尝试）
- 解析到 0 条直接非零退出，不覆盖已有文件
- 同一地址重复出现的条目只保留第一条（避免列表里重复）
- 原子写入，避免写一半留下坏 json
"""
import json
import os
import re
import ssl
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

# 名字前缀（想要别的就改这里，填空字符串 "" 表示不加前缀）
PREFIX = "琉璃❤-"
# 只保留状态正常的（data-status=0）；改成 False 则异常线路也一起导出
ONLY_OK = True
# 同一个 url 出现多次时去重
DEDUPE = True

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
            "url": m.group("api").strip(),
            "status": int(m.group("status")),
            "speed_ms": int(m.group("speed")),
            "checked_at": m.group("time").strip(),
        })
    return items


def build(items):
    # 正常的排前面，再按响应速度升序
    items.sort(key=lambda x: (x["status"] != 0, x["speed_ms"]))

    urls, seen = [], set()
    for it in items:
        if ONLY_OK and it["status"] != 0:
            continue
        url = it["url"]
        if DEDUPE:
            if url in seen:
                continue
            seen.add(url)
        urls.append({"url": url, "name": PREFIX + it["name"]})
    return urls


def main():
    html = fetch(URL)
    items = parse(html)
    if not items:
        raise SystemExit("[fail] 解析到 0 条，站点可能改版，本次不覆盖旧文件")

    urls = build(items)
    if not urls:
        raise SystemExit("[fail] 过滤后 0 条，本次不覆盖旧文件")

    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"urls": urls}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, OUT)

    print(f"页面条目: {len(items)} | 导出: {len(urls)} | 已写入 {OUT}")
    for u in urls[:5]:
        print(f"  {u['name']} -> {u['url']}")


if __name__ == "__main__":
    main()
