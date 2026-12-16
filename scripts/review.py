#!/usr/bin/env python3
"""配信をまとめて判定するための、手元用ページ review/index.html を作る。

並ぶのは、次の3つ。
  1. 確認待ち(pending)
  2. 掲載中だが話題が企画のゲームでない自動判定(auto)。「載せる」で confirmed になり、次に作るページから消える。選ばなければ掲載されたまま
  3. 除外済み(rejected)のうち、企画の準備に見えるもの。「準備として載せる」で、その企画の準備の配信として載る
「準備として載せる」は、確認待ちにも使える（開催前の準備配信は、確認待ちに出てくる）。

使い方（プロジェクトのフォルダ直下で実行）:
    python3 scripts/review.py
できたページをブラウザで開き、「載せる」「除外」「別の企画に載せる」を選んで、下に出るコマンドを同じ階層で実行する。
このページは公開しない。サムネイルは YouTube から直接読み込む。
"""
import html
import json
import re

import build_site as b
import collect as c

OUT = c.ROOT / "review" / "index.html"

PAGE = """<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>配信の判定</title><style>
body{font-family:sans-serif;margin:0;padding:16px 16px 40vh;background:#fff;color:#123}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.card{border:2px solid #ccd;border-radius:8px;padding:6px;font-size:13px}
.card img{width:100%;aspect-ratio:16/9;object-fit:cover;background:#dde}
.card.confirmed{border-color:#0a7;background:#e8fbf3}.card.rejected{border-color:#c44;background:#fdeeee}
button{cursor:pointer;margin:4px 4px 0 0}select{width:100%;margin-top:4px}
.card.moved{border-color:#36c;background:#eaf0fd}.card.prep{border-color:#d90;background:#fff6e0}
.sug{font-size:11px;color:#a60}
#out{position:fixed;left:0;right:0;bottom:0;height:28vh;background:#123;color:#fff;padding:8px 16px}
textarea{width:100%;height:calc(100% - 34px);font-family:monospace}
</style></head><body>
<h1>配信の判定</h1><p>選ばなかった配信は、今の状態のまま残ります。選択はこのブラウザに保存されます。</p>
__BODY__
<div id="out"><button id="copy">コマンドをコピー</button> <span id="n"></span><textarea id="cmd" readonly></textarea></div>
<script>
const KEY="holo-event-review";let sel={};
// 値は "confirmed" / "prep" / "rejected" / "move:企画ID" / "move:p:企画ID"（準備として移す）
try{sel=JSON.parse(localStorage.getItem(KEY))||{}}catch(e){}
// おすすめ（data-suggest）は最初の1回だけ選んでおく。「戻す」で外した後は、選び直さない
let seeded={};try{seeded=JSON.parse(localStorage.getItem(KEY+"-seeded"))||{}}catch(e){}
document.querySelectorAll(".card[data-suggest]").forEach(el=>{
  const k=el.dataset.e+" "+el.dataset.v;
  if(!(k in seeded)){seeded[k]=1;if(!(k in sel))sel[k]=el.dataset.suggest;}
});
try{localStorage.setItem(KEY+"-seeded",JSON.stringify(seeded))}catch(e){}
function render(){
  const g={};let n=0;
  document.querySelectorAll(".card").forEach(el=>{
    const k=el.dataset.e+" "+el.dataset.v,s=sel[k];
    el.classList.remove("confirmed","rejected","moved","prep");
    const to=s&&s.startsWith("move:")?s.slice(5):"";
    el.querySelector("select").value=to;
    if(!s)return;
    n++;el.classList.add(to?"moved":s);
    // 別の企画に移すときは、見出しの企画では除外し、移す先で載せる
    (to?["rejected "+el.dataset.e,(to.startsWith("p:")?"prep "+to.slice(2):"confirmed "+to)]:[s+" "+el.dataset.e]).forEach(c=>(g[c]=g[c]||[]).push(el.dataset.v));
  });
  // "-" で始まる動画IDがあっても引数として扱える形で出力する
  document.getElementById("cmd").value=Object.entries(g).map(([k,v])=>"python3 scripts/collect.py set "+k+" "+v.join(" ")).join("\\n");
  document.getElementById("n").textContent=n+" 件を選択中（プロジェクトのフォルダ直下で実行）";
  try{localStorage.setItem(KEY,JSON.stringify(sel))}catch(e){}
}
document.addEventListener("click",ev=>{
  const b=ev.target.closest("button[data-s]");if(!b)return;
  const cards=b.dataset.all?b.closest("section").querySelectorAll(".card"):[b.closest(".card")];
  cards.forEach(el=>{const k=el.dataset.e+" "+el.dataset.v;if(b.dataset.s)sel[k]=b.dataset.s;else delete sel[k]});
  render();
});
document.addEventListener("change",ev=>{
  if(ev.target.tagName!=="SELECT")return;
  const el=ev.target.closest(".card"),k=el.dataset.e+" "+el.dataset.v;
  if(ev.target.value)sel[k]="move:"+ev.target.value;else delete sel[k];
  render();
});
document.getElementById("copy").onclick=()=>{const t=document.getElementById("cmd");t.select();navigator.clipboard?navigator.clipboard.writeText(t.value):document.execCommand("copy")};
render();
</script></body></html>
"""


def buttons(extra=""):
    label = "全部" if extra else ""
    return "".join(
        f'<button data-s="{s}"{extra}>{label}{t}</button>'
        for s, t in (("confirmed", "載せる"), ("prep", "準備として載せる"), ("rejected", "除外"), ("", "戻す"))
    )


def move_select(events, current, when):
    """別の企画に移す欄。配信日に近い企画から並べる。"""
    def distance(e):
        return abs((c.day(e["start"]) - when).days)
    near = [(i, e) for i, e in sorted(events.items(), key=lambda kv: distance(kv[1])) if i != current]
    label = lambda e: f'{html.escape(e["ja"])}（{e["start"]}）'
    main = "".join(f'<option value="{html.escape(i)}">{label(e)}</option>' for i, e in near)
    prep = "".join(f'<option value="p:{html.escape(i)}">{label(e)}</option>' for i, e in near)
    return ('<select aria-label="別の企画に載せる"><option value="">別の企画に載せる…</option>'
            f'<optgroup label="その企画の配信として">{main}</optgroup>'
            f'<optgroup label="その企画の準備として">{prep}</optgroup></select>')


# 準備に見えるタイトルの語（おすすめの選択に使う。当たらなくても、候補としては並ぶ）
PREP_WORDS = re.compile(r"練習|特訓|直前|準備|設営|会場|下見|リハ|ドラフト|抽選|チーム分け|前夜祭|運営本部|お手伝い|予選前")
AFTER_WORDS = re.compile(r"打ち上げ|感想|裏話|振り返り|反省会|お疲れ")  # 終了後の配信は準備ではない
PREP_DAYS = 21  # 開始のこの日数前までの、同じゲームの配信を候補にする


def main():
    games, events = c.load_events()
    videos = c.load_videos()
    chmap = c.load_chmap()
    esc = html.escape

    def listed(v):
        """サイトに載せる対象のチャンネルか（mekPark・公式・ホロスターズなどは除く）。"""
        return b.group_of(chmap.get(v.get("channel_id"))) is not None

    def topic_ok(ev, v):
        topics = games[ev["game"]]["topics"]
        return not topics or (v.get("topic_id") or "").lower() in topics

    def prep_candidate(ev, v):
        """除外済みの配信のうち、企画の準備に見えるもの。(候補か, おすすめか) を返す。"""
        if ev.get("frame") not in ("server", "tournament") or not listed(v) or not topic_ok(ev, v):
            return False, False
        title = v.get("title") or ""
        d = c.parse_dt(v["available_at"]).astimezone(c.JST).date()
        start = c.day(ev["start"])
        words = bool(PREP_WORDS.search(title)) and not AFTER_WORDS.search(title)
        before = 0 < (start - d).days <= PREP_DAYS
        return (words or before), words

    def off_topic(ev, v):
        topics = games[ev["game"]]["topics"]  # 複数のゲームを遊ぶ企画は話題で判断できない
        return ev.get("frame") != "permanent" and bool(topics) and (v.get("topic_id") or "").lower() not in topics

    groups = (
        ("確認待ち", "まだ掲載していません。選ばなければ掲載されないままです。企画の準備の配信なら「準備として載せる」を選びます。",
         lambda ev, v, st: st == "pending"),
        ("掲載中: 話題がゲームではない配信", "今は掲載しています。雑談などゲーム以外の配信なら「除外」、問題なければ「載せる」を選びます。選ばなければ掲載されたままです。",
         lambda ev, v, st: st == "auto" and off_topic(ev, v)),
        ("除外済み: 準備に見える配信", "いま除外している配信です。企画の準備なら「準備として載せる」を選びます（準備に見えるものは、最初から選んであります。違うものは「戻す」）。選ばなければ除外のままです。",
         lambda ev, v, st: st == "rejected" and prep_candidate(ev, v)[0]),
    )
    parts, totals = [], []
    for heading, note, want in groups:
        sections, total = [], 0
        for eid, ev in events.items():
            rows = sorted(
                ((i, v) for i, v in videos.items() if eid in v["events"] and want(ev, v, v["events"][eid])),
                key=lambda r: r[1].get("available_at") or "")
            if not rows:
                continue
            total += len(rows)
            cards = []
            for vid, v in rows:
                when = c.parse_dt(v["available_at"]).astimezone(c.JST)
                suggest = heading.startswith("除外済み") and prep_candidate(ev, v)[1]
                days_before = (c.day(ev["start"]) - when.date()).days
                where = f"開始の{days_before}日前" if days_before > 0 else ("開始日" if days_before == 0 else "開催期間中")
                cards.append(
                    f'<div class="card" data-e="{esc(eid)}" data-v="{esc(vid)}"{" data-suggest=prep" if suggest else ""}>'
                    f'<a href="https://www.youtube.com/watch?v={esc(vid)}" target="_blank" rel="noopener">'
                    f'<img loading="lazy" alt="" src="https://i.ytimg.com/vi/{esc(vid)}/mqdefault.jpg"></a>'
                    f'<div>{when:%Y-%m-%d %H:%M}（{where}） {esc(v.get("channel_name") or "")} ・ 話題: {esc(v.get("topic_id") or "なし")}</div>'
                    + ('<div class="sug">準備に見えるので、最初から「準備として載せる」を選んであります</div>' if suggest else "") +
                    f'<div>{esc(v.get("title") or "")}</div>{buttons()}{move_select(events, eid, when.date())}</div>')
            period = f'{ev.get("prep_start") or ev.get("start") or "開始日未確認"} 〜 {ev.get("end") or ""}'
            sections.append(
                f'<section><h3>{esc(ev["ja"])}（{len(rows)}件）</h3><p>{esc(period)}</p>'
                f'<p>{buttons(" data-all=1")}</p><div class="grid">{"".join(cards)}</div></section>')
        totals.append(f"{heading} {total} 件")
        if sections:
            parts.append(f"<h2>{esc(heading)}（{total}件）</h2><p>{esc(note)}</p>" + "".join(sections))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(PAGE.replace("__BODY__", "\n".join(parts) or "<p>判定する配信はありません。</p>"), encoding="utf-8")
    print(f"{OUT} を作りました（{'、'.join(totals)}）。")


if __name__ == "__main__":
    main()
