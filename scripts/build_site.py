#!/usr/bin/env python3
"""data/ の JSON から、静的なサイト一式を site/ に生成する。

使い方（プロジェクトのフォルダ直下で実行）:
    python3 scripts/build_site.py                 # data/ を読んで site/ に出力
    python3 scripts/build_site.py --out DIR

リンクは相対パスだけなので、site/index.html をダブルクリックして開いても見られる。
公開するときは site/ の中身をそのままホスティング先に置く。
見た目と動きは templates/（page.html、style.css、app.js）にある。
サイト名と公開URLは data/site.json。公開URLが空の間は canonical と sitemap.xml を出さない。

載せる動画は、判定が auto または confirmed のものだけ。標準ライブラリだけで動く。

データ提供 / Data provided by Holodex: https://holodex.net
ライセンスへの言及と保証の免責は、リポジトリの NOTICE を参照
（https://docs.holodex.net/#section/LICENSE）。
"""
import argparse
import html
import json
import re
import shutil
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"
MARKER = ".generated-by-build_site"
PUBLISHED = ("auto", "confirmed")
JST = timezone(timedelta(hours=9))
RECENT_EVENTS = 6
RECENT_VIDEOS = 10
WD = "月火水木金土日"
HOME_TAGLINE = "サーバー企画・大会・常設ホロ鯖のライブ配信まとめ"
FRAMES = {"server": "サーバー企画", "tournament": "大会・対抗戦", "permanent": "常設ホロ鯖"}

# 絞り込みボタンの並び。(id, 表示名, Holodexのgroupの先頭一致・小文字)
GROUPS = [
    ("g0", "0期生", "0th generation"),
    ("g1", "1期生", "1st generation"),
    ("g2", "2期生", "2nd generation"),
    ("gamers", "ゲーマーズ", "gamers"),
    ("g3", "3期生", "3rd generation"),
    ("g4", "4期生", "4th generation"),
    ("g5", "5期生", "5th generation"),
    ("holox", "holoX", "6th generation"),
    ("regloss", "ReGLOSS", "dev_is regloss"),
    ("flowglow", "FLOW GLOW", "dev_is flow glow"),
    ("asobi", "アソビ★まわり隊!", "asobi"),
    ("en", "EN", "english"),
    ("id", "ID", "indonesia"),
]
GROUP_LABEL = {gid: label for gid, label, _ in GROUPS}
GROUP_ORDER = {gid: i for i, (gid, _, _) in enumerate(GROUPS)}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def read(path: Path, default=None):
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def group_of(info):
    """対象外(Misc/Official/holo-n/CN/Holostars/mekPark/不明)は None。"""
    g = ((info or {}).get("group") or "").lower()
    for gid, _, prefix in GROUPS:
        if g.startswith(prefix):
            return gid
    return None


def display_name(name, ja):
    if name in ja:
        return ja[name]
    m = re.match(r"^(.*?) (?:\(Sub\)|SubCh\.)$", name)
    if m and m.group(1) in ja:
        return ja[m.group(1)] + "（サブ）"
    return name


def day(s):
    return date.fromisoformat(s) if s else None


def period(e) -> str:
    """企画の開催期間の表示。開催日が飛び飛びの企画（days）は日付を並べる。"""
    days = [day(x) for x in e.get("days", []) if day(x) >= (e["d_start"] or date.min)]
    if not days:
        return span(e["d_start"], e["d_end"])
    return "、".join(md(d) if i == 0 or d.year != days[i - 1].year else f"{d.month}月{d.day}日"
                    for i, d in enumerate(days))


def md(d: date) -> str:
    return f"{d.year}年{d.month}月{d.day}日"


def span(a: date, b: date) -> str:
    if b is None:
        return f"{md(a)} 〜"
    if a == b:
        return md(a)
    tail = f"{b.month}月{b.day}日" if a.year == b.year else md(b)
    return f"{md(a)} 〜 {tail}"


# ---------- データ ----------

def load(data_dir: Path):
    ev = read(data_dir / "events.json")
    videos = read(data_dir / "videos.json")["videos"]
    chmap = read(data_dir / "channels.json")["channels"]
    ja = read(data_dir / "names_ja.json")["names"]
    extra = read(data_dir / "extra_groups.json", {"extra_groups": {}})["extra_groups"]

    talents, pub, skipped = {}, [], 0
    for vid, r in videos.items():
        ids = [e for e, st in r["events"].items() if st in PUBLISHED]
        if not ids:
            continue
        cid = r.get("channel_id")
        grp = group_of(chmap.get(cid))
        if grp is None:
            skipped += 1
            continue
        t = talents.get(cid)
        if t is None:
            groups = [grp] + [g for g in extra.get(cid, []) if g != grp and g in GROUP_LABEL]
            t = talents[cid] = {
                "id": cid, "name": display_name(r.get("channel_name") or "不明", ja),
                "group": grp, "groups": groups, "by_event": {},
            }
        when = datetime.fromisoformat(
            (r.get("start_actual") or r["available_at"]).replace("Z", "+00:00")).astimezone(JST)
        pub.append({"id": vid, "title": r.get("title") or "", "talent": t, "when": when,
                    "day": when.date(), "events": ids, "minutes": round((r.get("duration") or 0) / 60), "actual": int(bool(r.get("start_actual"))), "topic": (r.get("topic_id") or "").lower(),
                    "prep": set(r.get("prep", []))})
    pub.sort(key=lambda v: v["when"], reverse=True)

    # サーバー企画などに載る配信は、常設ホロ鯖には重ねて載せない
    permanent = {e["id"] for e in ev["events"] if e.get("frame") == "permanent"}
    for v in pub:
        if any(i not in permanent for i in v["events"]):
            v["events"] = [i for i in v["events"] if i not in permanent]

    events = []
    for e in ev["events"]:
        vs = [v for v in pub if e["id"] in v["events"]]
        start = day(e.get("start"))
        end = day(e.get("end"))
        prep = day(e.get("prep_start"))
        events.append(dict(e, vids=vs, d_start=start, d_end=end, d_prep=prep))
    events.sort(key=lambda e: (e["d_start"] or date.min, e["id"]), reverse=True)
    for e in events:
        for v in e["vids"]:
            v["talent"]["by_event"].setdefault(e["id"], []).append(v)
    return ev["games"], events, pub, talents, skipped


def latest(vs):
    """配信の最新の日付（sitemap の lastmod 用）。無ければ None。"""
    return max((v["day"] for v in vs), default=date.min).isoformat() if vs else None


def is_prep(v, e) -> bool:
    """準備の配信か。開始日より前の配信か、確認のときに「準備として載せる」を選んだ配信。"""
    return (bool(e["d_start"]) and v["day"] < e["d_start"]) or e["id"] in v["prep"]


def hours_text(minutes) -> str:
    """分を「時間」の数字にする。100時間以上は整数、それ未満は小数1桁。"""
    h = minutes / 60
    return f"{h:,.0f}" if h >= 100 else f"{h:.1f}"


TOTAL_NOTE = ("合計時間は、配信の長さを足したものです。同じタレントの配信が重なった時間も、それぞれ数えています。"
              "確認待ちの配信は含みません。")


def talent_totals(vs, root, e=None, link=True) -> str:
    """タレントごとの、配信の本数と合計時間の表（合計時間の長い順）。e があれば「うち準備」も出す。"""
    by = {}
    for v in vs:
        r = by.setdefault(v["talent"]["id"], {"t": v["talent"], "n": 0, "m": 0, "p": 0})
        r["n"] += 1
        r["m"] += v["minutes"]
        r["p"] += v["minutes"] if e is not None and is_prep(v, e) else 0
    if not by:
        return ""
    rows = sorted(by.values(), key=lambda r: (-r["m"], talent_sort(r["t"])))
    top = max(r["m"] for r in rows) or 1
    show_prep = e is not None and any(r["p"] for r in rows)
    body = ""
    for r in rows:
        t = r["t"]
        name = f'<a href="{root}talents/{esc(t["id"])}/index.html">{esc(t["name"])}</a>' if link else esc(t["name"])
        body += (f'<tr style="--p:{r["m"] / top * 100:.1f}%"><td>{name} <span class="mu">{esc(GROUP_LABEL[t["group"]])}</span></td>'
                 f'<td class="num">{r["n"]}</td><td class="num">{hours_text(r["m"])}</td>'
                 + (f'<td class="num">{hours_text(r["p"]) if r["p"] else "–"}</td>' if show_prep else "")
                 + f'<td class="bc"><i class="tbar" style="width:{r["m"] / top * 100:.1f}%" aria-hidden="true"></i></td></tr>')
    total_m = sum(r["m"] for r in rows)
    foot = (f'<tr><td>合計（{len(rows)}人）</td><td class="num">{sum(r["n"] for r in rows)}</td>'
            f'<td class="num">{hours_text(total_m)}</td>'
            + (f'<td class="num">{hours_text(sum(r["p"] for r in rows))}</td>' if show_prep else "")
            + "<td></td></tr>")
    return ('<div class="wide-sm"><table class="tot"><thead><tr><th>タレント</th><th class="num">本数</th>'
            '<th class="num">合計時間<br><span class="mu">（時間）</span></th>'
            + ('<th class="num">うち準備<br><span class="mu">（時間）</span></th>' if show_prep else "")
            + f'<th class="bc"></th></tr></thead><tbody>{body}</tbody><tfoot>{foot}</tfoot></table></div>'
            f'<p class="note">{TOTAL_NOTE}</p>')


def talent_sort(t):
    return (GROUP_ORDER[t["group"]], t["name"].lower())


# ---------- HTML の部品 ----------

class Site:
    def __init__(self, conf, out: Path):
        self.title = conf["title"]
        self.base = conf.get("base_url", "").strip()
        if self.base and not self.base.endswith("/"):
            self.base += "/"
        self.contact = conf.get("contact_x", "")
        self.google_verification = conf.get("google_site_verification", "")
        self.out = out
        self.tpl = Template((TEMPLATES / "page.html").read_text(encoding="utf-8"))
        self.updated = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
        self.urls = []

    def url(self, rel: str) -> str:
        return self.base + urllib.parse.quote(re.sub(r"index\.html$", "", rel))

    def page(self, rel: str, title: str, desc: str, body: str, crumbs=(), scripts=(),
             label=None, noindex=False, lastmod=None):
        """rel は出力先の相対パス。crumbs は [(名前, 相対パス)]（自分より上の階層）。
        label はパンくずの最後の名前（既定は title）。noindex は検索結果に出さないページ
        （中身を JS で描く同時間帯ビュー）。lastmod は sitemap.xml の最終更新日（YYYY-MM-DD）。"""
        root = "../" * rel.count("/")
        trail = [("トップ", "index.html"), *crumbs]
        seo = ""
        if rel != "index.html":
            links = " › ".join(f'<a href="{root}{p}">{esc(n)}</a>' for n, p in trail)
            body = f'<div class="crumb">{links} › {esc(label or title)}</div>\n{body}'
        if self.base:
            seo = (f'<link rel="canonical" href="{esc(self.url(rel))}">\n'
                   f'<meta property="og:url" content="{esc(self.url(rel))}">')
            if rel != "index.html":
                items = [{"@type": "ListItem", "position": i + 1, "name": n, "item": self.url(p)}
                         for i, (n, p) in enumerate([*trail, (label or title, rel)])]
                ld = json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList",
                                 "itemListElement": items}, ensure_ascii=False).replace("<", "\\u003c")
                seo += f'\n<script type="application/ld+json">{ld}</script>'
            else:
                site_ld = json.dumps({"@context": "https://schema.org", "@type": "WebSite", "name": self.title,
                                      "url": self.url(rel), "inLanguage": "ja", "description": desc},
                                     ensure_ascii=False).replace("<", "\\u003c")
                seo += f'\n<script type="application/ld+json">{site_ld}</script>'
            if not noindex:
                self.urls.append((self.url(rel), lastmod))
        if rel == "index.html" and self.google_verification:
            seo += f'\n<meta name="google-site-verification" content="{esc(self.google_verification)}">'
        if noindex:
            seo += '\n<meta name="robots" content="noindex,follow">'
        full = f"{self.title} - {HOME_TAGLINE}" if rel == "index.html" else f"{title} - {self.title}"
        text = self.tpl.substitute(
            title=esc(full), description=esc(desc), site_title=esc(self.title), seo=seo, root=root,
            body=body, updated=self.updated,
            scripts="\n".join(f'<script src="{esc(s)}"></script>' for s in scripts))
        self.write(rel, text)

    def write(self, rel: str, text: str):
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def video_item(v, root, events=None, show_talent=True, prep=False):
    url = f"https://www.youtube.com/watch?v={esc(v['id'])}"
    meta = []
    if show_talent:
        t = v["talent"]
        meta.append(f'<a href="{root}talents/{esc(t["id"])}/index.html">{esc(t["name"])}</a>')
    meta.append(f'{v["when"]:%Y-%m-%d %H:%M}')
    tags = ' <span class="prep">準備</span>' if prep else ""
    for e in events or []:
        tags += f' <a class="tag" href="{root}events/{esc(e["id"])}/index.html">{esc(e["ja"])}</a>'
    return (f'<li class="item"><a href="{url}" target="_blank" rel="noopener">'
            f'<img src="https://i.ytimg.com/vi/{esc(v["id"])}/mqdefault.jpg" alt="" loading="lazy" width="192" height="108"></a>'
            f'<div><a class="t" href="{url}" target="_blank" rel="noopener">{esc(v["title"])}</a>'
            f'<div class="m">{" ・ ".join(meta)}{tags}</div></div></li>')


def event_card(e, games, root=""):
    n = len(e["vids"])
    people = len({v["talent"]["id"] for v in e["vids"]})
    stat = (f'<div class="c">{n}本 ・ {people}人 ・ {hours_text(sum(v["minutes"] for v in e["vids"]))}時間</div>'
            if n else '<div class="z">配信が見つかっていません</div>')
    thumb = ""
    if n:
        # vids は新しい順。話題が企画のゲームになっている配信を優先する
        v = next((v for v in e["vids"] if v["topic"] in games[e["game"]]["topics"]), e["vids"][0])
        thumb = (f'<img class="cv" src="https://i.ytimg.com/vi/{esc(v["id"])}/mqdefault.jpg" '
                 f'alt="" loading="lazy" width="320" height="180">')
        stat += f'<div class="by">画像: {esc(v["talent"]["name"])}の配信</div>'
    return (f'<a class="card" href="{root}events/{esc(e["id"])}/index.html">{thumb}<div class="n">{esc(e["ja"])}</div>'
            f'<div class="e">{esc(games[e["game"]]["ja"])} ・ {esc(period(e))}</div>{stat}</a>')


def chips(talents, target=None, bar_id=None):
    regs = sorted({g for t in talents for g in t["groups"]}, key=GROUP_ORDER.get)
    buttons = '<button class="chip" type="button" data-group="all" aria-pressed="true">すべて</button>' + "".join(
        f'<button class="chip" type="button" data-group="{r}" aria-pressed="false">{esc(GROUP_LABEL[r])}</button>'
        for r in regs)
    attr = f' id="{bar_id}"' if bar_id else f' data-filter-rows="{target}"'
    return f'<div class="bar"{attr}><span class="note">グループ:</span>{buttons}</div>'


# ---------- 各ページ ----------

EVENTS_HOME = ("サーバー企画", "events/index.html")
TOURNAMENTS_HOME = ("大会・対抗戦", "tournaments/index.html")
SERVERS_HOME = ("常設ホロ鯖", "servers/index.html")
HOMES = {"server": EVENTS_HOME, "tournament": TOURNAMENTS_HOME}
MATRIX = {"server": "matrix/index.html", "tournament": "matrix/tournaments/index.html"}


def in_frame(events, pub, frame):
    """(その大枠の企画, その配信)。events の並び(新しい順)は保つ。"""
    es = [e for e in events if e.get("frame") == frame]
    ids = {e["id"] for e in es}
    return es, [v for v in pub if any(i in ids for i in v["events"])]


def recent_videos(videos, events, root):
    by_id = {e["id"]: e for e in events}
    items = "".join(video_item(v, root, [by_id[i] for i in v["events"] if i in by_id]) for v in videos[:RECENT_VIDEOS])
    return f'<h2>新しい配信</h2><ul class="list grid">{items}</ul>'


def build_top(site, games, events, pub):
    """最初の画面: どの大枠を見るかを選ぶ。"""
    def choice(frame, home, text):
        es, videos = in_frame(events, pub, frame)
        unit = "つの鯖" if frame == "permanent" else "件"
        return (f'<a class="card choice" href="{home[1]}"><div class="n">{esc(home[0])} →</div><div class="e">{esc(text)}</div>'
                f'<div class="c">{len(es)}{unit} ・ {len(videos)}本</div></a>')

    body = (f"<h1>{esc(site.title)}</h1>"
            '<p class="sub">ホロライブ（JP・EN・ID）のタレントのYouTubeライブ配信をまとめた非公式のファンサイトです。'
            'ホロスターズの配信は含みません。</p><h2>どれを見ますか</h2><div class="choices">'
            + choice("server", EVENTS_HOME, "マイクラ・ARK・RUST・GTAなどの企画を、企画ごと・タレントごとに見る")
            + choice("tournament", TOURNAMENTS_HOME, "お正月CUP・ホロライブ甲子園などの大会や対抗戦を見る")
            + choice("permanent", SERVERS_HOME, "企画ではない、ふだんのホロ鯖の配信を、鯖ごと・年ごと・日ごとに見る")
            + '</div><p class="note" style="margin-top:16px"><a href="matrix/index.html">誰がどの企画に参加したか（参加表） →</a></p>'
            + '<h2>このサイトでできること</h2><div class="prose"><ul>'
              '<li>マイクラ、ARK、RUST、GTA などのサーバー企画ごとに、参加したタレントと配信を一覧できます。</li>'
              '<li>お正月CUP やホロライブ甲子園などの大会・対抗戦の配信をまとめています。</li>'
              '<li>企画ではない、ふだんのホロ鯖（初期サーバー・旧ホロ鯖・新ホロ鯖）の配信を、年ごと・日ごとに見られます。</li>'
              '<li>日ごとの「同時間帯ビュー」で、同じ時間に誰が配信していたかが分かります。</li></ul></div>')
    site.page("index.html", site.title,
              "ホロライブのサーバー企画、大会・対抗戦、常設ホロ鯖のYouTubeライブ配信を、企画別・タレント別にまとめた非公式ファンサイト。",
              body, lastmod=latest(pub))


def build_frame_home(site, games, events, pub, frame):
    """サーバー企画、大会・対抗戦の入口。"""
    name, rel = HOMES[frame]
    es, videos = in_frame(events, pub, frame)
    root = "../"
    today = datetime.now(JST).date()
    upcoming = [e for e in es if (e["d_prep"] or e["d_start"]) > today]
    live = [e for e in es
            if (e["d_prep"] or e["d_start"]) <= today and (e["d_end"] is None or today <= e["d_end"])]
    cards = lambda xs: f'<div class="cards">{"".join(event_card(e, games, root) for e in xs)}</div>'
    body = f"<h1>{esc(name)}</h1>" + recent_videos(videos, es, root)
    if live:
        body += "<h2>開催中の企画</h2>" + cards(live)
    if upcoming:
        body += "<h2>開催予定</h2>" + cards(upcoming)
    body += "<h2>最近の企画</h2>" + cards([e for e in es if e not in live and e not in upcoming][:RECENT_EVENTS])
    body += '<h2 id="list">ゲーム別の企画一覧</h2>'
    for gid, g in games.items():
        xs = [e for e in es if e["game"] == gid]
        if xs:
            body += f'<h3 id="game-{esc(gid)}">{esc(g["ja"])} <span class="mu">（{len(xs)}件）</span></h3>' + cards(xs)
    site.page(rel, name, f"ホロライブの{name}{len(es)}件の一覧。ゲーム別・企画別にYouTubeライブ配信をまとめています。", body,
              lastmod=latest(videos))


def build_servers_home(site, games, events, pub):
    perms, pm_pub = in_frame(events, pub, "permanent")
    body = ("<h1>常設ホロ鯖</h1>" f'<p class="note">{PERMANENT_NOTE}</p>'
            + recent_videos(pm_pub, perms, "../")
            + f'<h2>鯖ごとに見る</h2><div class="cards">{"".join(event_card(e, games, "../") for e in perms)}</div>')
    site.page(SERVERS_HOME[1], SERVERS_HOME[0],
              "ホロライブの常設ホロ鯖（初期サーバー・旧ホロ鯖・新ホロ鯖）のマイクラ配信を、鯖ごと・年ごと・日ごとにまとめています。", body,
              lastmod=latest(pm_pub))


def check_note(e) -> str:
    k = e.get("check")
    if not k:
        return '<span class="mu">公式の告知は未確認です。非公式の情報と、集めた配信をもとにしています。</span>'
    label = "公式サイト" if k["level"] == "official" else "タレントの配信の概要欄"
    return (f'<a href="{esc(k["url"])}" target="_blank" rel="noopener">{label}</a>'
            f' <span class="mu">（確認できた内容: {esc(k["what"])}）</span>')


def build_event(site, games, e):
    eid, game = e["id"], games[e["game"]]["ja"]
    people = sorted({v["talent"]["id"]: v["talent"] for v in e["vids"]}.values(), key=talent_sort)
    facts = [("ゲーム", esc(game)), ("開催期間", esc(period(e)))]
    if e.get("en"):
        facts.insert(0, ("英語名", esc(e["en"])))
    if e["d_prep"] and e["d_prep"] < e["d_start"]:
        facts.append(("準備期間", esc(e.get("prep_note") or span(e["d_prep"], e["d_start"] - timedelta(days=1)))))
    if e.get("host"):
        facts.append(("主催", esc(e["host"])))
    if e.get("hashtags"):
        facts.append(("ハッシュタグ", esc(" ".join(e["hashtags"]))))
    links = "、".join(
        f'<a href="{esc(u)}" target="_blank" rel="noopener">{esc(urllib.parse.urlparse(u).netloc)}</a>'
        for u in e.get("sources", []))
    if links:
        facts.append(("参考にした情報", links))
    facts.append(("期間の確認", check_note(e)))
    total_m = sum(v["minutes"] for v in e["vids"])
    prep_m = sum(v["minutes"] for v in e["vids"] if is_prep(v, e))
    facts.append(("配信", f'{len(e["vids"])}本 ・ {len(people)}人 ・ 合計{hours_text(total_m)}時間'
                          + (f'（うち準備 {hours_text(prep_m)}時間）' if prep_m else "")))
    head = (f'<h1>{esc(e["ja"])}</h1><dl class="facts">'
            + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in facts) + "</dl>")
    crumbs = [HOMES[e["frame"]]]
    rel = f"events/{eid}/index.html"
    desc = (f'{e["ja"]}（{game}、{period(e)}）のホロライブの配信{len(e["vids"])}本を、'
            'タレント別・日付別にまとめた非公式ファンサイトのページ。')
    if not e["vids"]:
        today = datetime.now(JST).date()
        empty = "開催前です。" if e["d_start"] > today else "配信が見つかっていません。"
        site.page(rel, e["ja"], desc, head + f'<p class="mu">{empty}</p>', crumbs)
        return
    plist = talent_totals(e["vids"], "../../", e)
    days = sorted({v["day"] for v in e["vids"]})
    dopts = '<option value="all">すべての日</option>' + "".join(
        f'<option value="{d.isoformat()}">{d.month}/{d.day}({WD[d.weekday()]})'
        f'{" 準備" if e["d_start"] and d < e["d_start"] else ""}</option>' for d in days)
    topts = '<option value="all">全員</option>' + "".join(
        f'<option value="{esc(t["id"])}">{esc(t["name"])}（{len(t["by_event"][eid])}）</option>' for t in people)
    body = (head
            + buttons(("day/index.html", "同時間帯ビュー", "誰が同じ時間に配信していたかを、時刻の図で見る"),
                      ("timeline/index.html", "企画タイムライン", "タレントごと・日ごとのサムネイルで見る"))
            + '<h2>タレント別の配信時間</h2><p class="note">合計時間の長い順です。公式の参加者一覧ではなく、集めた配信から作っています。</p>'
            + plist
            + '<h2>配信一覧</h2><div class="bar"><label class="note" for="f-talent">タレント</label>'
            + f'<select id="f-talent">{topts}</select><label class="note" for="f-day">日付</label>'
            + f'<select id="f-day">{dopts}</select><label class="note" for="f-sort">並び順</label>'
            + '<select id="f-sort"><option value="old">古い順</option><option value="new">新しい順</option></select></div>'
            + chips(people, bar_id="f-region")
            + '<p id="f-count" class="note"></p><ul id="vlist" class="list"></ul>'
            + '<noscript><p>配信一覧の表示には JavaScript が必要です。</p></noscript>')
    index = {t["id"]: i for i, t in enumerate(people)}
    data = {
        "talents": [{"id": t["id"], "name": t["name"], "groups": " ".join(t["groups"])} for t in people],
        "videos": [{"i": v["id"], "t": v["title"], "c": index[v["talent"]["id"]], "d": v["day"].isoformat(),
                    "h": f'{v["when"]:%H:%M}', "ts": int(v["when"].timestamp()), "p": int(is_prep(v, e)), "m": v["minutes"], "a": v["actual"]}
                   for v in e["vids"]],
    }
    site.write(f"events/{eid}/data.js",
               "window.EVENT_DATA=" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")
    site.page(rel, e["ja"], desc, body, crumbs, scripts=["data.js"], lastmod=latest(e["vids"]))
    build_timeline(site, e, people, days)
    site.page(f"events/{eid}/day/index.html", f'{e["ja"]} 同時間帯ビュー',
              f'{e["ja"]}の配信を日ごとに、タレント×時刻の図で表示。同じ時間に誰が配信していたかが分かります。',
              f'<h1>{esc(e["ja"])} 同時間帯ビュー</h1>' + gantt_body(e["vids"], days, e["d_start"]).replace("{root}", "../../../"),
              [HOMES[e["frame"]], (e["ja"], f"events/{eid}/index.html")], scripts=["../data.js", "../../../assets/gantt.js"],
              label="同時間帯ビュー", noindex=True)


def build_timeline(site, e, people, days):
    eid = e["id"]
    # 本編の期間は配信が無い日も列を作る。それ以外は配信のある日だけ。
    cols = set(days)
    if e.get("days"):
        cols |= {day(x) for x in e["days"]}
    elif e["d_start"] and e["d_end"]:
        cols |= {e["d_start"] + timedelta(days=i) for i in range((e["d_end"] - e["d_start"]).days + 1)}
    body = (f'<h1>{esc(e["ja"])} タイムライン</h1>'
            '<p class="sub">左が古い日です。日付は配信を始めた日（日本時間）。サムネイルを押すとYouTubeが開きます。</p>'
            + timeline_table(e["vids"], sorted(cols), "../../../", prep_before=e["d_start"],
                             day_page=lambda d: "../day/index.html"))
    site.page(f"events/{eid}/timeline/index.html", f'{e["ja"]} タイムライン',
              f'{e["ja"]}の配信を、タレントごと・日ごとに並べたタイムライン。', body,
              [HOMES[e["frame"]], (e["ja"], f"events/{eid}/index.html")], label="タイムライン", lastmod=latest(e["vids"]))


PERMANENT_NOTE = ('別のサーバーや個人ワールドだと分かる語がタイトルに無いJPのマイクラ配信は、ホロ鯖の配信とみなしています。'
                  'そのため、ホロ鯖ではない配信が混ざっている場合があります。サーバー企画に載せた配信は、企画のページにあります。')


def month_key(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def stream_list(site, base, e, vs, filter_label, filter_options):
    """絞り込み付きの配信一覧の HTML と data.js を作る。base は出力先のフォルダ。"""
    people = sorted({v["talent"]["id"]: v["talent"] for v in vs}.values(), key=talent_sort)
    count = {}
    for v in vs:
        count[v["talent"]["id"]] = count.get(v["talent"]["id"], 0) + 1
    topts = '<option value="all">全員</option>' + "".join(
        f'<option value="{esc(t["id"])}">{esc(t["name"])}（{count[t["id"]]}）</option>' for t in people)
    index = {t["id"]: i for i, t in enumerate(people)}
    data = {
        "talents": [{"id": t["id"], "name": t["name"], "groups": " ".join(t["groups"])} for t in people],
        "videos": [{"i": v["id"], "t": v["title"], "c": index[v["talent"]["id"]], "d": v["day"].isoformat(),
                    "h": f'{v["when"]:%H:%M}', "ts": int(v["when"].timestamp()), "p": int(is_prep(v, e)), "m": v["minutes"], "a": v["actual"]}
                   for v in vs],
    }
    site.write(f"{base}/data.js",
               "window.EVENT_DATA=" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")
    return ('<h2>配信一覧</h2><div class="bar"><label class="note" for="f-talent">タレント</label>'
            f'<select id="f-talent">{topts}</select><label class="note" for="f-day">{filter_label}</label>'
            f'<select id="f-day">{filter_options}</select><label class="note" for="f-sort">並び順</label>'
            '<select id="f-sort"><option value="old">古い順</option><option value="new">新しい順</option></select></div>'
            + chips(people, bar_id="f-region")
            + '<p id="f-count" class="note"></p><ul id="vlist" class="list"></ul>'
            + '<noscript><p>配信一覧の表示には JavaScript が必要です。</p></noscript>')


def related_events(e, events, root, match):
    rel = [x for x in events if x.get("frame") == "server" and x["game"] == e["game"] and match(x)]
    if not rel:
        return ""
    links = "".join(f'<li><a href="{root}events/{esc(x["id"])}/index.html">{esc(x["ja"])}</a> '
                    f'<span class="mu">{esc(period(x))}</span></li>'
                    for x in sorted(rel, key=lambda x: x["d_start"]))
    return f'<h2>この期間のマイクラ企画</h2><ul class="people">{links}</ul>'


def build_permanent(site, games, events, e):
    """常設ホロ鯖: 概要、年ごとの配信一覧、月ごとの日別タイムライン。"""
    eid, name = e["id"], e["ja"]
    vs = sorted(e["vids"], key=lambda v: v["when"])
    today = datetime.now(JST).date()
    until = e["d_end"] or today
    head = (f'<h1>{esc(name)}</h1><dl class="facts"><dt>ゲーム</dt><dd>{esc(games[e["game"]]["ja"])}</dd>'
            f'<dt>期間</dt><dd>{esc(period(e))}</dd>'
            f'<dt>配信</dt><dd>{len(vs)}本 ・ {len({v["talent"]["id"] for v in vs})}人 ・ 合計{hours_text(sum(v["minutes"] for v in vs))}時間</dd></dl>'
            f'<p class="note">{PERMANENT_NOTE}</p>')
    years = sorted({v["day"].year for v in vs}, reverse=True)
    months = sorted({month_key(v["day"]) for v in vs})
    cards = ""
    for y in years:
        yv = [v for v in vs if v["day"].year == y]
        cards += (f'<a class="card" href="{y}/index.html"><div class="n">{y}年</div>'
                  f'<div class="c">{len(yv)}本 ・ {len({v["talent"]["id"] for v in yv})}人</div>'
                  f'<div class="c">{hours_text(sum(v["minutes"] for v in yv))}時間</div></a>')
    tl_links = ""
    for y in years:
        ms = [m for m in months if m.startswith(str(y))]
        tl_links += (f'<div class="gl"><span class="k">{y}年</span><ul class="people">'
                     + "".join(f'<li><a href="timeline/{m}/index.html">{int(m[5:])}月</a></li>' for m in ms)
                     + "</ul></div>")
    body = head + (f'<h2>年ごとの配信一覧と合計時間</h2><div class="cards">{cards}</div>'
                   f'<h2>タレント別の配信時間（{esc(period(e))}の全期間）</h2>{talent_totals(vs, "../../")}'
                   f'<h2>日ごとのタイムライン</h2>{tl_links}' if vs else '<p class="mu">配信が見つかっていません。</p>')
    body += related_events(e, events, "../../", lambda x: e["d_start"] <= x["d_start"] <= until)
    desc = f'{name}（{period(e)}）のホロライブのマイクラ配信{len(vs)}本を、年別・日別にまとめた非公式ファンサイトのページ。'
    site.page(f"events/{eid}/index.html", name, desc, body, [SERVERS_HOME], lastmod=latest(vs))
    crumb = (name, f"events/{eid}/index.html")

    for y in years:
        yv = [v for v in vs if v["day"].year == y]
        ms = [m for m in months if m.startswith(str(y))]
        opts = '<option value="all">すべての月</option>' + "".join(
            f'<option value="{m}">{int(m[5:])}月</option>' for m in ms)
        links = " ".join(f'<li><a href="../timeline/{m}/index.html">{int(m[5:])}月</a></li>' for m in ms)
        body = (f'<h1>{esc(name)} {y}年</h1><p class="note">{PERMANENT_NOTE}</p>'
                f'<div class="gl"><span class="k">タイムライン</span><ul class="people">{links}</ul></div>'
                + related_events(e, events, "../../../", lambda x: x["d_start"].year == y and e["d_start"] <= x["d_start"] <= until)
                + buttons(("day/index.html", "同時間帯ビュー", "誰が同じ時間に配信していたかを、時刻の図で見る"),
                          (f"../timeline/{ms[-1]}/index.html", "タイムライン", "月ごとに、日ごとのサムネイルで見る"))
                + f'<h2>タレント別の配信時間（{y}年）</h2>' + talent_totals(yv, "../../../")
                + stream_list(site, f"events/{eid}/{y}", e, yv, "月", opts))
        site.page(f"events/{eid}/{y}/day/index.html", f"{name} 同時間帯ビュー {y}年",
                  f'{name}の{y}年の配信を日ごとに、タレント×時刻の図で表示。',
                  f'<h1>{esc(name)} 同時間帯ビュー {y}年</h1>'
                  + gantt_body(yv, sorted({v["day"] for v in yv})).replace("{root}", "../../../../"),
                  [SERVERS_HOME, crumb, (f"{y}年", f"events/{eid}/{y}/index.html")],
                  scripts=["../data.js", "../../../../assets/gantt.js"],
                  label=f"同時間帯ビュー {y}年", noindex=True)
        site.page(f"events/{eid}/{y}/index.html", f"{name} {y}年",
                  f'{name}の{y}年の配信{len(yv)}本。タレント・月・グループで絞り込めます。', body, [SERVERS_HOME, crumb], scripts=["data.js"],
                  lastmod=latest(yv))

    for i, m in enumerate(months):
        mv = [v for v in vs if month_key(v["day"]) == m]
        y, mo = int(m[:4]), int(m[5:])
        first = max(date(y, mo, 1), e["d_start"])
        last = min(date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1), until)
        cols = [first + timedelta(days=k) for k in range((last - first).days + 1)]
        nav = ""
        if i:
            nav += f'<a href="../{months[i-1]}/index.html">← 前の月</a>'
        nav += ('<select data-jump aria-label="月を選ぶ">' + "".join(
            f'<option value="../{x}/index.html"{" selected" if x == m else ""}>{int(x[:4])}年{int(x[5:])}月</option>'
            for x in months) + "</select>")
        if i + 1 < len(months):
            nav += f'<a href="../{months[i+1]}/index.html">次の月 →</a>'
        body = (f'<h1>{esc(name)} タイムライン {y}年{mo}月</h1>'
                '<p class="sub">左が古い日です。日付は配信を始めた日（日本時間）。サムネイルを押すとYouTubeが開きます。</p>'
                f'<div class="bar">{nav}<a href="../../{y}/index.html">{y}年の配信一覧</a></div>'
                + related_events(e, events, "../../../../",
                                 lambda x: x["d_start"] <= last and (x["d_end"] or today) >= first)
                + timeline_table(mv, cols, "../../../../", day_page=lambda d: f"../../{d.year}/day/index.html"))
        site.page(f"events/{eid}/timeline/{m}/index.html", f"{name} タイムライン {y}年{mo}月",
                  f'{name}の{y}年{mo}月の配信{len(mv)}本を、タレントごと・日ごとに並べたタイムライン。', body, [SERVERS_HOME, crumb],
                  label=f"タイムライン {y}年{mo}月", lastmod=latest(mv))


def gantt_body(vs, days, prep_before=None):
    """同時間帯ビューの本体。中身は gantt.js が data.js から描く。root は呼び出し側で埋める。"""
    # 指定が無いときは、本編の初日(無ければ最初の日)を開く
    first = next((d for d in days if not prep_before or d >= prep_before), days[0])
    opts = "".join(
        f'<option value="{d.isoformat()}"{" selected" if d == first else ""}>{d.month}/{d.day}({WD[d.weekday()]})'
        f'{" 準備" if prep_before and d < prep_before else ""}</option>' for d in days)
    people = sorted({v["talent"]["id"]: v["talent"] for v in vs}.values(), key=talent_sort)
    return ('<p class="sub">縦がタレント、横が時刻（日本時間）。24時以降は 25時、26時と書きます。点線は前の日から続く配信です。'
            '時刻の見出しや空いている所を押すか、下のつまみを動かすと、その時刻に配信中の人が分かります。配信の帯を押すとYouTubeが開きます。</p>'
            '<div class="bar"><button id="g-prev" class="chip" type="button">← 前の日</button>'
            f'<select id="g-day" aria-label="日付">{opts}</select>'
            '<button id="g-next" class="chip" type="button">次の日 →</button></div>'
            + chips(people, bar_id="g-region")
            + '<div class="bar"><label class="note" for="g-time">時刻</label><input id="g-time" type="range" step="15">'
              '<b id="g-time-label"></b><button id="g-reset" class="chip" type="button">指定を解除</button></div>'
            + '<div id="gantt" class="gantt" data-root="{root}"></div><div id="g-tip" class="gtip" role="tooltip" hidden></div>'
            + '<h2 id="g-count"></h2><ul id="g-list" class="list"></ul>'
            + '<noscript><p>この表示には JavaScript が必要です。</p></noscript>')


def buttons(*items):
    """目立つリンク。items は (リンク先, 見出し, 説明)。"""
    return '<div class="actions">' + "".join(
        f'<a class="btn" href="{href}"><b>{esc(title)} →</b><span>{esc(text)}</span></a>'
        for href, title, text in items) + "</div>"


def timeline_table(vs, cols, root, prep_before=None, day_page=None):
    """タレント×日の表。prep_before より前の日は準備として色を付ける。day_page は日付の見出しのリンク先。"""
    people = sorted({v["talent"]["id"]: v["talent"] for v in vs}.values(), key=talent_sort)
    heads = ""
    for d in cols:
        prep = bool(prep_before) and d < prep_before
        cls = ' class="pre"' if prep else ""
        text = f'{d.month}/{d.day}({WD[d.weekday()]})'
        if day_page and any(v["day"] == d for v in vs):
            text = f'<a href="{day_page(d)}#d={d.isoformat()}" title="この日の同時間帯ビュー">{text}</a>'
        heads += f'<th{cls}><span class="y">{"準備" if prep else ""}</span>{text}</th>'
    cells = {}
    for v in sorted(vs, key=lambda v: v["when"]):
        tip = f'{v["when"]:%m/%d %H:%M} {v["title"]}'
        cells.setdefault((v["talent"]["id"], v["day"]), []).append(
            f'<a class="th" href="https://www.youtube.com/watch?v={esc(v["id"])}" target="_blank" rel="noopener" title="{esc(tip)}">'
            f'<img src="https://i.ytimg.com/vi/{esc(v["id"])}/mqdefault.jpg" alt="{esc(tip)}" loading="lazy" width="144" height="81"></a>')
    rows = "".join(
        f'<tr data-group="{" ".join(t["groups"])}"><td class="r"><a href="{root}talents/{esc(t["id"])}/index.html">{esc(t["name"])}</a></td>'
        + "".join(f'<td>{"".join(cells.get((t["id"], d), []))}</td>' for d in cols) + "</tr>"
        for t in people)
    return (chips(people, target="tl-body")
            + f'<div class="wide tl"><table class="tl"><thead><tr><th class="r">タレント</th>{heads}</tr></thead>'
            + f'<tbody id="tl-body">{rows}</tbody></table></div>')


def build_talent(site, games, events, t):
    secs, total, count, total_m = "", 0, 0, 0
    for e in [x for x in events if x.get("frame") != "permanent"]:
        vs = t["by_event"].get(e["id"])
        if not vs:
            continue
        count += 1
        total += len(vs)
        total_m += sum(v["minutes"] for v in vs)
        items = "".join(video_item(v, "../../", show_talent=False, prep=is_prep(v, e))
                        for v in sorted(vs, key=lambda v: v["when"]))
        secs += (f'<h2 id="{esc(e["id"])}"><a href="../../events/{esc(e["id"])}/index.html">{esc(e["ja"])}</a> '
                 f'<span class="mu">（{esc(games[e["game"]]["ja"])} ・ {len(vs)}本 ・ {hours_text(sum(v["minutes"] for v in vs))}時間）</span></h2>'
                 f'<ul class="list">{items}</ul>')
    servers = ""
    for e in sorted((x for x in events if x.get("frame") == "permanent"), key=lambda x: x["d_start"]):
        vs = t["by_event"].get(e["id"])
        if not vs:
            continue
        total += len(vs)
        total_m += sum(v["minutes"] for v in vs)
        links = ""
        for y in sorted({v["day"].year for v in vs}):
            yv = [v for v in vs if v["day"].year == y]
            links += (f'<li><a href="../../events/{esc(e["id"])}/{y}/index.html#t={esc(t["id"])}">{y}年</a> '
                      f'<span class="mu">{len(yv)}本 ・ {hours_text(sum(v["minutes"] for v in yv))}時間</span></li>')
        servers += (f'<div class="gl"><span class="k">{esc(e["ja"])}</span><ul class="people">{links}</ul></div>')
    if servers:
        secs += f'<h2 id="permanent">{esc(FRAMES["permanent"])}</h2>{servers}'
    label = "・".join(GROUP_LABEL[g] for g in t["groups"])
    body = (f'<h1>{esc(t["name"])}</h1><p class="sub">{esc(label)} ・ {count}企画 ・ {total}本 ・ 合計{hours_text(total_m)}時間</p>'
            f'<p class="note">{TOTAL_NOTE}</p>{secs}')
    site.page(f"talents/{t['id']}/index.html", t["name"],
              f'{t["name"]}が参加したホロライブの箱企画{count}件の配信{total}本をまとめた非公式ファンサイトのページ。',
              body, [("参加表", "matrix/index.html")],
              lastmod=latest([v for vs in t["by_event"].values() for v in vs]))


def build_matrix(site, events, talents, frame):
    rel = MATRIX[frame]
    root = "../" * rel.count("/")
    events = [e for e in events if e.get("frame") == frame]
    cols = [e for e in events if e["vids"]]
    talents = {k: t for k, t in talents.items() if any(e["id"] in t["by_event"] for e in cols)}
    order = sorted(talents.values(),
                   key=lambda t: (GROUP_ORDER[t["group"]], -sum(e["id"] in t["by_event"] for e in cols), t["name"].lower()))
    head = "".join(f'<th title="{esc(e["ja"])}（{esc(period(e))}）">'
                   f'<a href="{root}events/{esc(e["id"])}/index.html">{esc(e["ja"])}</a></th>' for e in cols)

    def num(n, m):
        """本数と時間を両方持たせ、表示は切り替える。"""
        return f'<span class="nc">{n}</span><span class="nh">{hours_text(m)}</span>'

    rows = ""
    for k, t in enumerate(order):
        cells, tn, tm = "", 0, 0
        for e in cols:
            vs = t["by_event"].get(e["id"], [])
            n, m = len(vs), sum(v["minutes"] for v in vs)
            tn, tm = tn + n, tm + m
            cells += (f'<td class="on"><a href="{root}talents/{esc(t["id"])}/index.html#{esc(e["id"])}">{num(n, m)}</a></td>'
                      if n else "<td></td>")
        rows += (f'<tr data-group="{" ".join(t["groups"])}" data-i="{k}" data-m="{tm}"><td class="r">'
                 f'<a href="{root}talents/{esc(t["id"])}/index.html">{esc(t["name"])}</a></td>'
                 f'<td class="sum">{num(tn, tm)}</td>{cells}</tr>')
    tabs = " ".join(
        f'<a class="chip" aria-pressed="{"true" if f == frame else "false"}" href="{root}{MATRIX[f]}">{esc(HOMES[f][0])}</a>'
        for f in MATRIX)
    title = f"参加表（{HOMES[frame][0]}）"
    body = (f"<h1>{esc(title)}</h1><div class=\"bar\">{tabs}</div>"
            "<p class=\"sub\">誰がどの企画で配信したか。左が新しい企画です。数字は、配信の本数か合計時間（時間）を切り替えられます。</p>"
            '<div class="bar" id="mx-mode"><span class="note">数字:</span>'
            '<button class="chip" type="button" data-mode="c" aria-pressed="true">配信の本数</button>'
            '<button class="chip" type="button" data-mode="h" aria-pressed="false">合計時間（時間）</button></div>'
            '<div class="bar" id="mx-sort"><span class="note">並び順:</span>'
            '<button class="chip" type="button" data-sort="i" aria-pressed="true">グループ順</button>'
            '<button class="chip" type="button" data-sort="m" aria-pressed="false">合計時間の長い順</button></div>'
            + chips(order, target="mx-body")
            + f'<p class="note">{TOTAL_NOTE}</p>'
            + f'<div class="wide"><table class="mx" id="mx-table"><thead><tr><th class="r">タレント</th><th>合計</th>{head}</tr></thead>'
            + f'<tbody id="mx-body">{rows}</tbody></table></div>')
    site.page(rel, title, f"ホロライブのタレントと{HOMES[frame][0]}の参加表。タレントごとの参加企画と、配信の本数・合計時間を一覧できます。", body)


def build_about(site):
    contact = ""
    if site.contact:
        contact = ('<h2>お問い合わせ・修正の依頼</h2><p>載せる配信の誤りや、掲載の停止の希望などは、サイト運営者の X アカウント '
                   f'<a href="https://x.com/{esc(site.contact)}" target="_blank" rel="noopener">@{esc(site.contact)}</a> までお知らせください。</p>')
    body = f"""<h1>このサイトについて</h1>
<div class="prose">
<h2>どんなサイトか</h2>
<p>ホロライブのタレントが参加した箱企画（サーバー企画、大会・対抗戦など）と、常設ホロ鯖の YouTube ライブ配信を、企画ごと・タレントごとにまとめた非公式のファンサイトです。動画そのものは掲載せず、YouTube へのリンクとタイトルなどの情報だけを載せています。非営利で、広告やアフィリエイトはありません。</p>
<h2>集めている範囲</h2>
<ul>
<li>ホロライブ（JP・EN・ID）のタレントによるライブ配信です。</li>
<li>ホロスターズの配信は含みません。公式チャンネル、ショート動画、MV、切り抜き、10分未満の動画も対象外です。</li>
<li>企画の期間、タイトル、概要欄などから判定しているため、抜けや誤りがあるかもしれません。</li>
<li>常設ホロ鯖: {PERMANENT_NOTE}EN・IDの配信は、タイトルからJPの鯖に来たと分かるものだけを載せています。</li>
<li>企画の期間などは、非公式のまとめやニュース記事を参考にしています。各企画のページに、参考にした情報と、公式サイトやタレントの配信の概要欄で確認できたかどうかを載せています。</li>
</ul>
<h2>出典</h2>
<p>配信の情報は <a href="https://holodex.net" rel="noopener">Holodex</a> の API を利用して集めています。Holodex の API の利用は、<a href="https://docs.holodex.net/#section/LICENSE" rel="noopener">Holodex API Documentation の LICENSE の項</a>に従います。</p>
<h2>プライバシーポリシー</h2>
<ul>
<li>このサイトは、アクセス解析や広告のツールを使っていません。運営者が閲覧者の個人情報を集めることはありません。</li>
<li>表示の明るさの設定（明るい／暗い）だけを、お使いのブラウザに保存します。</li>
<li>配信のサムネイル画像は YouTube から直接読み込まれます。そのため、ページを開くと、YouTube にアクセス情報が送られます。</li>
<li>動画のリンクを開くと、YouTube のサイトに移ります。</li>
<li>サイトを置くホスティングサービスが、アクセスの記録を残すことがあります。</li>
</ul>
{contact}
</div>"""
    site.page("about/index.html", "このサイトについて", "このサイトの目的、集めている範囲、出典、プライバシーポリシー。", body)


def build(data_dir: Path, out: Path):
    games, events, pub, talents, skipped = load(data_dir)
    conf = read(data_dir / "site.json")
    if out.exists():
        if not (out / MARKER).exists():
            sys.exit(f"{out} は既に存在し、このスクリプトが作ったものではありません。別の出力先を指定してください。")
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    (out / MARKER).write_text("このフォルダは build_site.py が生成しました。手で編集しても、次の生成で消えます。\n", encoding="utf-8")
    for name in ("style.css", "app.js", "gantt.js", "favicon.svg"):
        shutil.copyfile(TEMPLATES / name, out / "assets" / name)
    site = Site(conf, out)

    build_top(site, games, events, pub)
    for frame in HOMES:
        build_frame_home(site, games, events, pub, frame)
    build_servers_home(site, games, events, pub)
    for e in events:
        if e.get("frame") == "permanent":
            build_permanent(site, games, events, e)
        else:
            build_event(site, games, e)
    for t in talents.values():
        build_talent(site, games, events, t)
    for frame in MATRIX:
        build_matrix(site, events, talents, frame)
    build_about(site)

    if site.base:
        site.write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                   + "".join(f"<url><loc>{esc(u)}</loc>{f'<lastmod>{m}</lastmod>' if m else ''}</url>\n"
                             for u, m in site.urls) + "</urlset>\n")
    site.write("robots.txt", "User-agent: *\nAllow: /\n"
               + (f"Sitemap: {site.base}sitemap.xml\n" if site.base else ""))

    pages = len(list(out.rglob("*.html")))
    print(f"生成しました: {out}")
    print(f"  公開する動画: {len(pub)} / 企画: {len(events)} / タレント: {len(talents)} / ページ: {pages}")
    names = set(read(data_dir / "names_ja.json")["names"].values())
    unmapped = sorted({t["name"] for t in talents.values()
                       if t["group"] not in ("en", "id") and t["name"] not in names
                       and not t["name"].endswith("（サブ）") and not re.search(r"[぀-ヿ一-鿿]", t["name"])})
    if unmapped:
        print("  日本語名が未登録かもしれないチャンネル(JP):", "、".join(unmapped))
    en = sorted({t["name"] for t in talents.values()
                 if t["group"] in ("en", "id") and t["name"] not in names and not t["name"].endswith("（サブ）")})
    if en:
        print("  日本語名が未登録のチャンネル(EN/ID):", "、".join(en))
    empty = [e["ja"] for e in events if not e["vids"]]
    if empty:
        print("  配信が0本の企画:", "、".join(empty))
    if skipped:
        print(f"  対象外グループのため載せなかった動画: {skipped}")
    if not site.base:
        print("  data/site.json の base_url が空のため、canonical・sitemap.xml・パンくずの構造化データは出していません。")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    a = ap.parse_args()
    build(a.data, a.out)
