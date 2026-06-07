#!/usr/bin/env python3
"""commit_reveal.py — 週次リストのコミット・リビール(構成表v1.1 §5)

使い方:
  コミット: python3 commit_reveal.py commit --week 2026-W23 --list weekly_list.json
            → 概要欄用のハッシュ1行を出力し、archive/ に非公開アーカイブを保存
  リビール: python3 commit_reveal.py reveal --week 2026-W23
            → ハッシュ照合の上、reveal/ に公開用パッケージを書き出し、
              第三者向けの照合スニペットを併せて出力
  第三者照合: python3 commit_reveal.py verify --package reveal/2026-W23.json --expected <公開済みSHA256>
            → 外部公開済みのコミット値(改変不能な錨)と突き合わせて照合。
              --expected 省略時はパッケージ内蔵値との内部整合のみ(警告表示)

設計:
- 正規化JSON: キーをソート、区切り固定、ensure_ascii=True → 表記揺れでハッシュが変わらない
- ノンス(乱数128bit)を付加 → リスト内容の総当たり推測によるハッシュ逆算を防止
- アーカイブ(list+nonce)はツール側=非公開領域に保存。リビール日まで外に出さない
"""
import argparse, hashlib, json, secrets, sys
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_DIR = Path(__file__).resolve().parent / "archive"
REVEAL_DIR = Path(__file__).resolve().parent / "reveal"

# リビール時に公開する第三者向け照合スニペット(標準ライブラリのみで動作)
VERIFY_SNIPPET = """
=== 第三者向け照合手順(コピペで実行可能) ===
公開パッケージ {week_id}.json を保存し、Python3で以下を実行:

import hashlib, json
pkg = json.load(open("{week_id}.json", encoding="utf-8"))
payload = json.dumps({{"list": pkg["list"], "nonce": pkg["nonce"]}},
                     sort_keys=True, ensure_ascii=True, separators=(",", ":"))
print(hashlib.sha256(payload.encode("utf-8")).hexdigest())

→ 出力がコミット時に公開済みのSHA-256値と一致すれば、
  リストがコミット時点から一切改変されていないことの証明になります。
"""


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def compute_hash(list_obj, nonce: str) -> str:
    payload = canonical_json({"list": list_obj, "nonce": nonce})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def commit(week_id: str, list_path: Path) -> None:
    list_obj = json.loads(list_path.read_text(encoding="utf-8"))
    nonce = secrets.token_hex(16)
    digest = compute_hash(list_obj, nonce)
    ARCHIVE_DIR.mkdir(exist_ok=True)
    archive = {
        "week_id": week_id,
        "committed_at": datetime.now(timezone.utc).isoformat(),
        "nonce": nonce,
        "list": list_obj,
        "sha256": digest,
    }
    out = ARCHIVE_DIR / f"{week_id}.json"
    if out.exists():
        sys.exit(f"ERROR: {out} は既に存在します(同一週の二重コミット禁止)")
    out.write_text(json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== 概要欄・X固定ポスト用(これだけを公開) ===")
    print(f"今週リスト コミット値(SHA-256): {digest}")
    print(f"※リスト全文とノンスは4週後に公開し、誰でもこの値と照合できます。")
    print(f"\n[非公開アーカイブ保存先] {out}")


def reveal(week_id: str) -> None:
    src = ARCHIVE_DIR / f"{week_id}.json"
    if not src.exists():
        sys.exit(f"ERROR: アーカイブが見つかりません: {src}")
    archive = json.loads(src.read_text(encoding="utf-8"))
    recomputed = compute_hash(archive["list"], archive["nonce"])
    if recomputed != archive["sha256"]:
        sys.exit("ERROR: ハッシュ不一致。アーカイブが改変されています。リビール中止。")
    REVEAL_DIR.mkdir(exist_ok=True)
    package = {
        "week_id": archive["week_id"],
        "committed_at": archive["committed_at"],
        "sha256": archive["sha256"],
        "nonce": archive["nonce"],
        "list": archive["list"],
    }
    out = REVEAL_DIR / f"{week_id}.json"
    out.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== リビール公開パッケージ(S6用) ===")
    print(f"週: {archive['week_id']} / コミット日時(UTC): {archive['committed_at']}")
    print(f"公開済みコミット値: {archive['sha256']}")
    print(f"ノンス: {archive['nonce']}")
    print(f"[公開用パッケージ書き出し] {out}")
    print("リスト全文:")
    print(json.dumps(archive["list"], ensure_ascii=False, indent=2))
    print("\n照合: OK(再計算値とコミット値が一致)")
    print(VERIFY_SNIPPET.format(week_id=week_id))


def verify(package_path, expected=None):
    """公開パッケージの照合。

    expected あり: 外部公開済みコミット値(X固定ポスト等)と突き合わせる本来の照合。
                   パッケージ丸ごと差し替え(list/nonce/sha256の一括偽造)も検知できる。
    expected なし: パッケージ内蔵sha256との内部整合のみ。差し替えは検知不能(警告表示)。
    """
    pkg = json.loads(Path(package_path).read_text(encoding="utf-8"))
    recomputed = compute_hash(pkg["list"], pkg["nonce"])
    if expected:
        anchor = expected.strip().lower()
        print(f"期待値(外部公開のコミット値): {anchor}")
        print(f"再計算値                      : {recomputed}")
        if pkg.get("sha256", "").lower() != anchor:
            print("注意: パッケージ内蔵のsha256が外部公開値と異なります(内蔵値は自己申告であり信頼しない)")
        if recomputed == anchor:
            print("照合: OK — 外部公開のコミット値と一致(パッケージ差し替えも検知対象)")
        else:
            sys.exit("照合: NG — 外部公開値と不一致(改変またはパッケージ差し替えの疑い)")
    else:
        print("警告: --expected 未指定。パッケージ内蔵値との内部整合のみを確認します。")
        print("      真の改ざん検知には、コミット時に外部公開されたSHA-256を --expected で渡してください。")
        print(f"パッケージ内蔵コミット値: {pkg['sha256']}")
        print(f"再計算値                : {recomputed}")
        if recomputed == pkg["sha256"]:
            print("内部整合: OK(※外部公開値との照合は未実施)")
        else:
            sys.exit("内部整合: NG — パッケージ内で矛盾(改変の疑い)")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("commit"); c.add_argument("--week", required=True); c.add_argument("--list", required=True)
    r = sub.add_parser("reveal"); r.add_argument("--week", required=True)
    v = sub.add_parser("verify"); v.add_argument("--package", required=True); v.add_argument("--expected", default=None)
    a = p.parse_args()
    if a.cmd == "commit":
        commit(a.week, Path(a.list))
    elif a.cmd == "reveal":
        reveal(a.week)
    else:
        verify(Path(a.package), a.expected)


if __name__ == "__main__":
    main()
