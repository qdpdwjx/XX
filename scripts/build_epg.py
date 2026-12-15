#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多源 XMLTV 合并器：把多个公开 EPG 源抓下来，统一频道 id、统一时区 +0800、
按时间窗口裁剪、去重去重叠，输出 TVBox / DIYP / TiviMate 可直接使用的 EPG。

只依赖 Python 标准库，不需要 pip install。

用法:
    python scripts/build_epg.py                       # 读 sources.json，输出到 public/
    python scripts/build_epg.py --out public --config sources.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

# CCTV1 综合 / CCTV-1 / CCTV1高清 之类统一成 CCTV1
CCTV_RE = re.compile(
    r"^CCTV-?(\d{1,2})"
    r"(?:综合|财经|综艺|中文国际|体育赛事|体育|电影|军事农业|军事|农业|国防军事|电视剧|"
    r"纪录|纪录片|记录|科教|戏曲|社会与法|新闻|少儿|音乐|农业农村|奥林匹克|高清|超高清|HD|SD)?$"
)

# 名称尾部这些修饰词，如果去掉后能对上已有频道，就归并过去
SIZE_SUFFIXES = ("高清", "超清", "蓝光", "标清", "HD", "SD", "高清版", "超高清版")

# 精简包（央视+卫视）额外收录的港澳台/热门频道
MINI_EXTRA = {
    "凤凰中文", "凤凰资讯", "凤凰香港", "翡翠台", "明珠台", "本港台", "国际台",
    # 港台新闻台：清单里写的是「XX新闻台」，这里两种写法都收，避免 mini 里漏掉
    "TVBS", "TVBS新闻", "TVBS新闻台", "东森新闻", "东森新闻台",
    "中天新闻", "中天新闻台", "寰宇新闻", "寰宇新闻台",
    "无线新闻", "ViuTV", "ViuTVSIX",
}


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- 抓取 / 解析


TVMAO_ITEM = re.compile(
    r'<span class="(?:am|pm)[^"]*">\s*(\d{2}):(\d{2})\s*</span>\s*<span class="p_show"><a title="([^"]*)"',
    re.S,
)
TVMAO_DAY = re.compile(r'-w(\d)\.html"[\s\S]{0,240}?<span>(\d{2})-(\d{2})</span>')


def fetch_tvmao(src: dict, timeout: float, ua: str, retries: int):
    """电视猫频道页（www.tvmao.com/program/<code>-w<d>.html），按周一~周日抓 7 天。

    页面只给每档的开始时间，没有结束时间，用下一档的开始时间补，当天最后一档封顶到 24:00。
    适合给地市台补全天节目，精度到分钟级编排。
    """
    chans = src.get("channels") or {}
    if not chans:
        raise ValueError("tvmao 源没有配置 channels")
    base = src.get("base") or "https://www.tvmao.com/program/"
    days = int(src.get("days", 7))
    now = datetime.now(CST)
    progs, channels, total_kb = [], [], 0.0
    # 电视猫有两种频道页路径：/program/CODE-w1.html 和 /program/CODE/CODE-w1.html
    # （潍坊是前者，CHC 付费台是后者），第一次成功后记住用哪种，别每天都试错
    form_cache: dict[str, str] = {}
    for name, code in chans.items():
        channels.append({"id": code, "names": [name], "icon": ""})
        for d in range(1, days + 1):
            forms = [form_cache[code]] if code in form_cache else [
                f"{base}{code}-w{d}.html",
                f"{base}{code}/{code}-w{d}.html",
            ]
            html = ""
            for form in forms:
                for _attempt in range(retries + 1):
                    try:
                        req = urllib.request.Request(
                            form, headers={"User-Agent": ua, "Referer": base}
                        )
                        with urllib.request.urlopen(req, timeout=timeout) as resp:
                            html = resp.read().decode("utf-8", "ignore")
                        break
                    except Exception:  # noqa: BLE001
                        html = ""
                if html:
                    form_cache.setdefault(code, form)
                    break
            if not html:
                continue
            total_kb += len(html) / 1024
            day = None
            for m in TVMAO_DAY.finditer(html):
                if int(m.group(1)) == d:
                    mm, dd = int(m.group(2)), int(m.group(3))
                    year = now.year + (1 if mm < now.month - 5 else 0)
                    try:
                        day = datetime(year, mm, dd, tzinfo=CST)
                    except ValueError:
                        day = None
                    break
            if day is None:
                continue
            slots = []
            for m in TVMAO_ITEM.finditer(html):
                hh, mi, title = int(m.group(1)), int(m.group(2)), m.group(3).strip()
                if title:
                    slots.append((hh * 60 + mi, title))
            slots.sort()
            day_end = day + timedelta(days=1)
            cap = float(src.get("slot_max_minutes", 0))  # 0 = 一直延到下一档
            for i, (mins, title) in enumerate(slots):
                start = day + timedelta(minutes=mins)
                # 电视猫只有开始时间，默认延到下一档开始，保证时间轴连续；
                # 若配置了 slot_max_minutes，则超出的部分留空
                if i + 1 < len(slots):
                    stop = day + timedelta(minutes=slots[i + 1][0])
                else:
                    stop = start + timedelta(minutes=60)
                if cap > 0:
                    stop = min(stop, start + timedelta(minutes=cap))
                stop = min(stop, day_end)
                if stop <= start:
                    continue
                progs.append(
                    {"channel": code, "start": start, "stop": stop, "title": title,
                     "sub": "", "desc": "", "category": ""}
                )
    if not progs:
        raise ValueError("电视猫没有返回节目")
    return channels, progs, round(total_kb, 1)


def fetch(url: str, timeout: float, ua: str, retries: int) -> bytes:
    if url.startswith("file://"):
        path = url[7:]
        if re.match(r"^/[A-Za-z]:", path):  # Windows 下的 file:///C:/...
            path = path[1:]
        with open(path, "rb") as fh:
            data = fh.read()
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return data

    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            elif url.endswith(".gz"):
                try:
                    data = gzip.decompress(data)
                except OSError:
                    pass
            if b"<tv" not in data[:4000] and b"<channel" not in data[:4000]:
                raise ValueError("返回内容不是 XMLTV（可能是错误页或空文件）")
            return data
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                time.sleep(2 + attempt * 2)
    raise last_err  # type: ignore[misc]


def fetch_iqilu(src: dict, timeout: float, ua: str, retries: int):
    """闪电新闻 APP 的频道节目接口（sdxw.iqilu.com/v1/app/play/program/<code>）。

    返回当天 00:00-23:59 的一整份节目单，只有今天、没有历史和未来，
    适合给山东本地频道兜住当天数据。
    """
    name = src.get("channel") or src.get("name") or "山东齐鲁"
    url = src["url"]
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            doc = json.loads(raw.decode("utf-8", "ignore"))
            infos = (doc.get("data") or {}).get("infos") or []
            progs = []
            for it in infos:
                title = (it.get("name") or "").strip()
                bt = it.get("begintime")
                if not title or not bt:
                    continue
                start = datetime.fromtimestamp(int(bt), CST)
                et = it.get("endtime")
                stop = datetime.fromtimestamp(int(et), CST) if et else start + timedelta(minutes=30)
                if stop <= start:
                    continue
                progs.append(
                    {
                        "channel": "main",
                        "start": start,
                        "stop": stop,
                        "title": title,
                        "sub": "",
                        "desc": "",
                        "category": "",
                    }
                )
            if not progs:
                raise ValueError("接口没有返回节目（可能当天还没排播）")
            return [{"id": "main", "names": [name], "icon": ""}], progs, round(len(raw) / 1024, 1)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                time.sleep(2 + attempt * 2)
    raise last_err  # type: ignore[misc]


def parse_time(raw: str) -> datetime | None:
    """支持 '20261202080000 +0800'、'20261202080000'、'2026-12-02 08:00:00 +0800'。"""
    if not raw:
        return None
    s = raw.strip()
    m = re.match(r"^(\d{14})\s*([+-]\d{4})?", s)
    if m:
        base, off = m.group(1), m.group(2)
        fmt = "%Y%m%d%H%M%S"
    else:
        m = re.match(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s*([+-]\d{4})?", s)
        if not m:
            return None
        base, off = m.group(1).replace("T", " "), m.group(2)
        fmt = "%Y-%m-%d %H:%M:%S" if len(base) > 16 else "%Y-%m-%d %H:%M"
    try:
        dt = datetime.strptime(base, fmt)
    except ValueError:
        return None
    tz = CST
    if off:
        sign = 1 if off[0] == "+" else -1
        tz = timezone(sign * timedelta(hours=int(off[1:3]), minutes=int(off[3:5])))
    return dt.replace(tzinfo=tz)


def fmt_time(dt: datetime) -> str:
    return dt.astimezone(CST).strftime("%Y%m%d%H%M%S") + " +0800"


def parse_xmltv(data: bytes):
    root = ET.fromstring(data)
    channels = []
    for ch in root.findall("channel"):
        cid = ch.get("id")
        if not cid:
            continue
        names = [(d.text or "").strip() for d in ch.findall("display-name") if (d.text or "").strip()]
        icon = ch.get("icon") or ""
        if not icon:
            icon_el = ch.find("icon")
            if icon_el is not None:
                icon = icon_el.get("src") or ""
        channels.append({"id": cid, "names": names, "icon": icon})

    progs = []
    for p in root.findall("programme"):
        cid = p.get("channel")
        start = parse_time(p.get("start") or "")
        if not cid or start is None:
            continue
        stop = parse_time(p.get("stop") or "")
        title = (p.findtext("title") or "").strip()
        if not title:
            continue
        progs.append(
            {
                "channel": cid,
                "start": start,
                "stop": stop,
                "title": title,
                "sub": (p.findtext("sub-title") or "").strip(),
                "desc": (p.findtext("desc") or "").strip(),
                "category": (p.findtext("category") or "").strip(),
            }
        )
    return channels, progs


# ---------------------------------------------------------------- 频道归一


def clean_name(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").strip()
    s = re.sub(r"[\s\u3000]+", "", s)
    # 连字符、下划线在频道名里只是排版噪声，CCTV-1 / CCTV5+-体育 都该并掉
    s = re.sub(r"[-－—–_]+", "", s)
    s = s.replace("频道", "")
    return s



def tidy_title(title: str) -> str:
    """清理付费剧场频道那种「剧名HD-《剧名》 第12集HD」「24_虎胆神鹰」的脏标题。"""
    t = unicodedata.normalize("NFKC", title or "").strip()
    m = re.match(r"^(\d{1,3})_(.+)$", t)
    if m:  # 源里把集数塞成前缀：24_虎胆神鹰
        t = f"{m.group(2).strip()} 第{int(m.group(1))}集"
    m = re.match(r"^(.+?)HD\s*[-－—]\s*(.+)$", t, re.I)
    if m and m.group(1).strip() in m.group(2):
        t = m.group(2)  # 前段只是剧名的重复，留后段
    t = t.replace("《", "").replace("》", "")
    t = re.sub(r"\s*HD$", "", t, flags=re.I)
    t = re.sub(r"[\s\u3000]+", " ", t).strip(" -－_")
    return t or title


def _same_as_channel(title: str, cid: str) -> bool:
    """标题归一化后是否就等于频道名本身（占位节目的特征）。"""
    t = re.sub(r"[\s\u3000]+", "", title or "").upper()
    c = re.sub(r"[\s\u3000]+", "", cid or "").upper()
    if not t:
        return False
    return t == c or clean_name(t) == clean_name(c)


def is_junk(cid: str) -> bool:
    """过滤掉源里混进来的录制/临时频道，例如 CCTV9-TVMAO-2026。"""
    if not cid or len(cid) > 24:
        return True
    if re.search(r"(19|20)\d{2}", cid):
        return True
    if cid.upper().endswith(("回看", "测试", "备用")):
        return True
    return False


def load_playlist(path: str) -> list:
    """读 DIYP / TVBox 的 TXT 直播源，只取「频道名,地址」里的频道名。"""
    names = []
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line or "#genre#" in line or "," not in line:
                continue
            name = line.split(",", 1)[0].strip()
            if name and name not in names:
                names.append(name)
    return names


def canon_of(raw_name: str, aliases: dict, known: set) -> str:
    """把频道名收敛成唯一的 id。全部大写、去掉空格和连字符。"""
    s = clean_name(raw_name).upper()
    if not s:
        return ""
    if s in aliases:
        return aliases[s]

    for suf in SIZE_SUFFIXES:
        if s.endswith(suf) and s[: -len(suf)] in known:
            return s[: -len(suf)]

    if s.startswith("CCTV") or s.startswith("CGTN"):
        m = CCTV_RE.match(s)
        if m:
            return "CCTV" + str(int(m.group(1)))
    return s


# ---------------------------------------------------------------- 主流程


def build(cfg: dict, out_dir: str, aliases: dict) -> int:
    sources = [s for s in cfg.get("sources", []) if s.get("enabled", True)]
    sources.sort(key=lambda s: s.get("priority", 100))
    if not sources:
        log("没有启用的 EPG 源，检查 sources.json")
        return 1

    timeout = float(cfg.get("timeout", 40))
    retries = int(cfg.get("retries", 1))
    ua = cfg.get("user_agent", DEFAULT_UA)
    min_dur = timedelta(minutes=float(cfg.get("min_programme_minutes", 1)))
    max_dur = timedelta(hours=float(cfg.get("max_programme_hours", 8)))
    min_fill = timedelta(minutes=float(cfg.get("min_fill_minutes", 1)))
    # 人工屏蔽：{"频道id": ["2026-12-04", ...]}，这些天的该频道数据整段不用，宁缺勿错
    blocked = {
        k: set(v) for k, v in (cfg.get("blocked") or {}).items() if isinstance(v, list)
    }

    parsed = []
    status = []
    for src in sources:
        name, url = src.get("name") or src["url"], src["url"]
        t0 = time.time()
        log(f"[抓取] {name}  {url}")
        try:
            if src.get("type") == "tvmao":
                channels, progs, kb = fetch_tvmao(src, timeout, ua, retries)
                parsed.append((src, channels, progs))
            elif src.get("type") == "iqilu":
                channels, progs, kb = fetch_iqilu(src, timeout, ua, retries)
                parsed.append((src, channels, progs))
            else:
                data = fetch(url, timeout, ua, retries)
                kb = round(len(data) / 1024, 1)
                channels, progs = parse_xmltv(data)
                parsed.append((src, channels, progs))
            status.append(
                {
                    "name": name,
                    "url": url,
                    "ok": True,
                    "channels": len(channels),
                    "programmes": len(progs),
                    "kb": kb,
                    "seconds": round(time.time() - t0, 1),
                }
            )
            log(f"        ok 频道 {len(channels)} / 节目 {len(progs)}  {round(time.time() - t0, 1)}s")
        except Exception as exc:  # noqa: BLE001
            status.append(
                {
                    "name": name,
                    "url": url,
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}"[:160],
                    "seconds": round(time.time() - t0, 1),
                }
            )
            log(f"        失败 {type(exc).__name__}: {exc}")

    if not parsed:
        log("所有源都抓取失败，保留上一次生成结果")
        return 2

    # 全局频道名集合，用于去掉「高清 / HD」这类后缀
    known = set()
    for _src, channels, _progs in parsed:
        for ch in channels:
            for nm in ch["names"] or [ch["id"]]:
                c = clean_name(nm).upper()
                if c:
                    known.add(c)

    # 定制清单里出现的频道（canon id），给 only_lists 的源做白名单
    list_cids = set()
    for spec in cfg.get("channel_lists", []):
        rel = spec.get("file")
        if not rel:
            continue
        path = rel if os.path.isabs(rel) else os.path.join(REPO, rel)
        if not os.path.exists(path):
            continue
        for nm in load_playlist(path):
            cid = canon_of(nm, aliases, known)
            if cid:
                list_cids.add(cid)

    # 时间窗口
    now = datetime.now(CST).replace(microsecond=0, second=0)
    window_start = now - timedelta(hours=float(cfg.get("hours_back", 12)))
    window_end = now + timedelta(days=float(cfg.get("days_ahead", 3)))

    display = {}   # id -> 展示名
    icons = {}     # id -> 台标
    raw_map = {}   # (源序号, 原始 id) -> 统一 id
    candidates = {}  # 统一 id -> [prog]

    for idx, (src, channels, progs) in enumerate(parsed):
        for ch in channels:
            nm = ch["names"][0] if ch["names"] else ch["id"]
            cid = canon_of(nm, aliases, known)
            if not cid or is_junk(cid):
                continue
            raw_map[(idx, ch["id"])] = cid
            if cid not in display:
                display[cid] = nm or cid
                if ch["icon"]:
                    icons[cid] = ch["icon"]

        only_lists = bool(src.get("only_lists"))
        # 源级频道黑名单：某些源个别频道排期整体是错的（如 sumingyd 的 CHC 三台），
        # 直接把该源的这个频道整条剔掉，让下一优先级源接管，别让它抢了首源位置
        excl = {
            canon_of(str(x), aliases, known) or str(x)
            for x in (src.get("exclude_channels") or [])
        }
        for p in progs:
            cid = raw_map.get((idx, p["channel"]))
            if not cid:
                continue
            if cid in excl:
                continue
            # only_lists 的源（体积大、频道杂）只往清单包里补数据，不进完整包
            if only_lists and cid not in list_cids:
                continue
            if p["start"] < window_start or p["start"] > window_end:
                continue
            bl = blocked.get(cid)
            if bl and p["start"].strftime("%Y-%m-%d") in bl:
                continue
            stop = p["stop"]
            if stop is None or stop <= p["start"]:
                stop = p["start"] + timedelta(minutes=30)
            # 单条节目时长离谱（串台、抓错日期）先丢掉，让后面的源补这段
            if stop - p["start"] < min_dur or stop - p["start"] > max_dur:
                continue
            if stop > window_end + timedelta(hours=6):
                stop = window_end + timedelta(hours=6)
            candidates.setdefault(cid, []).append((p["start"], stop, idx, p))

    # 以首源为主：按源优先级逐层占位，后面的源只补前面没覆盖到的空洞
    def subtract(span_start, span_stop, occupied):
        """从 [span_start, span_stop] 里刨掉已占区间，返回剩余片段。"""
        free = [(span_start, span_stop)]
        for os_, oe in occupied:
            nxt = []
            for fs, fe in free:
                if oe <= fs or os_ >= fe:
                    nxt.append((fs, fe))
                    continue
                if os_ > fs:
                    nxt.append((fs, min(os_, fe)))
                if oe < fe:
                    nxt.append((max(oe, fs), fe))
            free = nxt
            if not free:
                break
        return free

    # 人工补录：源里完全没有的时段（县级台白天/晚间播电视剧，公开 EPG 只给新闻栏目）
    # manual.json 里按 频道 -> 日期 -> [["19:55","22:20","伟大的转折"], ...]
    # 用 idx = -1 参与合并，按优先级排序时排在最前，先占位，其他源只能补它没覆盖的地方
    manual = {}
    man_path = cfg.get("manual_file") or "manual.json"
    man_path = man_path if os.path.isabs(man_path) else os.path.join(REPO, man_path)
    if os.path.exists(man_path):
        try:
            with open(man_path, encoding="utf-8") as fh:
                manual = (json.load(fh) or {}).get("channels") or {}
        except Exception as exc:  # noqa: BLE001
            log(f"[人工] manual.json 解析失败，忽略：{exc}")
    manual_count = 0
    for raw_cid, days in manual.items():
        cid = canon_of(raw_cid, aliases, known)
        if not cid or not isinstance(days, dict):
            continue
        for day, rows in days.items():
            try:
                base_day = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=CST)
            except ValueError:
                continue
            for row in rows or []:
                if not (isinstance(row, (list, tuple)) and len(row) >= 3):
                    continue
                hhmm_s, hhmm_e, title = str(row[0]), str(row[1]), str(row[2]).strip()
                try:
                    hs, ms = [int(x) for x in hhmm_s.split(":")]
                    he, me = [int(x) for x in hhmm_e.split(":")]
                except ValueError:
                    continue
                start = base_day + timedelta(hours=hs, minutes=ms)
                stop = base_day + timedelta(hours=he, minutes=me)
                if stop <= start:  # 跨零点
                    stop += timedelta(days=1)
                if not title or start < window_start or start > window_end:
                    continue
                candidates.setdefault(cid, []).append(
                    (start, stop, -1,
                     {"channel": raw_cid, "start": start, "stop": stop, "title": title,
                      "sub": "", "desc": "", "category": ""})
                )
                manual_count += 1
    if manual_count:
        log(f"[人工] manual.json 补入 {manual_count} 条")

    # 占位频道：某些源对没有真实排期的县级台，只按整点写一条「频道名」凑数
    # （SD-EPG 的 false.xml.gz 里高密/青州/诸城/寿光/安丘/昌邑/临朐/奎文就是这样，
    #  它自己的 config/false_epg_channels.json 直接叫「虚假EPG频道」）。
    # 这种数据在播放器上看着「有 EPG」，实际每条都只是频道名，比留空更误导，整条丢掉。
    placeholder_cids = []
    for cid, items in list(candidates.items()):
        if not items:
            continue
        if all(_same_as_channel(p["title"], cid) for _, _, _, p in items):
            placeholder_cids.append(cid)
            del candidates[cid]
    if placeholder_cids:
        log(f"[占位] 丢弃 {len(placeholder_cids)} 个只有频道名的假节目单：{'、'.join(placeholder_cids)}")

    # 频道级源顺序：个别频道首源给的是模板化的粗排期（天天一样、动辄 7-8 小时的大块），
    # 用 channel_sources 指定这些频道优先吃哪个源，其余源只在它没覆盖到的时段补。
    chan_src_pref = {}
    for raw_cid, names in (cfg.get("channel_sources") or {}).items():
        key = canon_of(str(raw_cid), aliases, known)
        if key and isinstance(names, list) and names:
            chan_src_pref[key] = [str(n) for n in names]
    src_name = {i: (parsed[i][0].get("name") or parsed[i][0].get("url")) for i in range(len(parsed))}

    merged = {}
    contrib = {}
    for cid, items in candidates.items():
        by_src = {}
        for start, stop, idx, p in items:
            by_src.setdefault(idx, []).append((start, stop, p))
        occupied = []
        accepted = []
        pref = chan_src_pref.get(cid)
        if pref:
            rank = {n: k for k, n in enumerate(pref)}
            idx_order = sorted(by_src, key=lambda i: (rank.get(src_name.get(i, ""), 999), i))
            if len(pref) < 99:
                log(f"[源序] {cid} 按 {' → '.join(pref)} 取数")
        else:
            idx_order = sorted(by_src)
        for idx in idx_order:
            own_last = None
            for start, stop, p in sorted(by_src[idx], key=lambda x: x[0]):
                if own_last is not None and start < own_last:
                    continue  # 同一源内部的重复条目
                own_last = stop
                for gs, ge in subtract(start, stop, occupied):
                    if ge - gs < min_fill:
                        continue  # 剩下的碎片太短，不值得填
                    accepted.append((gs, ge, p))
                    occupied.append((gs, ge))
                    contrib[idx] = contrib.get(idx, 0) + 1
        occupied.sort()
        # 相邻同标题且首尾相接的段合并成一条：跨零点兜底时常留出 23:59-00:00 这种 1 分钟碎片，
        # 播放器上会闪一下「节目已切换」再切回来
        squashed = []
        for gs, ge, p in sorted(accepted, key=lambda x: x[0]):
            if (
                squashed
                and squashed[-1][2]["title"] == p["title"]
                and timedelta(0) <= gs - squashed[-1][1] <= timedelta(minutes=1)
            ):
                s0, _e0, p0 = squashed[-1]
                squashed[-1] = (s0, ge, p0)
            else:
                squashed.append((gs, ge, p))
        merged[cid] = squashed

    # 少数频道源标题带一堆排版噪声（付费剧场：「红色使命HD-《红色使命》 第12集HD」「24_虎胆神鹰」），
    # 配置里点名才清，避免改动其他台本来正常的标题
    tidy_cids = {
        canon_of(str(x), aliases, known) or str(x)
        for x in (cfg.get("title_tidy_channels") or [])
    }
    for cid in list(merged):
        if cid in tidy_cids:
            for _s, _e, p in merged[cid]:
                p["title"] = tidy_title(p["title"])

    # 节目太少的频道多半是源里只有一两条残缺数据，留着反而让人以为 EPG 坏了
    for idx, cnt in contrib.items():
        if 0 <= idx < len(status):  # -1 是人工补录，不对应任何源
            status[idx]["used"] = cnt
    min_prog = int(cfg.get("min_programmes", 8))
    keep_ids = [cid for cid, items in merged.items() if len(items) >= min_prog]
    if not keep_ids:
        log("合并后没有任何节目，可能是时间窗口设置有问题")
        return 2

    def sort_key(cid):
        if cid.startswith("CCTV"):
            m = re.match(r"CCTV(\d+)(\+?)", cid)
            return (0, int(m.group(1)) if m else 99, cid)
        if cid.startswith("CGTN"):
            return (1, 0, cid)
        if "卫视" in cid:
            return (2, 0, cid)
        return (3, 0, cid)

    order = sorted(keep_ids, key=sort_key)

    cctv_dash = bool(cfg.get("cctv_dash_alias", True))
    alias_pairs = []  # (额外 id, 主 id)
    if cctv_dash:
        for cid in order:
            m = re.match(r"^CCTV(\d+)$", cid)
            if m:
                alias_pairs.append((f"CCTV-{m.group(1)}", cid))

    id_alias = {}
    for main_id, extras in (cfg.get("id_aliases") or {}).items():
        if not isinstance(extras, list):
            continue
        key = canon_of(main_id, aliases, known)
        if not key:
            continue
        for extra in extras:
            # 别名 id 要原样输出（播放器按 tvg-id 精确匹配），不套 clean_name，
            # 否则 "山东新闻频道" 会被归一成 "山东新闻" 而等于主 id 被丢掉。
            # 带空格的英文 id（"TVBS HD"）有两种写法习惯，原样和去空格大写各出一个；
            # 中文名的去空格大写版等于原名，不会重复
            raw = str(extra).strip()
            variants = [raw]
            squeezed = re.sub(r"\s+", "", raw).upper()
            if squeezed != raw:
                variants.append(squeezed)
            for ex in variants:
                if ex and ex != key and ex not in id_alias.get(key, []):
                    id_alias.setdefault(key, []).append(ex)

    def tv_root():
        tv = ET.Element("tv")
        tv.set("date", now.strftime("%Y%m%d%H%M%S") + " +0800")
        tv.set("generator-info-name", "qdpdwjx/epg (multi-source merge)")
        tv.set("generator-info-url", "https://github.com/qdpdwjx/epg")
        tv.set("source-info-name", "epg.pw / 112114 / 51zmt")
        return tv

    def add_channel(tv, out_id, cid, name=None):
        ch = ET.SubElement(tv, "channel", id=out_id)
        first = name or display.get(cid, cid)
        ET.SubElement(ch, "display-name").text = first
        # 官方全称和常用简称都写进去，DIYP 这类按 display-name 匹配的播放器才认得
        if out_id and out_id != first:
            ET.SubElement(ch, "display-name").text = out_id
        if icons.get(cid):
            ET.SubElement(ch, "icon", src=icons[cid])


    def add_prog(tv, target, start, stop, p):
        pr = ET.SubElement(
            tv,
            "programme",
            start=fmt_time(start),
            stop=fmt_time(stop),
            channel=target,
        )
        ET.SubElement(pr, "title", lang="zh").text = p["title"]
        if p["sub"] and len(p["sub"]) <= 80:
            ET.SubElement(pr, "sub-title", lang="zh").text = p["sub"]
        desc = p["desc"].replace("\n", " ").strip()
        if desc and desc != p["title"]:
            ET.SubElement(pr, "desc", lang="zh").text = desc[:200]
        if p["category"] and len(p["category"]) <= 20:
            ET.SubElement(pr, "category", lang="zh").text = p["category"]

    def make_tree(ids, with_alias: bool):
        tv = tv_root()
        extra = {}
        if with_alias:
            for extra_id, main_id in alias_pairs:
                if main_id in set(ids):
                    extra.setdefault(main_id, []).append(extra_id)
        for cid in ids:
            add_channel(tv, cid, cid)
            for eid in extra.get(cid, []) + id_alias.get(cid, []):
                add_channel(tv, eid, cid)
        for cid in ids:
            for target in [cid] + extra.get(cid, []) + id_alias.get(cid, []):
                for start, stop, p in merged[cid]:
                    add_prog(tv, target, start, stop, p)
        return tv

    def make_list_tree(entries):
        """entries: [(原始频道名, 内部 id)]，id 用清单里的原名字，保证播放器按名字能对上。"""
        tv = tv_root()
        for out_id, cid in entries:
            seen = []
            for t in [out_id, cid] + id_alias.get(cid, []):
                if t in seen:
                    continue
                seen.append(t)
                add_channel(tv, t, cid, name=out_id if t == out_id else None)
        for out_id, cid in entries:
            seen = []
            for target in [out_id, cid] + id_alias.get(cid, []):
                if target in seen:
                    continue
                seen.append(target)
                for start, stop, p in merged[cid]:
                    add_prog(tv, target, start, stop, p)
        return tv

    def dump(tree, path, compress: bool):
        body = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
        if compress:
            with gzip.GzipFile(path, "wb", compresslevel=9, mtime=0) as fh:
                fh.write(body)
        else:
            with open(path, "wb") as fh:
                fh.write(body)
        return len(body), os.path.getsize(path)

    os.makedirs(out_dir, exist_ok=True)
    outputs = []

    full_tree = make_tree(order, True)
    raw_bytes, _ = dump(full_tree, os.path.join(out_dir, "epg.xml"), False)
    _raw, gz_bytes = dump(full_tree, os.path.join(out_dir, "epg.xml.gz"), True)
    outputs.append({"file": "epg.xml.gz", "channels": len(order), "raw_mb": round(raw_bytes / 1048576, 2), "gz_mb": round(gz_bytes / 1048576, 2)})
    log(f"[输出] epg.xml.gz  频道 {len(order)}  {round(raw_bytes/1048576,2)}MB -> {round(gz_bytes/1048576,2)}MB")

    mini_ids = [
        cid
        for cid in order
        if cid.startswith("CCTV")
        or cid.startswith("CGTN")
        or "卫视" in cid
        or cid in MINI_EXTRA
    ]
    if not mini_ids:
        mini_ids = order[:50]
    mini_tree = make_tree(mini_ids, False)
    m_raw, _ = dump(mini_tree, os.path.join(out_dir, "epg-mini.xml"), False)
    _mr, m_gz = dump(mini_tree, os.path.join(out_dir, "epg-mini.xml.gz"), True)
    outputs.append({"file": "epg-mini.xml.gz", "channels": len(mini_ids), "raw_mb": round(m_raw / 1048576, 2), "gz_mb": round(m_gz / 1048576, 2)})
    log(f"[输出] epg-mini.xml.gz  频道 {len(mini_ids)}  {round(m_raw/1048576,2)}MB -> {round(m_gz/1048576,2)}MB")

    # 频道对照表，方便把 m3u 的 tvg-id 对齐
    with open(os.path.join(out_dir, "channels.txt"), "w", encoding="utf-8") as fh:
        fh.write("# tvg-id\tdisplay-name\tprogrammes\n")
        for cid in order:
            fh.write(f"{cid}\t{display.get(cid, cid)}\t{len(merged[cid])}\n")

    # ---- 定制清单：只输出某份直播源里出现过的频道，id 用清单原名字
    list_infos = []
    for spec in cfg.get("channel_lists", []):
        rel = spec.get("file")
        if not rel:
            continue
        path = rel if os.path.isabs(rel) else os.path.join(REPO, rel)
        if not os.path.exists(path):
            log(f"[清单] 跳过 {rel}：文件不存在")
            continue
        names = load_playlist(path)
        entries, missing = [], []
        seen_cid = set()
        for nm in names:
            cid = canon_of(nm, aliases, known)
            if cid and merged.get(cid):
                entries.append((nm, cid))
                seen_cid.add(cid)
            else:
                missing.append(nm)
        # 清单外的补充频道：清单本身没写、但播放器列表里有的台（如海峡卫视），
        # 跟着清单包一起出 EPG，不计入命中/缺口统计
        extra_added = []
        for nm in spec.get("extra_channels") or cfg.get("list_extra_channels") or []:
            cid = canon_of(str(nm), aliases, known)
            if cid and merged.get(cid) and cid not in seen_cid:
                entries.append((str(nm), cid))
                seen_cid.add(cid)
                extra_added.append(str(nm))
        if extra_added:
            log(f"[清单] {rel} 额外补入 {'、'.join(extra_added)}")
        if not entries:
            log(f"[清单] {rel} 一条也没匹配上")
            continue
        prefix = spec.get("output") or "epg-custom"
        tree = make_list_tree(entries)
        l_raw, _ = dump(tree, os.path.join(out_dir, prefix + ".xml"), False)
        _lr, l_gz = dump(tree, os.path.join(out_dir, prefix + ".xml.gz"), True)
        with open(os.path.join(out_dir, prefix + "-channels.txt"), "w", encoding="utf-8") as fh:
            fh.write("# 清单频道名\t匹配到的内部 id\t节目数\n")
            for out_id, cid in entries:
                fh.write(f"{out_id}\t{cid}\t{len(merged[cid])}\n")
        list_infos.append(
            {
                "name": spec.get("name") or prefix,
                "file": rel,
                "output": prefix + ".xml.gz",
                "total": len(names),
                "matched": len(entries) - len(extra_added),
                "missing": len(missing),
                "missing_names": missing,
                "extra_names": extra_added,
                "gz_mb": round(l_gz / 1048576, 2),
            }
        )
        outputs.append({"file": prefix + ".xml.gz", "channels": len(entries), "raw_mb": round(l_raw / 1048576, 2), "gz_mb": round(l_gz / 1048576, 2)})
        log(f"[清单] {prefix}.xml.gz  清单 {len(names)} 个 / 命中 {len(entries)} / 缺 {len(missing)}  {round(l_raw/1048576,2)}MB -> {round(l_gz/1048576,2)}MB")

    total_progs = sum(len(v) for v in merged.values())
    status_doc = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "+0800",
        "window": [window_start.strftime("%Y-%m-%d %H:%M"), window_end.strftime("%Y-%m-%d %H:%M")],
        "channels": len(order),
        "programmes": total_progs,
        "outputs": outputs,
        "sources": status,
        "channel_lists": list_infos,
        "placeholder_channels": placeholder_cids,
    }
    with open(os.path.join(out_dir, "status.json"), "w", encoding="utf-8") as fh:
        json.dump(status_doc, fh, ensure_ascii=False, indent=2)

    copy_playlists(out_dir)

    write_index(out_dir, status_doc, order, display)
    log(f"[完成] 频道 {len(order)} / 节目 {total_progs}")
    return 0


def copy_playlists(out_dir: str) -> None:
    """把 playlist 下的 m3u 原样拷进产物目录，方便直接订阅（TXT 源不拷）。"""
    src_dir = os.path.join(REPO, "playlist")
    if not os.path.isdir(src_dir):
        return
    for name in sorted(os.listdir(src_dir)):
        if name.lower().endswith((".m3u", ".m3u8")):
            shutil.copyfile(os.path.join(src_dir, name), os.path.join(out_dir, name))
            log(f"[清单] 拷贝 {name} 进产物目录")


def write_index(out_dir: str, st: dict, order, display) -> None:
    JSD_GH = "qdpdwjx/XX@dist"
    rows = "\n".join(
        f"      <tr><td>{s['name']}</td><td class='{'ok' if s['ok'] else 'bad'}'>"
        f"{'成功' if s['ok'] else '失败'}</td><td>{s.get('channels','-')}</td>"
        f"<td>{s.get('programmes','-')}</td><td>{s.get('kb','-')} KB</td>"
        f"<td>{s.get('seconds','-')} s</td><td class='err'>{s.get('error','')}</td></tr>"
        for s in st["sources"]
    )
    cards = []
    for info in st.get("channel_lists", []):
        prefix = info["output"].replace(".xml.gz", "")
        miss = "、".join(info.get("missing_names", [])[:12])
        more = "（只列前 12 个）" if info.get("missing", 0) > 12 else ""
        cards.append(
            f'  <div class="card">\n'
            f'    <h2>按清单出包 · {info["name"]}</h2>\n'
            f'    <p>订阅：<a href="{info["output"]}">{info["output"]}</a>'
            f' · 对照表：<a href="{prefix}-channels.txt">{prefix}-channels.txt</a></p>\n'
            f'    <p>国内加速：<a href="https://fastly.jsdelivr.net/gh/{JSD_GH}/{info["output"]}">'
            f'fastly.jsdelivr.net/gh/{JSD_GH}/{info["output"]}</a></p>\n'
            f'    <p>备用加速：<a href="https://gcore.jsdelivr.net/gh/{JSD_GH}/{info["output"]}">'
            f'gcore.jsdelivr.net/gh/{JSD_GH}/{info["output"]}</a></p>\n'
            f'    <p>清单 {info["total"]} 个频道，命中 {info["matched"]} 个；'
            f'无节目数据 {info["missing"]} 个{("：" + miss + more) if miss else ""}</p>\n'
            f'  </div>'
        )
    list_card = "\n".join(cards)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EPG 订阅地址</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; padding:32px 20px; background:#0f1115; color:#e6e6e6;
         font:15px/1.7 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }}
  h1 {{ font-size:22px; margin:0 0 6px; }}
  .sub {{ color:#8b93a1; margin-bottom:24px; font-size:13px; }}
  .card {{ background:#171a21; border:1px solid #232833; border-radius:10px;
          padding:16px 18px; margin-bottom:16px; }}
  .card h2 {{ font-size:15px; margin:0 0 10px; color:#cdd3de; font-weight:600; }}
  a {{ color:#6ea8fe; text-decoration:none; word-break:break-all; }}
  code {{ background:#0f1115; padding:2px 6px; border-radius:4px; color:#c9d1d9; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th,td {{ text-align:left; padding:6px 8px; border-bottom:1px solid #232833; }}
  .ok {{ color:#3fb950; }} .bad {{ color:#f85149; }} .err {{ color:#8b93a1; font-size:12px; }}
  .grid {{ display:flex; gap:14px; flex-wrap:wrap; }}
  .kpi {{ flex:1; min-width:120px; }}
  .kpi b {{ display:block; font-size:24px; color:#e6e6e6; }}
  .kpi span {{ color:#8b93a1; font-size:12px; }}
</style>
</head>
<body>
  <h1>EPG 节目单</h1>
  <div class="sub">生成于 {st['generated_at']}（UTC+8）· 时间窗口 {st['window'][0]} → {st['window'][1]}</div>

  <div class="card grid">
    <div class="kpi"><b>{st['channels']}</b><span>频道</span></div>
    <div class="kpi"><b>{st['programmes']}</b><span>节目条目</span></div>
    <div class="kpi"><b>{st['outputs'][0]['gz_mb']} MB</b><span>完整包 (gz)</span></div>
    <div class="kpi"><b>{st['outputs'][1]['gz_mb']} MB</b><span>精简包 (gz)</span></div>
  </div>

  <div class="card">
    <h2>订阅地址</h2>
    <p>完整包：<a href="epg.xml.gz">epg.xml.gz</a> · <a href="epg.xml">epg.xml</a>（未压缩，体积大）</p>
    <p>国内加速（Pages 抽风时按 fastly → gcore 降级）：<br>
      <a href="https://fastly.jsdelivr.net/gh/{JSD_GH}/epg.xml.gz">https://fastly.jsdelivr.net/gh/{JSD_GH}/epg.xml.gz</a><br>
      <a href="https://gcore.jsdelivr.net/gh/{JSD_GH}/epg.xml.gz">https://gcore.jsdelivr.net/gh/{JSD_GH}/epg.xml.gz</a>（备用，缓存刷新最慢）</p>
    <p>精简包（央视+卫视，弱设备推荐）：<a href="epg-mini.xml.gz">epg-mini.xml.gz</a> · <a href="epg-mini.xml">epg-mini.xml</a></p>
    <p>频道对照表：<a href="channels.txt">channels.txt</a> · 生成状态：<a href="status.json">status.json</a></p>
  </div>
{list_card}

  <div class="card">
    <h2>数据源</h2>
    <table>
      <tr><th>源</th><th>状态</th><th>频道</th><th>节目</th><th>大小</th><th>耗时</th><th>错误</th></tr>
{rows}
    </table>
  </div>

  <div class="card">
    <h2>在 TVBox / DIYP 里怎么填</h2>
    <p>TVBox 配置：<code>"epg": "https://你的域名/epg.xml.gz"</code></p>
    <p>DIYP：EPG 接口填 <code>https://你的域名/epg.xml.gz</code></p>
    <p>m3u 头部：<code>#EXTM3U x-tvg-url="https://你的域名/epg.xml.gz"</code></p>
  </div>
</body>
</html>
"""
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(html)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(REPO, "sources.json"))
    ap.add_argument("--aliases", default=os.path.join(REPO, "aliases.json"))
    ap.add_argument("--out", default=os.path.join(REPO, "public"))
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    aliases = {}
    if os.path.exists(args.aliases):
        with open(args.aliases, encoding="utf-8") as fh:
            for k, v in json.load(fh).items():
                if isinstance(v, str) and k.strip():
                    aliases[clean_name(k).upper()] = v.upper()
    return build(cfg, args.out, aliases)


if __name__ == "__main__":
    sys.exit(main())

