# CLAUDE.md — canslim-broadcast-anchors(公開リポジトリ)

このリポジトリの役割は2つだけ。

1. 週次リストのコミット値(SHA-256)を `anchors/` に公開し、改変不能なタイムスタンプを残す
2. 第三者が自走検証できるよう、検証ツールを公開する

ビルド・データ処理・リスト生成は非公開の作業リポジトリで行う。ここへは生成済みアンカーファイルの同期だけが流れてくる(一方通行)。このリポジトリで新規の生成・分析コードを書かない。

## 技術制約

- **Python 3.9.10 互換。** 3.10+ 構文(match文、`X | Y` 型ヒント等)を使わない。
- **`commit_reveal.py` の正規化JSON仕様は凍結済み。** `sort_keys` / `ensure_ascii=True` / `separators=(",", ":")` / 128bitノンス。変更すると公開済みハッシュが検証不能になるため、いかなる変更も禁止。
- 既存ツール(`commit_reveal.py` / `forbidden_words_checker.py` / `weekly_build.py`)を壊さない。ツールの開発・修正は非公開側で行い、ここへは同期のみ。

## リポジトリ規律

- コミットしてよいのは `anchors/*.md`・`reveal/*.json`(リビール日のみ)・ツール3点・`README.md`・`.gitignore`・本ファイルのみ。pre-commit フックが強制する。フックを `--no-verify` で迂回しない。
- `anchors/` 配下は追記のみ。公開済みアンカーの編集・削除・履歴改変(force push)は、アンカーの検証可能性を壊すため禁止。
- リスト全文・ノンス・アーカイブは、コミットの4週後のリビールまでこのリポジトリに置かない。
- 公開するテキストはすべて禁止語チェッカー(`forbidden_words_checker.py`)を通過させる。pre-commit フックも `anchors/*.md`・`reveal/*.json` に自動適用する。
