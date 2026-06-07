#!/usr/bin/env python3
"""forbidden_words_checker.py — 公開前の禁止語チェック(構成表v1.1 §3/§8)

使い方:
  python3 forbidden_words_checker.py "投稿テキスト"
  echo "テキスト" | python3 forbidden_words_checker.py
  python3 forbidden_words_checker.py --file post.txt

終了コード: 0=通過 / 1=禁止語検出(自動投稿パイプラインでゲートとして使用)

設計:
- NG_PATTERNS: 売買推奨・煽り・予測断定の表現(正規表現)
- WHITELIST: 正当な文脈(例: 「自社株買い」は開示用語)を事前に除去してから判定
- 検出時は該当箇所と前後文脈を表示
"""
import argparse, re, sys

# 【保守ルール】新しい開示用語・制度用語で誤検出(BLOCK)が出た場合のみ追加する。
#   追加時は必ずテストケース(その語を含む正常文がPASSすること)を併せて足すこと。
#   安易な追加はチェッカーの網をゆるめるため、四半期ごとに棚卸しする。
# 正当な開示・制度用語(判定前にプレースホルダへ置換して誤検出を防ぐ)
WHITELIST = [
    "自社株買い", "買い集め",  # 開示事実・需給の記述用語
    "買い越し", "売り越し",    # 投資部門別売買の公式用語
    "売り抜け日", "売り圧力",  # M判定の技術用語
]

# 禁止パターン(推奨・煽り・断定予測・行動指示)
NG_PATTERNS = [
    r"買い(?:推奨|時|場|です|でしょう)", r"売り(?:推奨|時|です|でしょう)",
    r"(?:今が|絶好の)(?:買い|売り|仕込み)", r"仕込(?:み|む)(?:時|どき|チャンス)?",
    r"買うべき", r"売るべき", r"推奨(?:銘柄|します)?",
    r"目標株価", r"利確(?:推奨|ライン)", r"損切り(?:推奨|ライン|価格)",
    r"爆上げ", r"急騰(?:必至|確実)", r"テンバガー(?:候補|確実)",
    r"確実に(?:上が|儲か)", r"間違いなく(?:上が|下が)", r"必ず(?:上が|下が|儲か)",
    r"上がります", r"下がります",  # 断定予測
    r"全力(?:買い|で)", r"乗り遅れる", r"今のうちに",
    r"エントリー(?:推奨|チャンス|ポイントは)", r"ピボット(?:は|価格)",  # 個別売買水準の示唆(§1)
    r"おすすめ(?:銘柄|します)", r"イチオシ",
]

PLACEHOLDER = "\u0000OK\u0000"


def check(text: str):
    sanitized = text
    for w in WHITELIST:
        sanitized = sanitized.replace(w, PLACEHOLDER * 2)
    hits = []
    for pat in NG_PATTERNS:
        for m in re.finditer(pat, sanitized):
            s, e = m.start(), m.end()
            ctx = sanitized[max(0, s - 12):min(len(sanitized), e + 12)].replace(PLACEHOLDER, "□")
            hits.append((m.group(0), ctx))
    return hits


def main():
    p = argparse.ArgumentParser()
    p.add_argument("text", nargs="?")
    p.add_argument("--file")
    a = p.parse_args()
    if a.file:
        text = open(a.file, encoding="utf-8").read()
    elif a.text:
        text = a.text
    else:
        text = sys.stdin.read()

    hits = check(text)
    if not hits:
        print("PASS: 禁止語なし。投稿可能です。")
        sys.exit(0)
    print(f"BLOCK: 禁止語 {len(hits)} 件を検出。投稿を中止してください。")
    for word, ctx in hits:
        print(f"  - 「{word}」 …{ctx}…")
    sys.exit(1)


if __name__ == "__main__":
    main()
