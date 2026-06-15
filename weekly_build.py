#!/usr/bin/env python3
"""weekly_build.py — リーンテスト週次ボードのワンコマンド生成(構成表v1.1 / リーンテスト設計書 v1.0)

1コマンドで以下を生成する:
  1. 現在値の取得(M判定・基準クリア件数・新高値数)        ← canslim_data の実出力
  2. 今週リスト上位20の組成(初回のみ。既存があれば凍結再利用)
  3. ハッシュ・コミット(commit_reveal を再利用。既コミットは再利用=値不変)
  4. 静止画3枚(①M判定ボード ②集計 ③ハッシュ)            ← out/<week>/*.png
  5. 投稿文ドラフト + 禁止語チェッカー通過の確認             ← out/<week>/post.txt
  6. GitHub公開用の錨ファイル(ハッシュのみ・リスト全文は出さない) ← anchors/<week>.md

使い方:
  python3 weekly_build.py                 # データ最新日からISO週を自動決定
  python3 weekly_build.py --week 2026-W23 # 週を明示

設計の要点:
- コミット対象リスト(weekly_list_<week>.json)と archive は「凍結」。再実行しても hash は不変。
- 公開してよいのは派生指標のみ(JPX回答=形態1/2)。①は指数の失速日カウント＋フェーズのみ(価格表は出さない)。
- 「基準クリア」の定義は CRITERIA_* 定数で一元管理(毎週ブレさせない)。
"""
import argparse, json, os, secrets, subprocess, sys, textwrap
from datetime import date
from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["font.family"] = ["Hiragino Sans", "AppleGothic"]
matplotlib.rcParams["axes.unicode_minus"] = False
import matplotlib.pyplot as plt

import commit_reveal as cr
import forbidden_words_checker as fwc

# ---- 設定 ----------------------------------------------------------------
PROJECT = Path(__file__).resolve().parent
# データの場所。環境変数 CANSLIM_DATA_DIR で上書き可。既定はホーム直下の canslim_data。
CANSLIM_DATA = Path(os.environ.get("CANSLIM_DATA_DIR", Path.home() / "canslim_data"))
MASTER = CANSLIM_DATA / "canslim_master_latest.parquet"
NAMEMAP = CANSLIM_DATA / "edinet_code_map.parquet"
REGIME = CANSLIM_DATA / "regime_history.parquet"

# 「基準クリア」定義(要件定義書のしきい値に準拠・週次で固定)
CRITERIA_EPS_YOY_MIN = 18.0
CRITERIA_RS_MIN = 70
CRITERIA_DEF_TEXT = "EPS前年比+18%以上・相対強度70以上・新高値圏"
TOP_N = 20

# 配色(ボード共通・コントラスト強化)
BG = "#0E1117"; FG = "#F5F6F8"; SUB = "#AEB4BC"; ACCENT = "#5CCCF5"; GOOD = "#7BD88F"; WARN = "#FFC04D"; BAD = "#FF7B72"

# フェーズの日本語ラベルと色(強気=緑/慎重=橙/弱気=赤)
PHASE_JP = {"bullish": ("強気", GOOD), "caution": ("慎重", WARN), "bearish": ("弱気", BAD),
            "neutral": ("中立", SUB), "correction": ("調整", WARN)}

# ---- データ取得 ----------------------------------------------------------
def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def load_master():
    df = pd.read_parquet(MASTER)
    df["Code"] = df["Code"].astype(str)
    nm = pd.read_parquet(NAMEMAP)[["secCode", "提出者名", "提出者業種"]].copy()
    nm["secCode"] = nm["secCode"].astype(str)
    return df.merge(nm, left_on="Code", right_on="secCode", how="left")


def latest_regime():
    rg = pd.read_parquet(REGIME).sort_values("date")
    return rg.iloc[-1]


def pass_mask(df):
    return (df["EPS_yoy"] >= CRITERIA_EPS_YOY_MIN) & (df["RS_score"] >= CRITERIA_RS_MIN) & (df["new_high_flag"] == True)


def pass_count_trend():
    """日付つき canslim_master から基準クリア件数の推移を作る(②のトレンド用)。"""
    rows = []
    for f in sorted(CANSLIM_DATA.glob("canslim_master_2026*.parquet")):
        try:
            d = pd.read_parquet(f, columns=["EPS_yoy", "RS_score", "new_high_flag"])
            rows.append((f.stem.replace("canslim_master_", ""), int(pass_mask(d).sum())))
        except Exception:
            continue
    return rows


def build_or_load_list(week_id, df, as_of):
    """今週リストは一度作ったら凍結。既存があれば必ずそれを使う(hash不変のため)。
    トップレベルのキー構成(week_id/as_of/criteria/definition/list)はW23形式で固定。"""
    p = PROJECT / f"weekly_list_{week_id}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8")), p, False
    top = df.sort_values("canslim_score", ascending=False).head(TOP_N)
    lst = []
    for _, r in top.iterrows():
        lst.append({
            "code": str(r["銘柄コード"]),
            "name": r["提出者名"] if pd.notna(r["提出者名"]) else "",
            "sector": r["提出者業種"] if pd.notna(r["提出者業種"]) else "",
            "canslim_score": round(float(r["canslim_score"]), 2),
            "rs": int(r["RS_score"]),
            "eps_yoy": round(float(r["EPS_yoy"]), 1) if pd.notna(r["EPS_yoy"]) else None,
            "new_high": bool(r["new_high_flag"]),
        })
    obj = {"week_id": week_id, "as_of": as_of, "criteria": f"canslim_score上位{TOP_N}",
           "definition": CRITERIA_DEF_TEXT, "list": lst}
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return obj, p, True


def commit_or_load_hash(week_id, list_path):
    """archive があれば hash/nonce を再利用。なければ commit(凍結)。"""
    arch = cr.ARCHIVE_DIR / f"{week_id}.json"
    if arch.exists():
        a = json.loads(arch.read_text(encoding="utf-8"))
        return a["sha256"], a["committed_at"]
    cr.commit(week_id, Path(list_path))  # archive を書き出す
    a = json.loads(arch.read_text(encoding="utf-8"))
    return a["sha256"], a["committed_at"]


# ---- 1行読み解き(テンプレ・必ず禁止語ゲートを通す) -----------------------
# 方針(CLAUDE.md制約5): 本人の予測・見解・助言を入れない。数値の言い換えと、
# フェーズ分類器の判定結果(=集計の出力)の提示に限る。「続く」等の先行き含意、
# 「様子見が無難」等の助言、「物色の幅」等の市況解釈は使わない。
def reading_m(reg):
    phase = str(reg["phase_label"]) ; worst = int(reg["dist_days_worst"])
    us = max(int(reg["dist_days_nasdaq"]), int(reg["dist_days_sp500"]))
    jp = max(int(reg["dist_days_topix"]), int(reg["dist_days_nikkei"]))
    if phase == "bullish":
        if us > jp:
            return f"失速日カウントは最悪{worst}。米国側がやや多く、国内指数は相対的に少ない数です。フェーズ判定は強気圏です。"
        return f"失速日カウントは最悪{worst}と限定的です。フェーズ判定は強気圏です。"
    if "caution" in phase or "neutral" in phase:
        return f"失速日カウントは最悪{worst}。フェーズ判定は慎重圏です。"
    return f"失速日カウントは最悪{worst}。フェーズ判定は弱気圏です。"


def reading_breadth(pass_n, trend):
    if len(trend) >= 2 and trend[-1][1] > trend[-2][1]:
        return f"基準を満たす銘柄数は前回から増加しました({pass_n}件)。"
    if len(trend) >= 2 and trend[-1][1] < trend[-2][1]:
        return f"基準を満たす銘柄数は前回から減少しました({pass_n}件)。"
    return f"基準を満たす銘柄数は{pass_n}件です。"


def gate(text, label):
    hits = fwc.check(text)
    if hits:
        print(f"  [BLOCK] {label}: 禁止語 {len(hits)} 件 → " + ", ".join(h[0] for h in hits))
        return False
    return True


# ---- 静止画 --------------------------------------------------------------
def draw_reading(ax, y, text, fontsize=20, width=28):
    """▶読み解き(=1行読み解き=この投稿の主役)を、左アクセントバー付きで強調描画する。"""
    wrapped = textwrap.fill(text, width=width)
    n_lines = wrapped.count("\n") + 1
    bar_h = 0.052 * n_lines
    ax.add_patch(plt.Rectangle((0.06, y - bar_h + 0.015), 0.008, bar_h, transform=ax.transAxes,
                               facecolor=ACCENT, edgecolor="none", clip_on=False))
    ax.text(0.085, y, wrapped, color=FG, fontsize=fontsize, va="top", linespacing=1.45, fontweight="medium")


def _fig(week_id, title):
    fig = plt.figure(figsize=(10.8, 10.8), dpi=100)
    fig.patch.set_facecolor(BG)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_facecolor(BG); ax.axis("off")
    ax.text(0.06, 0.965, f"日本株CANSLIMデータ放送 / {week_id}", color=SUB, fontsize=15, va="top")
    ax.text(0.06, 0.93, title, color=FG, fontsize=36, fontweight="bold", va="top")
    # タイトル下のアクセント罫線(視認の起点)
    ax.add_patch(plt.Rectangle((0.06, 0.885), 0.16, 0.006, transform=ax.transAxes,
                               facecolor=ACCENT, edgecolor="none", clip_on=False))
    return fig, ax


def board1_m(week_id, reg, out):
    fig, ax = _fig(week_id, "① 地合い(M判定)")
    phase = str(reg["phase_label"]) ; jp, pc = PHASE_JP.get(phase, (phase, WARN))
    ax.text(0.06, 0.80, "フェーズ", color=SUB, fontsize=18, va="top")
    ax.text(0.06, 0.74, jp, color=pc, fontsize=60, fontweight="bold", va="top")
    ax.text(0.40, 0.775, f"({phase})", color=SUB, fontsize=20, va="top")
    ax.text(0.62, 0.80, "現フェーズ", color=SUB, fontsize=18, va="top")
    ax.text(0.62, 0.74, f"{int(reg['days_in_current_phase'])} 日目", color=FG, fontsize=42, fontweight="bold", va="top")
    ax.text(0.06, 0.60, f"失速日カウント(最悪指数): {int(reg['dist_days_worst'])}", color=FG, fontsize=24, va="top")
    rows = [("TOPIX", reg["dist_days_topix"]), ("日経225", reg["dist_days_nikkei"]),
            ("NASDAQ", reg["dist_days_nasdaq"]), ("S&P500", reg["dist_days_sp500"])]
    for i, (k, v) in enumerate(rows):
        x = 0.06 + (i % 2) * 0.30; y = 0.50 - (i // 2) * 0.09
        ax.text(x, y, f"{k}", color=SUB, fontsize=18, va="top")
        ax.text(x + 0.18, y, f"{int(v)}", color=FG, fontsize=22, fontweight="bold", va="top")
    ftd = "あり" if bool(reg["ftd_detected_today"]) else "なし"
    ax.text(0.06, 0.30, f"FTD(フォロースルー): {ftd}", color=FG, fontsize=22, va="top")
    draw_reading(ax, 0.20, reading_m(reg), fontsize=19, width=30)
    ax.text(0.06, 0.04, "出所: 指数の失速日カウント(派生指標)。価格データの転載ではありません。", color=SUB, fontsize=12, va="top")
    fig.savefig(out, facecolor=BG); plt.close(fig)


def board2_breadth(week_id, counts, trend, out):
    fig, ax = _fig(week_id, "② 今週の集計")
    ax.text(0.06, 0.80, "基準クリア銘柄数", color=SUB, fontsize=18, va="top")
    ax.text(0.06, 0.74, f"{counts['pass']}", color=GOOD, fontsize=58, fontweight="bold", va="top")
    ax.text(0.30, 0.775, f"({CRITERIA_DEF_TEXT})", color=SUB, fontsize=13, va="top")
    ax.text(0.06, 0.585, "新高値圏", color=SUB, fontsize=17, va="top")
    ax.text(0.06, 0.535, f"{counts['near_high']}", color=FG, fontsize=34, fontweight="bold", va="top")
    ax.text(0.34, 0.585, "本日新高値", color=SUB, fontsize=17, va="top")
    ax.text(0.34, 0.535, f"{counts['new_high_today']}", color=FG, fontsize=34, fontweight="bold", va="top")
    if len(trend) >= 2:
        iax = fig.add_axes([0.06, 0.30, 0.55, 0.16]); iax.set_facecolor(BG)
        xs = list(range(len(trend))); ys = [t[1] for t in trend]
        iax.plot(xs, ys, color=ACCENT, marker="o", ms=3, lw=2)
        iax.set_title("基準クリア件数の推移", color=SUB, fontsize=13, loc="left")
        for s in iax.spines.values(): s.set_color(SUB)
        iax.tick_params(colors=SUB, labelsize=9)
        iax.set_xticks([0, len(trend)-1]); iax.set_xticklabels([trend[0][0], trend[-1][0]], color=SUB)
    draw_reading(ax, 0.18, reading_breadth(counts["pass"], trend), fontsize=18, width=34)
    ax.text(0.06, 0.04, "出所: 企業開示(EDINET)由来の派生集計。", color=SUB, fontsize=12, va="top")
    fig.savefig(out, facecolor=BG); plt.close(fig)


def board3_hash(week_id, digest, committed_at, out):
    fig, ax = _fig(week_id, "③ 今週リスト(検証用ハッシュ)")
    ax.text(0.06, 0.78, f"レーティング上位{TOP_N}銘柄を事前コミット", color=FG, fontsize=22, va="top")
    ax.text(0.06, 0.70, "コミット値(SHA-256)", color=SUB, fontsize=16, va="top")
    ax.text(0.06, 0.645, digest[:32], color=ACCENT, fontsize=17, va="top", family="monospace")
    ax.text(0.06, 0.605, digest[32:], color=ACCENT, fontsize=17, va="top", family="monospace")
    ax.text(0.06, 0.49, f"コミット日時(UTC): {committed_at}", color=SUB, fontsize=14, va="top")
    ax.text(0.06, 0.40, "・リスト全文とノンスは4週後に公開します", color=FG, fontsize=18, va="top")
    ax.text(0.06, 0.34, "・公開後は誰でもこの値とSHA-256照合が可能です", color=FG, fontsize=18, va="top")
    ax.text(0.06, 0.28, "・当てる番組ではなく、外れまで記録する番組です", color=FG, fontsize=18, va="top")
    draw_reading(ax, 0.12, "事前に確定した予測を、後から検証できる形で残しています。", fontsize=18, width=34)
    fig.savefig(out, facecolor=BG); plt.close(fig)


def post_text(week_id, as_of, reg, counts, digest):
    return f"""【週次ボード {week_id}({as_of})】日本株CANSLIMデータ

①地合い(M判定)
フェーズ: {reg['phase_label']} / 現フェーズ{int(reg['days_in_current_phase'])}日目
失速日カウント(最悪指数): {int(reg['dist_days_worst'])} ・ TOPIX {int(reg['dist_days_topix'])} / 日経 {int(reg['dist_days_nikkei'])} / NASDAQ {int(reg['dist_days_nasdaq'])} / S&P500 {int(reg['dist_days_sp500'])}
FTD: {'あり' if bool(reg['ftd_detected_today']) else 'なし'}
▶ {reading_m(reg)}

②今週の集計
基準クリア銘柄数: {counts['pass']}({CRITERIA_DEF_TEXT})
新高値圏: {counts['near_high']} / 本日新高値: {counts['new_high_today']}
▶ {reading_breadth(counts['pass'], counts['trend'])}

③今週リスト(検証用ハッシュ)
レーティング上位{TOP_N}をコミット。全文は4週後に公開し、誰でも照合できます。
コミット値(SHA-256)は固定ポスト/GitHubに掲載。

#日本株 #CANSLIM"""


def anchor_md(week_id, digest, committed_at):
    return f"""# 今週リスト コミット値 — {week_id}

- **SHA-256**: `{digest}`
- コミット日時(UTC): {committed_at}
- 対象: レーティング上位{TOP_N}銘柄(基準: {CRITERIA_DEF_TEXT})
- リスト全文とノンスは**4週後**に公開します。公開後、誰でも以下で照合できます:

```
python3 commit_reveal.py verify --package reveal/{week_id}.json --expected {digest}
```

> 当てる番組ではなく、外れまで記録する番組です。事前に確定した予測を後から検証可能な形で残しています。
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default=None)
    ap.add_argument("--allow-week-mismatch", action="store_true",
                    help="データの実ISO週と --week が食い違っても続行(通常は使わない)")
    a = ap.parse_args()

    df = load_master()
    reg = latest_regime()
    as_of = str(pd.to_datetime(reg["date"]).date())
    data_week = iso_week(pd.to_datetime(reg["date"]).date())
    week_id = a.week or data_week

    # 取り違えガード: ①②は latest データの現況なので、--week が実データのISO週と
    # 食い違うと「別週のデータを過去/未来週ラベルで生成」してしまう(2026-06-16の実例)。
    if a.week and a.week != data_week and not a.allow_week_mismatch:
        sys.exit(
            "ERROR: 指定 --week %s は最新データのISO週 %s(基準日 %s)と一致しません。\n"
            "  ①②ボードは最新データの現況のため、別週ラベルでの生成は取り違えになります。\n"
            "  意図的なら --allow-week-mismatch を付けてください。" % (a.week, data_week, as_of)
        )

    counts = {
        "pass": int(pass_mask(df).sum()),
        "near_high": int(df["new_high_flag"].sum()),
        "new_high_today": int(df["new_52w_high_today"].sum()),
        "trend": pass_count_trend(),
    }

    list_obj, list_path, created = build_or_load_list(week_id, df, as_of)
    digest, committed_at = commit_or_load_hash(week_id, list_path)

    outdir = PROJECT / "out" / week_id; outdir.mkdir(parents=True, exist_ok=True)
    board1_m(week_id, reg, outdir / "board1_m.png")
    board2_breadth(week_id, counts, counts["trend"], outdir / "board2_breadth.png")
    board3_hash(week_id, digest, committed_at, outdir / "board3_hash.png")

    post = post_text(week_id, as_of, reg, counts, digest)
    (outdir / "post.txt").write_text(post, encoding="utf-8")
    ok = gate(post, "post.txt")

    (PROJECT / "anchors").mkdir(exist_ok=True)
    (PROJECT / "anchors" / f"{week_id}.md").write_text(anchor_md(week_id, digest, committed_at), encoding="utf-8")

    print(f"=== weekly_build 完了: {week_id}(基準日 {as_of}) ===")
    print(f"今週リスト: {'新規組成' if created else '既存を凍結再利用'} ({list_path.name})")
    print(f"コミット値: {digest}")
    print(f"基準クリア {counts['pass']} / 新高値圏 {counts['near_high']} / 本日新高値 {counts['new_high_today']}")
    print(f"静止画3枚: {outdir}/board[1-3]_*.png")
    print(f"投稿文: {outdir}/post.txt  →  禁止語ゲート: {'PASS' if ok else 'BLOCK(要修正)'}")
    print(f"GitHub錨: anchors/{week_id}.md(ハッシュのみ・リスト全文は出力しない)")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
