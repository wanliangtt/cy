# -*- coding: utf-8 -*-
"""生成一份 TVbox 配置 sources.json，并按来源分块

一句话：所有来源合并成**一个文件**，靠名字前缀区分来源块，例如
  琉璃❤-星河·单仓400站 / 琉璃❤-肥猫·43站 / 琉璃❤-聚玩·刺桐娱乐

为什么这么做（TVbox 的真实规则）：
  urls 数组里每一项都会被客户端当成"单仓配置(含 sites)"去加载，
  数组本身没有分区概念。所以
  - 一份文件里想"分开写" -> 只能合并平铺 + 名字带来源前缀（本脚本的做法）
  - 多仓里再放多仓（嵌套） -> 客户端会报"配置格式错误"，所以多仓一律展开成单仓条目

产物：
  dist/sources.json        全部线路，按来源分块（单文件，一个地址导入）
  dist/mirror/*.json       GitHub 上的单仓配置原文（列表指向它，国内直连）

用法：
  python3 build_sources.py
  python3 build_sources.py --existing /tmp/gitee   # 下载失败时沿用旧镜像
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import ssl
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlparse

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

# ---------- 2. 来源表 ----------
# 只收「单仓」配置（自己带 sites，点进去直接是站点列表）
# kind  single = 单仓，镜像原文后作为 1 条线路
# kind  multi  = 多仓，展开成多条（默认不用，展开后太多且大半失效）
# short = 名字里显示的来源块前缀
GH_SOURCES = [
    {"kind": "single", "short": "星河", "name": "400站",
     "repo": "xingheyewang/tvbox-config", "branch": "main", "path": "output/single.json"},
    {"kind": "single", "short": "肥猫", "name": "43站",
     "repo": "NavyL/tv-sub", "branch": "main", "path": "output/feimao.json"},
    {"kind": "single", "short": "饭太硬", "name": "全量",
     "repo": "NavyL/tv-sub", "branch": "main", "path": "output/fantaiying.json"},
    {"kind": "single", "short": "影视仓", "name": "精简",
     "repo": "172137385/tvbox-config", "branch": "main", "path": "yingshicang.json"},
    {"kind": "single", "short": "精简", "name": "tvbox",
     "repo": "wxjy1125-star/tvbox", "branch": "main", "path": "tvbox.json"},

    # qist 的配置依赖同目录的 jar/js（相对路径），整套搬不现实 -> 用代理地址当基址
    {"kind": "single", "short": "Qist", "name": "222站", "via": "proxy",
     "repo": "qist/tvbox", "branch": "master", "path": "js.json"},
    {"kind": "single", "short": "Qist", "name": "电视155站", "via": "proxy",
     "repo": "qist/tvbox", "branch": "master", "path": "dianshi.json"},

    # —— 需要时再把下面两行注释打开，会把多仓展开成一堆线路（很多是死链）——
    # {"kind": "multi", "short": "星河", "name": "多仓76线",
    #  "repo": "xingheyewang/tvbox-config", "branch": "main", "path": "output/multi.json"},
    # {"kind": "multi", "short": "NavyL", "name": "多仓",
    #  "repo": "NavyL/tv-sub", "branch": "main", "path": "multi.json"},
]

JUWAN_GROUP = "聚玩"

# 名字分块的先后顺序（没列到的排在最后）
GROUP_ORDER = ["星河", "Qist", "肥猫", "饭太硬", "影视仓", "精简", "NavyL", JUWAN_GROUP]

# Gitee 上的存放位置（本仓库 wl-tao/js，默认分支 master）
GITEE_RAW = "https://raw.giteeusercontent.com/wl-tao/js/raw/master"
MIRROR_DIR = "mirror"
DIST = "dist"
PREFIX = "琉璃❤-"
MAX_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 300

# GitHub 直链（国内取不到）-> 必须镜像后改写地址
GH_DIRECT = ("raw.githubusercontent.com", "objects.githubusercontent.com",
             "gist.githubusercontent.com", "cdn.jsdelivr.net", "github.com")
# GitHub 加速代理（国内能连）-> 原样保留
PROXY_HOSTS = ("gh-proxy.com", "ghproxy.cn", "github.moeyy.xyz", "gh.jasonzeng.dev",
               "ghproxy.net", "ghfast.top", "hub.gitmirror.com", "gh.llkk.cc")

UA = {"User-Agent": "Mozilla/5.0 (compatible; tvbox-source-mirror/1.2)"}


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


def http_status(url, timeout=20):
    """看这个地址在 Gitee 上到底能不能下载（403/451 = 被内容审核拦了，客户端会打不开）"""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            r.read(64)
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return 0


def load_json(raw):
    if not raw or len(raw) > MAX_BYTES:
        return None
    try:
        d = json.loads(raw.decode("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return None
    return d if isinstance(d, dict) and ("sites" in d or "urls" in d) else None


def gname(grp, nm):
    """名字统一成 前缀 + 来源块 + 名称，例如 琉璃❤-星河·单仓400站"""
    return f"{PREFIX}{grp}·{nm}"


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
        out.append({"url": it["url"], "name": gname(JUWAN_GROUP, it["name"])})
    print(f"[juwan] 页面 {len(items)} 条 -> 导出 {len(out)} 条")
    return out


# ---------------- GitHub 取文件 ----------------
def slug_of(src):
    flat = src["path"].replace("/", "-").replace(".json", "")
    return f'{src["repo"].split("/")[0]}__{flat}.json'


def fetch_source(src):
    cands = [
        f'https://raw.githubusercontent.com/{src["repo"]}/{src["branch"]}/{quote(src["path"], safe="/")}',
        f'https://cdn.jsdelivr.net/gh/{src["repo"]}@{src["branch"]}/{quote(src["path"], safe="/")}',
    ]
    for url in cands:
        try:
            raw = get(url)
        except Exception as e:  # noqa: BLE001
            print(f'[gh] {src["repo"]}/{src["path"]} 取不到：{e}')
            continue
        data = load_json(raw)
        if data:
            return raw, data, "下载"
        print(f'[gh] {src["repo"]}/{src["path"]} 不是有效 TVbox 配置')
    return None, None, "失败"


def fetch_config(url):
    """取任意配置，jsdelivr 失败换 raw 再试"""
    cands = [url]
    m = re.match(r"https?://cdn\.jsdelivr\.net/gh/([^@]+)@([^/]+)/(.+)", url)
    if m:
        cands.append(f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}")
    for u in cands:
        try:
            raw = get(u, tries=1)
        except Exception:  # noqa: BLE001
            continue
        data = load_json(raw)
        if data:
            return raw, data
    return None, None


def save_mirror(raw, url):
    name = f"m-{hashlib.md5(url.encode()).hexdigest()[:10]}.json"
    dst = os.path.join(DIST, MIRROR_DIR, name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(raw)
    return f"{GITEE_RAW}/{MIRROR_DIR}/{name}"


# ---------------- 单仓 ----------------
def proxy_url(src):
    """gh-proxy 包裹的 GitHub 直链；相对路径（./jar/... ./js/...）会跟着解析到代理下，实测可取"""
    raw = f'https://raw.githubusercontent.com/{src["repo"]}/{src["branch"]}/{quote(src["path"], safe="/")}'
    return "https://gh-proxy.com/" + raw


def handle_single(src, existing):
    slug = slug_of(src)
    raw, data, tag = fetch_source(src)

    # via=proxy：配置里依赖同目录的 jar/js（相对路径），整套搬过来不现实，
    # 直接把 gh-proxy 地址作为基址，客户端解析 ./jar/xxx.jar 时会自动带上代理前缀
    if src.get("via") == "proxy":
        if not data or "sites" not in data:
            print(f'[gh] {src["repo"]}/{src["path"]} 不是有效单仓，跳过')
            return []
        rel = [k for k in ("spider",) if str(data.get(k, "")).startswith("./")]
        for s in data.get("sites") or []:
            for k in ("api", "ext", "jar"):
                if str(s.get(k, "")).startswith("./"):
                    rel.append(k)
        print(f'[gh] {src["repo"]}/{src["path"]} 用代理地址（相对路径字段 {len(rel)} 处）'
              f' {len(data["sites"])} 站')
        return [{"url": proxy_url(src), "name": gname(src["short"], src["name"])}]

    if data is None and existing:
        old = os.path.join(existing, MIRROR_DIR, slug)
        if os.path.exists(old):
            raw = open(old, "rb").read()
            data = load_json(raw)
            if data:
                tag = "沿用旧镜像"
                print(f'[gh] {src["repo"]}/{src["path"]} 下载失败，沿用 Gitee 旧镜像')
    if not data or "sites" not in data:
        print(f'[gh] {src["repo"]}/{src["path"]} 无可用单仓数据，本次不加入')
        return []

    dst = os.path.join(DIST, MIRROR_DIR, slug)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(raw)
    print(f'[gh] {src["repo"]}/{src["path"]} [{tag}] 单仓 {len(raw) // 1024}KB/'
          f'{len(data["sites"])} 站 -> {MIRROR_DIR}/{slug}')

    url = f"{GITEE_RAW}/{MIRROR_DIR}/{slug}"
    # Gitee 会拦部分影视源：文件在仓库里但 raw 返回 403/451，客户端点开会失败
    st = http_status(url)
    if st in (403, 451):
        print(f'[gh]    Gitee raw 返回 {st}（内容拦截），改用 gh-proxy 代理地址')
        return [{"url": proxy_url(src), "name": gname(src["short"], src["name"])}]
    return [{"url": url, "name": gname(src["short"], src["name"])}]


# ---------------- 多仓：展开成单仓条目 ----------------
def expand_urls(data, grp, depth=0, max_depth=1):
    items, stat = [], {"kept": 0, "mirrored": 0, "flattened": 0, "dropped": 0}
    for u in data.get("urls") or []:
        if not isinstance(u, dict):
            continue
        link = (u.get("url") or "").strip()
        if not link.startswith("http"):
            stat["dropped"] += 1
            continue
        nm = (u.get("name") or link).strip()[:16]
        host = (urlparse(link).hostname or "").lower()
        is_gh = host in GH_DIRECT or host.endswith(".githubusercontent.com")

        if not is_gh:
            items.append({"url": link, "name": gname(grp, nm)})
            stat["kept"] += 1
            continue

        raw, inner = fetch_config(link)
        if inner and "sites" in inner:                        # 单仓 -> 镜像改写
            items.append({"url": save_mirror(raw, link), "name": gname(grp, nm)})
            stat["mirrored"] += 1
        elif inner and "urls" in inner and depth < max_depth:  # 内嵌多仓 -> 展开一层
            sub, s2 = expand_urls(inner, grp, depth + 1, max_depth)
            items.extend(sub)
            for k in stat:
                stat[k] += s2[k]
            stat["flattened"] += 1
            print(f'[gh]   展开内嵌多仓「{nm}」{len(sub)} 条')
        else:
            stat["dropped"] += 1
            print(f'[gh]   丢弃（取不到或仍是多仓）：{nm} {link[:66]}')
    return items, stat


def handle_multi(src, existing):
    slug = slug_of(src)
    raw, data, tag = fetch_source(src)
    if data is None and existing:
        old = os.path.join(existing, MIRROR_DIR, slug)
        if os.path.exists(old):
            raw = open(old, "rb").read()
            data = load_json(raw)
            if data:
                tag = "沿用旧镜像"
                print(f'[gh] {src["repo"]}/{src["path"]} 下载失败，沿用 Gitee 旧数据')
        # 兼容上一版把多仓存在 multi/ 目录里的情况
        old2 = os.path.join(existing, "multi", slug)
        if data is None and os.path.exists(old2):
            raw = open(old2, "rb").read()
            data = load_json(raw)
            if data:
                tag = "沿用旧数据"
                print(f'[gh] {src["repo"]}/{src["path"]} 下载失败，沿用 Gitee multi/ 旧数据')

    if not data or "urls" not in data:
        print(f'[gh] {src["repo"]}/{src["path"]} 无可用多仓数据，本次不加入')
        return []

    items, stat = expand_urls(data, src["short"])
    print(f'[gh] {src["repo"]}/{src["path"]} [{tag}] 多仓展开 -> {len(items)} 条 '
          f'(原样 {stat["kept"]}、镜像改写 {stat["mirrored"]}、'
          f'展开内嵌 {stat["flattened"]}、丢弃 {stat["dropped"]})')
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--existing", default="", help="已 clone 的 Gitee 仓库目录")
    args = ap.parse_args()

    if os.path.isdir(DIST):
        shutil.rmtree(DIST)
    os.makedirs(os.path.join(DIST, MIRROR_DIR), exist_ok=True)

    blocks, ok, fail = [], 0, 0
    for src in GH_SOURCES:
        fn = handle_single if src.get("kind") == "single" else handle_multi
        got = fn(src, args.existing)
        if got:
            ok += 1
            blocks.append((src["short"], got))
        else:
            fail += 1
    blocks.append((JUWAN_GROUP, juwan_urls()))

    # 按来源块顺序平铺，同一来源的线路连在一起
    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    blocks.sort(key=lambda b: order.get(b[0], 99))

    seen, final = set(), []
    for _, items in blocks:
        for u in items:
            if u["url"] in seen:
                continue
            seen.add(u["url"])
            final.append(u)
            if len(final) >= MAX_ITEMS:
                break
        if len(final) >= MAX_ITEMS:
            break

    if not final:
        raise SystemExit("[fail] 一条都没生成，本次不覆盖旧文件")

    out = os.path.join(DIST, "sources.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"urls": final}, f, ensure_ascii=False, indent=2)
        f.write("\n")

    stat = {}
    for u in final:
        key = u["name"][len(PREFIX):].split("·")[0] if u["name"].startswith(PREFIX) and "·" in u["name"] else "其他"
        stat[key] = stat.get(key, 0) + 1
    print(f"[done] 合计 {len(final)} 条（一个文件，按来源分块）| 源 成功{ok} 失败{fail}")
    print("       分块: " + "、".join(f"{k} {v}" for k, v in stat.items()))


if __name__ == "__main__":
    main()
