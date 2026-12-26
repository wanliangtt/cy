# -*- coding: utf-8 -*-
"""生成 TVbox 单仓（多线路列表）sources.json

做两件事：
1. 抓聚玩盒子单仓页（www.juwanhezi.com/jsonlist?type=one）
2. 把 GitHub 上"更新很频繁"的几个 TVbox 配置整合进来：
   - 单仓文件（含 sites）  -> 原文件镜像到本仓库 mirror/，列表写 Gitee 地址（国内直连）
   - 多仓文件（只有 urls） -> 直接展开，把里面的接口地址并进列表
     （多仓套多仓客户端会报"配置格式错误"，所以不直接放多仓文件本身）

输出：
  dist/sources.json                 -> 最终列表 {"urls":[{"url","name"}]}
  dist/mirror/<slug>.json           -> 从 GitHub 镜像下来的单仓配置原文

用法：
  python3 build_sources.py                        # 只用 GitHub 拉取
  python3 build_sources.py --existing /tmp/gitee  # 带上已 clone 的 Gitee 仓库，
                                                  # 下载失败时沿用旧镜像，不丢线路
"""
import argparse
import json
import os
import re
import shutil
import ssl
import time
import urllib.request
from urllib.parse import quote

# ---------- 1. 聚玩盒子 ----------
JUWAN = "https://www.juwanhezi.com/jsonlist?type=one"
HEAD = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
    "Referer": "https://www.juwanhezi.com/",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
PAT = re.compile(
    r'col-form-label">(?P<name>[^<]*)</label>.*?value="(?P<api>[^"]+)".*?'
    r'data-status="(?P<status>\d+)"\s+data-speed="(?P<speed>\d+)"\s+'
    r'data-time="(?P<time>[^"]*)"',
    re.S,
)

# ---------- 2. GitHub 高频更新源 ----------
# repo: owner/repo   branch: 分支   path: 仓库内路径   name: TVbox 里显示的名字
# 换源只改这张表，脚本和 workflow 都不用动
GH_SOURCES = [
    {"repo": "xingheyewang/tvbox-config", "branch": "main",
     "path": "output/single.json", "name": "星河单仓400站"},
    {"repo": "NavyL/tv-sub", "branch": "main",
     "path": "output/feimao.json", "name": "肥猫43站"},
    {"repo": "NavyL/tv-sub", "branch": "main",
     "path": "output/fantaiying.json", "name": "饭太硬"},
    {"repo": "172137385/tvbox-config", "branch": "main",
     "path": "yingshicang.json", "name": "影视仓"},
    {"repo": "wxjy1125-star/tvbox", "branch": "main",
     "path": "tvbox.json", "name": "tvbox精简"},
    # 多仓文件：里面的接口地址会被逐个展开并进列表
    {"repo": "xingheyewang/tvbox-config", "branch": "main",
     "path": "output/multi.json", "name": "星河多仓"},
]

# Gitee 上的存放位置（本仓库 wl-tao/js，默认分支 master）
GITEE_RAW = "https://raw.giteeusercontent.com/wl-tao/js/raw/master"
MIRROR_DIR = "mirror"
DIST = "dist"
PREFIX = "琉璃❤-"
MAX_BYTES = 2 * 1024 * 1024     # 单个镜像文件上限 2MB
MAX_ITEMS = 200                 # 总线路数上限，防止哪天炸成几百条

# 这些域名国内基本取不到，展开多仓时直接跳过
BAD_HOSTS = ("raw.githubusercontent.com", "objects.githubusercontent.com")

UA = {"User-Agent": "Mozilla/5.0 (compatible; tvbox-source-mirror/1.0)"}


def get(url, tries=2, timeout=30):
    last = None
    for i in range(1, tries + 1):
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            if i < tries:
                time.sleep(2 * i)
    raise RuntimeError(str(last))


# ---------------- 聚玩盒子 ----------------
def juwan_urls():
    try:
        html = get(JUWAN, tries=3).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"[juwan] 抓取失败，本次跳过：{e}")
        return []

    items = []
    for m in PAT.finditer(html):
        items.append({
            "name": m.group("name").strip(),
            "url": m.group("api").strip(),
            "ok": int(m.group("status")) == 0,
            "speed": int(m.group("speed")),
        })
    items.sort(key=lambda x: (not x["ok"], x["speed"]))

    out, seen = [], set()
    for it in items:
        if not it["ok"] or it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append({"url": it["url"], "name": PREFIX + it["name"]})
    print(f"[juwan] 页面 {len(items)} 条 -> 导出 {len(out)} 条")
    return out


# ---------------- GitHub ----------------
def slug_of(src):
    flat = src["path"].replace("/", "-").replace(".json", "")
    return f'{src["repo"].split("/")[0]}__{flat}.json'


def bad(u):
    return any(h in u for h in BAD_HOSTS)


def to_items(data, src, slug):
    """把一份配置变成列表条目"""
    if "sites" in data:                      # 单仓：镜像后指向 Gitee
        return [{"url": f"{GITEE_RAW}/{MIRROR_DIR}/{slug}", "name": PREFIX + src["name"]}], "单仓"
    if "urls" in data:                       # 多仓：展开成多条
        out = []
        for u in data["urls"]:
            if not isinstance(u, dict):
                continue
            link = (u.get("url") or "").strip()
            if not link or bad(link):
                continue
            nm = (u.get("name") or link).strip()[:16]
            out.append({"url": link, "name": PREFIX + nm})
        return out, f"多仓展开{len(out)}条"
    return [], "不是 TVbox 配置"


def handle_gh(src, existing):
    slug = slug_of(src)
    dst = os.path.join(DIST, MIRROR_DIR, slug)
    os.makedirs(os.path.dirname(dst), exist_ok=True)

    cands = [
        f'https://raw.githubusercontent.com/{src["repo"]}/{src["branch"]}/{quote(src["path"], safe="/")}',
        f'https://cdn.jsdelivr.net/gh/{src["repo"]}@{src["branch"]}/{quote(src["path"], safe="/")}',
    ]

    data, raw, tag = None, None, ""
    for url in cands:
        try:
            raw = get(url)
        except Exception as e:  # noqa: BLE001
            print(f'[gh] {src["repo"]}/{src["path"]} 取不到：{e}')
            continue
        if len(raw) > MAX_BYTES:
            print(f'[gh] {src["repo"]}/{src["path"]} 超过 2MB，跳过')
            break
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except Exception as e:  # noqa: BLE001
            print(f'[gh] {src["repo"]}/{src["path"]} 不是合法 JSON（{e}），跳过')
            break
        tag = "下载"
        break

    # 下载失败 -> 用 Gitee 上的旧镜像
    if data is None and existing:
        old = os.path.join(existing, MIRROR_DIR, slug)
        if os.path.exists(old):
            try:
                raw = open(old, "rb").read()
                data = json.loads(raw.decode("utf-8-sig"))
                tag = "沿用旧镜像"
                print(f'[gh] {src["repo"]}/{src["path"]} 下载失败，沿用 Gitee 旧镜像')
            except Exception:  # noqa: BLE001
                data = None
    if data is None:
        print(f'[gh] {src["repo"]}/{src["path"]} 无可用数据，本次不加入')
        return [], "失败"

    items, kind = to_items(data, src, slug)
    if not items:
        print(f'[gh] {src["repo"]}/{src["path"]} {kind}，跳过')
        return [], "跳过"

    # 单仓才需要把文件镜像到 Gitee
    if "sites" in data:
        with open(dst, "wb") as f:
            f.write(raw)

    n = len(data.get("sites") or data.get("urls") or [])
    print(f'[gh] {src["repo"]}/{src["path"]} [{tag}] {kind} '
          f'(原文 {len(raw) // 1024}KB/{n} 项) -> {len(items)} 条')
    return items, "OK"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--existing", default="", help="已 clone 的 Gitee 仓库目录")
    args = ap.parse_args()

    if os.path.isdir(DIST):
        shutil.rmtree(DIST)
    os.makedirs(os.path.join(DIST, MIRROR_DIR), exist_ok=True)

    gh_single, gh_expand, ok, fail = [], [], 0, 0
    for src in GH_SOURCES:
        items, state = handle_gh(src, args.existing)
        if state != "OK":
            fail += 1
            continue
        ok += 1
        if len(items) == 1 and MIRROR_DIR in items[0]["url"]:
            gh_single.extend(items)      # 单仓镜像：排最前，最实用
        else:
            gh_expand.extend(items)      # 多仓展开：垫后

    # 顺序：GitHub 单仓镜像 -> 聚玩盒子 -> 多仓展开
    urls = gh_single + juwan_urls() + gh_expand

    # 全局按 url 去重，保持顺序
    seen, final = set(), []
    for u in urls:
        if u["url"] in seen:
            continue
        seen.add(u["url"])
        final.append(u)
        if len(final) >= MAX_ITEMS:
            break

    if not final:
        raise SystemExit("[fail] 一条都没生成，本次不覆盖旧文件")

    out = os.path.join(DIST, "sources.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"urls": final}, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"[done] 合计 {len(final)} 条线路 | GitHub 源 成功{ok} 跳过/失败{fail} -> {out}")


if __name__ == "__main__":
    main()
