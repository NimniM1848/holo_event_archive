#!/usr/bin/env python3
"""ホロライブ（JP/EN/ID）の箱企画のライブ配信を Holodex から集める。

使い方（プロジェクトのフォルダ直下で実行。APIキーは環境変数 HOLODEX_API_KEY か、直下の .env）:
    python3 scripts/collect.py channels                 # 最初に1回: チャンネル一覧を data/channels.json に保存
    python3 scripts/collect.py collect EVENT_ID [...]   # 企画の期間の配信を取得して判定する
    python3 scripts/collect.py collect EVENT_ID --refresh  # 手元の生データを使わず、取り直す
    python3 scripts/collect.py report EVENT_ID          # 判定の内訳（配信者、準備期間、取りこぼし候補）
    python3 scripts/collect.py fetch-mc                 # 常設ホロ鯖用: マイクラの配信を月ごとに data/raw/mc/ へ取得（判定はしない）
    python3 scripts/collect.py update [日数]            # 日次更新: 直近N日(既定14)の配信を取り、追加だけする
    python3 scripts/collect.py fill-times               # 実開始時刻が未確認の動画をまとめて確認（同時間帯ビュー用）
    python3 scripts/collect.py stats                    # 企画ごとの件数
    python3 scripts/collect.py pending EVENT_ID         # 確認待ちの一覧
    python3 scripts/collect.py add prep|confirmed EVENT_ID URL [URL ...]   # 見つかっていない配信を、リンク（または動画ID）で直接追加する
    python3 scripts/collect.py set STATUS EVENT_ID VIDEO_ID [VIDEO_ID ...]   # STATUS に prep を指定すると「準備として載せる」

判定（STATUS）は「動画 × 企画」ごとに持つ:
    auto       タイトルか概要欄に、企画のハッシュタグか企画名がある。サイトに載せる
    pending    期間とゲームが合うだけ。確認するまで載せない
               (events.json で game_is_enough が true の企画は、本編か準備の期間内なら auto)

常設ホロ鯖（frame が permanent）は、fetch-mc で取った配信を collect で判定する:
    JP: 別のサーバーや個人ワールドの語がタイトルにあれば載せない。ハードコア・配布ワールド等は pending。それ以外は auto
    EN/ID: タイトルに JP鯖などの語がある配信だけ auto
    サーバー企画に載っている配信は、重ねて載せない
    confirmed  人が確定。載せる
    prep       人が確定。その企画の「準備」の配信として載せる（confirmed と同じく載り、「準備」の印が付く）
    rejected   人が除外。載せない（再収集しても復活しない）

Holodex の GET /videos を、企画の期間（日本時間）× org=Hololive で取る。
取得した生データは data/raw/ に保存して再利用する（公開しない）。

データ提供 / Data provided by Holodex: https://holodex.net

ライセンスへの言及 / License notice:
    Holodex API の利用は、Holodex API Documentation の「LICENSE」の項に従う。
    Use of the Holodex API is governed by the license set out in the "LICENSE" section of
    the Holodex API Documentation: https://docs.holodex.net/#section/LICENSE

保証の免責 / Disclaimer of warranties:
    Holodex の API とそのコンテンツには、上記ライセンスの保証の免責条項が適用される。
    The disclaimer of warranties in the license above applies to the Holodex API and its
    content. See the license above and https://holodex.net .
    詳細はリポジトリの NOTICE も参照。
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

API = "https://holodex.net/api/v2"
ORG = "Hololive"  # JP / EN / ID（ホロスターズも含まれるので、後段で除外する）
PAGE = 50
MAX_PAGES = 300
SLEEP = 1.0
MC_SINCE = date(2018, 12, 1)  # fetch-mc で遡る最初の月
MIN_DURATION = 600  # 秒。これ未満はライブ配信とみなさない
RECENT_DAYS = 14  # update の既定。Holodex への反映の遅れを見込む
PREP_MARGIN = 14  # prep_start が未設定のとき、開始の何日前までタグ付きの準備配信を探すか
JST = timezone(timedelta(hours=9))

EXCLUDE_TITLE = re.compile(
    r"#shorts|\bshorts\b|music\s*video|instrumental|切り抜き|\bmv\b|\bclips?\b", re.I
)
HOLOSTARS_WORDS = ("holostar", "tempus", "uproar")
NON_GAME_TOPICS = ("drawing", "singing", "music_cover", "original_song", "asmr")
EXCLUDE_GROUPS = ("official", "misc", "holo-n", "china", "mekpark")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
EVENTS_PATH = DATA / "events.json"
VIDEOS_PATH = DATA / "videos.json"
CHANNELS_PATH = DATA / "channels.json"
STATUSES = ("auto", "pending", "confirmed", "rejected")


def load_dotenv():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip().strip("\"'")


def api_key() -> str:
    load_dotenv()
    key = os.environ.get("HOLODEX_API_KEY")
    if not key:
        sys.exit("環境変数 HOLODEX_API_KEY を設定してください。")
    return key


# ---------- 判定ロジック（通信なし） ----------

def norm(s: str) -> str:
    """全角半角・大小文字・空白の違いを無視して比較する。"""
    return "".join(unicodedata.normalize("NFKC", s or "").lower().split())


def has_tag(text: str, tag: str) -> bool:
    """ハッシュタグの一致。「#ホロドロケイ」が「#ホロドロケイ2024」に当たるのは許す(期間で区別する)。"""
    return norm(tag) in norm(text)


def event_hits(ev: dict, title: str, desc: str) -> list:
    """一致した理由の一覧。空なら一致なし。"""
    hits = []
    for tag in ev.get("hashtags", []):
        if has_tag(title, tag):
            hits.append(f"title:{tag}")
        elif has_tag(desc, tag):
            hits.append(f"desc:{tag}")
    for kw in ev.get("keywords", []):
        if norm(kw) in norm(title):
            hits.append(f"title:{kw}")
        elif norm(kw) in norm(desc):
            hits.append(f"desc:{kw}")
    return hits


def game_match(game: dict, title: str, topic) -> bool:
    if topic and topic.lower() in game["topics"]:
        return True
    t = unicodedata.normalize("NFKC", title or "").lower()
    for w in game["title_words"]:
        # 英単語は前後が英字でないときだけ一致させる（ark が dark に当たらないように）
        pat = rf"(?<![a-z]){re.escape(w)}(?![a-z])" if w.isascii() else re.escape(w)
        if re.search(pat, t):
            return True
    return False


# 常設ホロ鯖の判定に使う語（norm 済みのタイトルと比べる）
OTHER_SERVER = re.compile(
    r"arasaka|vcr|スト鯖|ストグラ|肝試し|ドズル社|にじさんじ|vspo|ぶいすぽ|neoporte|ネオポルテ"
    r"|holoenserver|enserver|en鯖|holoidserver|idserver|id鯖"
    r"|個人(の)?ワールド|個人鯖|singleplayer|single-player|solo(world)?|ソロワールド")
SPECIAL_WORLD = re.compile(
    r"hardcore|ハードコア|skyblock|スカイブロック|配布ワールド|アスレ|parkour|脱出マップ|bedwars|hypixel"
    r"|参加型|視聴者参加|viewers?server")
JP_SERVER = re.compile(r"jp(server|鯖)|ホロ(ライブ)?(jp)?(鯖|サーバ)|japan(ese)?server")


def permanent_status(title: str, group: str):
    """常設ホロ鯖に載せるかどうか。auto / pending / None（載せない）。"""
    t = norm(title)
    g = (group or "").lower()
    if g.startswith(("english", "indonesia")):
        return "auto" if JP_SERVER.search(t) else None
    if OTHER_SERVER.search(t):
        return None
    return "pending" if SPECIAL_WORLD.search(t) else "auto"


def permanent_target(events: list, title: str, when: datetime):
    """配信がどの常設サーバーの期間かを返す。"""
    for e in events:
        if when >= parse_dt(e["from_at"]) and (not e.get("to_at") or when < parse_dt(e["to_at"])):
            # 新しいサーバーの稼働後でも、タイトルに旧鯖とある配信は一つ前に入れる
            i = events.index(e)
            if e["id"] == "server-new" and "旧鯖" in norm(title).replace("旧ホロ鯖", "旧鯖") and i:
                return events[i - 1]
            return e
    return None


def day(s: str) -> date:
    return date.fromisoformat(s)


def at_jst(d: date, hour: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=JST) + timedelta(hours=hour)


def windows(ev: dict):
    """(取得の開始, 本編か準備の開始, 終了)。終了は最終日の翌日12時(深夜の配信を含める)。"""
    first = ev.get("prep_start") or ev.get("start")
    if first:
        main = day(first)
        search = main if ev.get("prep_start") else main - timedelta(days=PREP_MARGIN)
    elif ev.get("search_from"):  # 開始日が未確認の企画を調べるときの取得開始日
        main = search = day(ev["search_from"])
    else:
        return None
    end = day(ev["end"]) if ev.get("end") else datetime.now(JST).date()
    return at_jst(search), at_jst(main), at_jst(end + timedelta(days=1), 12)


def parse_dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def skip_reason(v: dict, chmap: dict):
    """載せない配信なら理由を返す。"""
    if v.get("type") and v["type"] != "stream":
        return "種別が配信でない"
    dur = v.get("duration")
    if isinstance(dur, (int, float)) and 0 < dur < MIN_DURATION:
        return "短い動画"
    if (v.get("topic_id") or "").lower() in NON_GAME_TOPICS:
        return "ゲーム以外の配信(topic)"
    if EXCLUDE_TITLE.search(v.get("title") or ""):
        return "タイトルがショート/MV/切り抜き"
    ch = v.get("channel") or {}
    info = chmap.get(ch.get("id"))
    if info is None:
        return "channels.json に無いチャンネル"
    blob = f"{info.get('suborg') or ''} {info.get('group') or ''}".lower()
    if any(w in blob for w in HOLOSTARS_WORDS):
        return "ホロスターズ"
    if not info.get("group") or blob.strip() in EXCLUDE_GROUPS:
        return "公式・その他のチャンネル"
    return None


# ---------- API ----------

def http(path: str, params: dict, key: str):
    req = urllib.request.Request(
        f"{API}{path}?{urllib.parse.urlencode(params)}",
        headers={
            "X-APIKEY": key,
            # Cloudflare が Python 標準の User-Agent を弾く(error 1010)ため明示する
            "User-Agent": "hololive-event-archive/0.1 (personal fan site; non-commercial)",
        },
    )
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 4:
                sys.exit(f"HTTP {e.code}: {e.read().decode(errors='replace')[:500]}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 4:
                sys.exit(f"通信エラー: {e}")
        time.sleep(30 * (attempt + 1))


def fetch_period(since: datetime, until: datetime, key: str, topic: str = None) -> list:
    iso = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {}
    for page in range(MAX_PAGES):
        res = http("/videos", {
            **({"topic": topic} if topic else {}),
            "org": ORG, "type": "stream", "status": "past",
            "from": iso(since), "to": iso(until),
            "include": "description,mentions,live_info", "sort": "available_at", "order": "asc",
            "limit": PAGE, "offset": page * PAGE, "paginated": "1",
        }, key)
        items = res.get("items", [])
        for it in items:
            out[it["id"]] = it
        total = int(res.get("total") or 0)
        print(f"  {len(out)} / {total}", end="\r", flush=True)
        if len(items) < PAGE or (page + 1) * PAGE >= total:
            break
        time.sleep(SLEEP)
    else:
        sys.exit("件数が多すぎて取り切れませんでした。期間を分けてください。")
    print()
    return list(out.values())


# ---------- データの読み書き ----------

def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_events():
    d = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
    return d["games"], {e["id"]: e for e in d["events"]}


def get_event(events: dict, eid: str) -> dict:
    if eid not in events:
        sys.exit(f"企画がありません: {eid}\n指定できる id: " + ", ".join(events))
    return events[eid]


def load_chmap() -> dict:
    if not CHANNELS_PATH.exists():
        sys.exit("先に `python3 scripts/collect.py channels` を実行してください。")
    return json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))["channels"]


def load_videos() -> dict:
    return load_json(VIDEOS_PATH, {"videos": {}})["videos"]


def save_videos(videos: dict):
    ordered = dict(sorted(videos.items(), key=lambda kv: kv[1].get("available_at") or ""))
    write_json(VIDEOS_PATH, {"videos": ordered})


def load_raw(ev: dict, refresh: bool):
    w = windows(ev)
    if not w:
        sys.exit(f"{ev['id']}: start が未設定です。")
    path = RAW / f"{ev['id']}.json"
    stamp = [w[0].isoformat(), w[2].isoformat()]
    cached = load_json(path, None)
    # 期間が終わる前に取った生データは使い回さない
    if cached and cached.get("window") == stamp and not refresh and w[2] < datetime.now(JST):
        return cached["videos"]
    print(f"{ev['ja']}: {w[0]:%Y-%m-%d} 〜 {w[2]:%Y-%m-%d} の配信を取得")
    # 長い期間は1回の上限(MAX_PAGES)を超えるので、30日ずつに分けて取る
    key, found, since = api_key(), {}, w[0]
    while since < w[2]:
        until = min(since + timedelta(days=30), w[2])
        found.update((v["id"], v) for v in fetch_period(since, until, key))
        since = until
    vids = list(found.values())
    write_json(path, {"window": stamp, "videos": vids})
    return vids


# ---------- 判定 ----------

def judge(ev: dict, game: dict, raw: list, chmap: dict):
    """(動画, 状態か None, 一致理由, 除外理由, 準備期間より前か) を返す。"""
    _, main, until = windows(ev)
    for v in raw:
        dt = parse_dt(v.get("available_at"))
        if not dt or dt >= until:
            continue
        hits = event_hits(ev, v.get("title"), v.get("description"))
        early = dt < main
        matched_game = game_match(game, v.get("title"), v.get("topic_id"))
        if hits:
            # 概要欄だけの一致で、タイトルも話題も企画のゲームでないものは、確認してから載せる
            weak = not matched_game and all(h.startswith("desc:") for h in hits)
            status = "pending" if weak else "auto"
        elif matched_game and not early:
            # days のある企画（開催日が飛び飛び）は、その日だけ同じゲームの配信を候補にする
            if ev.get("days") and dt.astimezone(JST).date().isoformat() not in ev["days"]:
                continue
            # 専用サーバーの期間が分かっている企画は、期間内の同じゲームの配信を自動で載せる
            if ev.get("game_is_enough") and ev.get("start"):
                status, hits = "auto", ["game"]
            else:
                status = "pending"
        else:
            continue
        reason = skip_reason(v, chmap)
        yield v, (None if reason else status), hits, reason, early


# ---------- コマンド ----------

def cmd_channels():
    key = api_key()
    out = {}
    for page in range(30):
        res = http("/channels", {"type": "vtuber", "org": ORG, "limit": 100, "offset": page * 100}, key)
        for ch in res:
            out[ch["id"]] = {
                "name": ch.get("english_name") or ch.get("name"),
                "suborg": ch.get("suborg"),
                "group": ch.get("group"),
                "inactive": ch.get("inactive"),
            }
        if len(res) < 100:
            break
        time.sleep(SLEEP)
    write_json(CHANNELS_PATH, {"channels": out})
    print(f"{len(out)} チャンネルを保存しました。")
    for g, n in Counter(c["group"] for c in out.values()).most_common():
        print(f"  {g!r}: {n}")


def update_record(videos: dict, v: dict) -> dict:
    ch = v.get("channel") or {}
    rec = videos.setdefault(v["id"], {"events": {}})
    rec.update({
        "title": v.get("title"), "channel_id": ch.get("id"),
        "channel_name": ch.get("english_name") or ch.get("name"),
        "duration": v.get("duration"), "available_at": v.get("available_at"),
        # 古い生データには start_actual が無いので、fill-times で入れた値は消さない
        "start_actual": v.get("start_actual") or rec.get("start_actual"), "topic_id": v.get("topic_id"),
        "mentions": [m["id"] for m in v.get("mentions") or []],
    })
    return rec


def add_permanent(videos: dict, perms: list, raw: list, chmap: dict) -> dict:
    """raw の配信を常設ホロ鯖に振り分けて videos に追加する。{動画ID: (動画, 鯖ID, 状態)} を返す。"""
    ids = {e["id"] for e in perms}
    found = {}
    for v in raw:
        if skip_reason(v, chmap):
            continue
        e = permanent_target(perms, v.get("title"), parse_dt(v.get("start_actual") or v["available_at"]))
        if not e or (v.get("channel") or {}).get("id") in e.get("exclude_channels", []):
            continue
        old = videos.get(v["id"], {}).get("events", {})
        if any(s in ("auto", "confirmed") for i, s in old.items() if i not in ids):
            continue  # サーバー企画などに載っている
        status = permanent_status(v.get("title"), chmap[v["channel"]["id"]].get("group"))
        if status:
            found[v["id"]] = (v, e["id"], status)
    for v, eid, status in found.values():
        rec = update_record(videos, v)
        if rec["events"].get(eid) not in ("confirmed", "rejected"):
            rec["events"][eid] = status
    return found


def judge_permanent():
    """data/raw/mc/ の配信を常設ホロ鯖に振り分ける。サーバー企画の判定を変えた後にも実行する。"""
    _, events = load_events()
    perms = [e for e in events.values() if e.get("frame") == "permanent"]
    ids = {e["id"] for e in perms}
    chmap = load_chmap()
    files = sorted((RAW / "mc").glob("*.json"))
    if not files:
        sys.exit("先に `python3 scripts/collect.py fetch-mc` を実行してください。")
    videos = load_videos()
    raw = [v for f in files for v in load_json(f, {})["videos"]]
    found = add_permanent(videos, perms, raw, chmap)
    known = {v["id"] for v in raw}
    for vid in list(videos):
        if vid not in known:
            continue  # 手元の生データに無い動画（日次更新で追加されたもの）は触らない
        ev = videos[vid]["events"]
        for eid in ids & set(ev):
            if ev[eid] in ("auto", "pending") and found.get(vid, (None, None))[1] != eid:
                del ev[eid]
        if not ev:
            del videos[vid]
    save_videos(videos)
    for e in perms:
        cnt = Counter(v["events"][e["id"]] for v in videos.values() if e["id"] in v["events"])
        print(f"{e['ja']}: " + ", ".join(f"{k} {n}" for k, n in sorted(cnt.items())))


def cmd_collect(ids: list, refresh: bool):
    games, events = load_events()
    chmap = load_chmap()
    targets = [get_event(events, i) for i in ids]
    for ev in [t for t in targets if t.get("frame") != "permanent"]:
        raw = load_raw(ev, refresh)
        videos = load_videos()
        found = set()
        cnt = Counter()
        for v, status, hits, reason, early in judge(ev, games[ev["game"]], raw, chmap):
            if status is None:
                cnt[f"除外: {reason}"] += 1
                continue
            rec = update_record(videos, v)
            old = rec["events"].get(ev["id"])
            if old not in ("confirmed", "rejected"):  # 人の判定は上書きしない
                rec["events"][ev["id"]] = status
            found.add(v["id"])
            cnt[rec["events"][ev["id"]]] += 1
        # 条件の変更で当たらなくなった自動判定は消す。期間内なのに手元の生データに無い動画
        # （日次更新で追加されたもの）は触らない
        known = {v["id"] for v in raw}
        search, _, until = windows(ev)
        for vid in list(videos):
            e = videos[vid]["events"]
            when = parse_dt(videos[vid].get("available_at"))
            stale = vid in known or not (when and search <= when < until)
            if vid not in found and stale and e.get(ev["id"]) in ("auto", "pending"):
                del e[ev["id"]]
                if not e:
                    del videos[vid]
        save_videos(videos)
        print(f"{ev['ja']}: 取得 {len(raw)} 本 → " + ", ".join(f"{k} {n}" for k, n in sorted(cnt.items())))
    if any(t.get("frame") == "permanent" for t in targets):
        judge_permanent()
    videos = load_videos()
    n = drop_covered_pending(videos)
    save_videos(videos)
    print(f"別の企画で載るため確認待ちから外した: {n} 件")


def cmd_fetch_mc():
    """topic が minecraft の配信を、日本時間の月ごとに取得する。取得済みの過去の月は取り直さない。"""
    key = api_key()
    today = datetime.now(JST).date()
    month = MC_SINCE
    while month <= today:
        nxt = date(month.year + month.month // 12, month.month % 12 + 1, 1)
        path = RAW / "mc" / f"{month:%Y-%m}.json"
        done = load_json(path, {}).get("complete")
        if not done:
            print(f"{month:%Y-%m}")
            vids = fetch_period(at_jst(month), at_jst(nxt) - timedelta(seconds=1), key, topic="minecraft")
            write_json(path, {"complete": nxt < today, "videos": vids})
            time.sleep(SLEEP)
        month = nxt


def cmd_update(days: int):
    """日次更新。直近の配信を1回で取り、期間が重なる企画と常設ホロ鯖に追加する。何も削除しない。"""
    games, events = load_events()
    chmap = load_chmap()
    now = datetime.now(JST)
    since = now - timedelta(days=days)
    print(f"{since:%Y-%m-%d} 以降の配信を取得")
    raw = fetch_period(since, now, api_key())
    videos = load_videos()
    before = set(videos)
    for ev in events.values():
        w = windows(ev) if ev.get("frame") != "permanent" else None
        if not w or w[2] <= since or w[0] > now:
            continue
        inside = [v for v in raw if (d := parse_dt(v.get("available_at"))) and d >= w[0]]
        cnt = Counter()
        for v, status, _, _, _ in judge(ev, games[ev["game"]], inside, chmap):
            if status is None:
                continue
            rec = update_record(videos, v)
            old = rec["events"].get(ev["id"])
            # 人の判定と、すでに載っている自動判定は変えない
            if old not in ("confirmed", "rejected", "auto"):
                rec["events"][ev["id"]] = status
                cnt[status] += 1
        print(f"  {ev['ja']}: 追加 {dict(cnt)}")
    perms = [e for e in events.values() if e.get("frame") == "permanent"]
    mc = [v for v in raw if (v.get("topic_id") or "").lower() == "minecraft"]
    found = add_permanent(videos, perms, mc, chmap)
    print(f"  常設ホロ鯖: 対象 {len(found)} 本")
    for vid in list(videos):
        if not videos[vid]["events"]:
            del videos[vid]
    drop_covered_pending(videos)
    for vid in list(videos):
        if not videos[vid]["events"]:
            del videos[vid]
    save_videos(videos)
    print(f"新しい動画 {len(set(videos) - before)} 本を追加しました。")
    unknown = Counter(
        (v.get("channel") or {}).get("english_name") or (v.get("channel") or {}).get("name")
        for v in raw if (v.get("channel") or {}).get("org") == ORG and v["channel"]["id"] not in chmap)
    if unknown:
        print("::warning::channels.json に無い所属チャンネルがあります（channels を実行してください）: "
              + ", ".join(map(str, unknown)))


def cmd_fill_times():
    """実開始時刻(start_actual)が未確認の動画を、ID指定でまとめて取り直す。値が無いものは "" にする。"""
    key = api_key()
    videos = load_videos()
    todo = [i for i, v in videos.items() if v.get("start_actual") is None]
    print(f"対象 {len(todo)} 本")
    for k in range(0, len(todo), PAGE):
        batch = todo[k:k + PAGE]
        res = http("/videos", {"id": ",".join(batch), "include": "live_info", "limit": PAGE}, key)
        got = {r["id"]: r for r in res}
        for i in batch:
            videos[i]["start_actual"] = got.get(i, {}).get("start_actual") or ""
            if got.get(i, {}).get("duration"):
                videos[i]["duration"] = got[i]["duration"]
        if k // PAGE % 20 == 19 or k + PAGE >= len(todo):
            save_videos(videos)
            print(f"  {min(k + PAGE, len(todo))} / {len(todo)}", flush=True)
        time.sleep(SLEEP)


def cmd_report(eid: str):
    games, events = load_events()
    ev = get_event(events, eid)
    chmap = load_chmap()
    raw = load_raw(ev, False)
    rows = list(judge(ev, games[ev["game"]], raw, chmap))
    ok = [r for r in rows if r[1]]
    print(f"== {ev['ja']} ({ev.get('prep_start') or ev['start']} 〜 {ev.get('end')})")
    print("取得した全配信:", len(raw))
    print("判定:", dict(Counter(r[1] for r in ok)))
    print("除外:", dict(Counter(r[3] for r in rows if r[3])))
    print("一致理由:", dict(Counter(h for r in ok for h in r[2]).most_common(12)))
    print("開始より前のタグ付き配信:", sum(1 for r in ok if r[4]))
    topics = Counter(r[0].get("topic_id") for r in ok if r[1] == "auto")
    print("auto の topic_id:", dict(topics.most_common(8)))
    print("auto で mentions あり:", sum(1 for r in ok if r[1] == "auto" and r[0].get("mentions")))
    for label in ("auto", "pending"):
        who = Counter(
            f"{(r[0]['channel'].get('english_name') or r[0]['channel'].get('name'))}"
            + ("(卒業等)" if chmap[r[0]["channel"]["id"]].get("inactive") else "")
            for r in ok if r[1] == label)
        print(f"\n{label} の配信者 {len(who)} 人:", ", ".join(f"{k} {n}" for k, n in who.most_common()))
    unknown = Counter(
        (r[0].get("channel") or {}).get("name") for r in rows if r[3] == "channels.json に無いチャンネル")
    if unknown:
        print("\nchannels.json に無い配信者:", dict(unknown))


def drop_covered_pending(videos: dict) -> int:
    """別の企画で載ることが決まっている配信は、確認待ちから外す。"""
    _, events = load_events()
    permanent = {i for i, e in events.items() if e.get("frame") == "permanent"}
    n = 0
    for vid in list(videos):
        e = videos[vid]["events"]
        if any(s in ("auto", "confirmed") and i not in permanent for i, s in e.items()):
            for eid in [i for i, s in e.items() if s == "pending"]:
                del e[eid]
                n += 1
    return n


def cmd_stats():
    _, events = load_events()
    cnt = {i: Counter() for i in events}
    for v in load_videos().values():
        for eid, st in v["events"].items():
            if eid in cnt:
                cnt[eid][st] += 1
    print("企画\tauto\tpending\tconfirmed\trejected")
    for i, c in cnt.items():
        if c:
            print(f"{i}\t{c['auto']}\t{c['pending']}\t{c['confirmed']}\t{c['rejected']}")


def cmd_pending(eid: str):
    for vid, v in load_videos().items():
        if v["events"].get(eid) == "pending":
            print(f"{vid}  {(v['available_at'] or '')[:10]}  {v['channel_name']}  {v['title']}")


YT_ID = re.compile(r"(?:v=|youtu\.be/|/live/|/shorts/|/embed/)([A-Za-z0-9_-]{11})|^([A-Za-z0-9_-]{11})$")


def cmd_add(status: str, eid: str, urls: list):
    """リンク（または動画ID）の配信を、企画に直接追加する。収集で拾えなかった配信用。
    prep は準備として、confirmed は通常の配信として載せる。"""
    if status not in ("prep", "confirmed"):
        sys.exit("STATUS は prep か confirmed を指定してください。")
    _, events = load_events()
    get_event(events, eid)
    ids = []
    for u in urls:
        m = YT_ID.search(u.strip())
        if not m:
            print(f"動画IDを読み取れません: {u}")
            continue
        ids.append(m.group(1) or m.group(2))
    if not ids:
        sys.exit("追加する配信がありません。")
    chmap = load_chmap()
    videos = load_videos()
    key = api_key()
    found = {}
    for k in range(0, len(ids), PAGE):
        for r in http("/videos", {"id": ",".join(ids[k:k + PAGE]), "include": "description,mentions,live_info",
                                    "limit": PAGE}, key):
            found[r["id"]] = r
    added = []
    for i in dict.fromkeys(ids):
        v = found.get(i)
        if not v:
            print(f"Holodex に見つかりません: {i}")
            continue
        reason = skip_reason(v, chmap)
        if reason:
            print(f"載せない配信です（{reason}）: {i} {(v.get('channel') or {}).get('name')} | {v.get('title')}")
            continue
        update_record(videos, v)
        cmd_mark(videos, eid, i, status)
        added.append(i)
        print(f"追加: {i} {v['available_at'][:16]} {(v.get('channel') or {}).get('english_name')} | {v.get('title')}")
    save_videos(videos)
    print(f"{len(added)} 本を{'準備として' if status == 'prep' else ''}追加しました。")


def cmd_mark(videos: dict, eid: str, vid: str, status: str):
    """videos の1本に、企画の判定（prep は confirmed＋準備の印）を付ける。"""
    videos[vid]["events"][eid] = "confirmed" if status == "prep" else status
    marks = [x for x in videos[vid].get("prep", []) if x != eid]
    if status == "prep":
        marks.append(eid)
    if marks:
        videos[vid]["prep"] = marks
    else:
        videos[vid].pop("prep", None)


def cmd_set(status: str, eid: str, ids: list):
    """status が prep のときは、準備として載せる（confirmed にして、その企画の準備の印を付ける）。"""
    if status not in STATUSES + ("prep",):
        sys.exit("STATUS は " + " / ".join(STATUSES + ("prep",)))
    _, events = load_events()
    get_event(events, eid)
    videos = load_videos()
    for i in ids:
        # confirmed は、別の企画で拾った動画をこの企画にも載せる指定を兼ねる
        if i not in videos or (status not in ("confirmed", "prep") and eid not in videos[i]["events"]):
            print(f"見つからない: {i}")
            continue
        # 準備の印は、動画ごとに「どの企画の準備か」を持つ。prep 以外に変えたら外す
        cmd_mark(videos, eid, i, status)
    save_videos(videos)


def main(args: list):
    refresh = "--refresh" in args
    args = [a for a in args if a != "--refresh"]
    if args == ["channels"]:
        cmd_channels()
    elif len(args) >= 2 and args[0] == "collect":
        cmd_collect(args[1:], refresh)
    elif len(args) == 2 and args[0] == "report":
        cmd_report(args[1])
    elif args[:1] == ["update"] and len(args) <= 2:
        if len(args) == 2 and not (args[1].isdigit() and int(args[1]) > 0):
            sys.exit("日数は1以上の整数で指定してください。")
        cmd_update(int(args[1]) if len(args) == 2 else RECENT_DAYS)
    elif len(args) >= 3 and args[0] == "add":
        cmd_add(args[1], args[2], args[3:])
    elif args == ["fill-times"]:
        cmd_fill_times()
    elif args == ["fetch-mc"]:
        cmd_fetch_mc()
    elif args == ["stats"]:
        cmd_stats()
    elif len(args) == 2 and args[0] == "pending":
        cmd_pending(args[1])
    elif len(args) >= 4 and args[0] == "set":
        cmd_set(args[1], args[2], args[3:])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
