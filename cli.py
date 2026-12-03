"""引数の受け取りと、枠の呼び出しだけ。処理は書かない。"""

import argparse
import sys

import detect  # noqa: F401  部品の登録のために読む（自動発見はしない決めごと）
import intake
import pipeline
import reconcile  # noqa: F401  同じく登録のため
import unfold  # noqa: F401  同じく登録のため
from render import visible  # noqa: F401  render も import され、部品が登録される


def format_manifest(manifest, run_dir):
    """manifest を一覧の text に整える。"""
    lines = [
        f"# unfold manifest（{len(manifest)} 件）",
        f"# 写し先: {visible(str(run_dir))}",
    ]
    for i, item in enumerate(manifest, start=1):
        note = f"  [{item['note']}]" if item["note"] else ""
        lines.append(
            f"{i:03d}  {item['kind']}  {item['bytes']:>10} bytes{note}  {visible(item['source'])}"
        )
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
    args = parser.parse_args(argv)

    try:
        manifest, run_dir = intake.take(args.path, args.work, max_bytes=args.max_bytes)
        manifest = [pipeline.run(item) for item in manifest]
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
