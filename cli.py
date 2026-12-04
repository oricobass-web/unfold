"""引数の受け取りと、枠の呼び出しだけ。処理は書かない。"""

import argparse
import sys
from pathlib import Path

import intake
import pipeline
import worker
from render import visible  # 表示の可視化だけ借りる。部品の登録は子プロセスの中で行う


def _notes_text(item):
    """注記を重い順に一行へ整える。畳んだ分は件数と合計文字数で出す。"""
    pieces = []
    for n in pipeline.sorted_notes(item):
        level = pipeline.NOTE_TYPES.get(n["type"], "警告")
        pieces.append(f"[{level}] {n['type']}" + (f": {n['text']}" if n["text"] else ""))
    for level, o in item.get("notes_overflow", {}).items():
        pieces.append(f"[{level}] ほか {o['count']} 件（計 {o['chars']} 文字）")
    return "; ".join(pieces)


def format_manifest(manifest, run_dir):
    """manifest を一覧の text に整える。"""
    # パスは / 区切りで表示する。Windows のファイル名に \ は使えないので曖昧にならず、
    # visible() の \ エスケープ（#25）でパスが二重バックスラッシュだらけになるのを避ける
    lines = [
        f"# unfold manifest（{len(manifest)} 件）",
        f"# 写し先: {visible(Path(run_dir).as_posix())}",
    ]
    failed = []
    for i, item in enumerate(manifest, start=1):
        notes = _notes_text(item)
        note = f"  <{visible(notes)}>" if notes else ""
        lines.append(
            f"{i:03d}  {item['kind']}  {item['bytes']:>10} bytes{note}  {visible(Path(item['source']).as_posix())}"
        )
        if any(pipeline.NOTE_TYPES.get(n["type"]) == "失敗" for n in item.get("notes", [])):
            failed.append(f"{i:03d}")
    if failed:
        # 守りの失敗が「じゃあ普通に開こう」の後押しにならないように、案内まで出す（#27）
        lines.append(f"! 失敗した項目がある: {', '.join(failed)}")
        lines.append("! 時間切れ・異常終了は意図的な細工の可能性がある。該当ファイルをネイティブのアプリで開かないこと")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="unfold",
        description="受け取ったファイルを実行せずにほどいて、素の文字として見せる。",
    )
    parser.add_argument("path", help="ファイルまたはディレクトリ")
    parser.add_argument("--work", default="work", help="作業用ディレクトリ（既定: work）")
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=intake.MAX_BYTES,
        help=f"この大きさを超えるファイルは写すだけで分解しない（既定: {intake.MAX_BYTES}）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=worker.TIMEOUT_SECONDS,
        help=f"1 ファイルの分解に許す秒数。超えたら「未完」（既定: {worker.TIMEOUT_SECONDS}）",
    )
    args = parser.parse_args(argv)

    try:
        manifest, run_dir = intake.take(args.path, args.work, max_bytes=args.max_bytes)
        manifest = [worker.run_apart(item, timeout=args.timeout) for item in manifest]
        text = format_manifest(manifest, run_dir)
        print(text, end="")
        with open(run_dir / "manifest.txt", "x", encoding="utf-8") as f:  # 写しと同じく排他的に新規作成
            f.write(text)
        for item in manifest:
            if "text" in item:
                print()
                print(item["text"], end="")
    except (FileNotFoundError, ValueError, FileExistsError) as e:
        print(f"unfold: {visible(str(e))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
