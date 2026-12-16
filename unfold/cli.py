"""引数の受け取りと、枠の呼び出しだけ。処理は書かない。"""

import argparse
import sys
from pathlib import Path

from unfold import intake
from unfold import pipeline
from unfold import sandbox
from unfold import worker
from unfold.render import decorate, defuse, visible, wants_color  # 画面の整えだけ借りる。部品の登録は子プロセスの中で行う


MANIFEST_MAX_PER_LEVEL = 3  # 一覧は一行の要約。階層ごとにここまで見せ、残りは件数と文字数に畳む


def _notes_text(item):
    """注記を重い順に一行へ整える。一覧での表示は階層ごとの上限で畳み、
    畳んだ分（保存時に畳まれた分も合わせて）は件数と合計文字数で出す。詳細はビュー側が持つ。"""
    pieces = []
    shown = {}
    folded = {}
    for n in pipeline.sorted_notes(item):
        if n["type"] in pipeline.BREAKDOWN_TYPES:
            continue  # 内訳は、畳んだ分の数え直し。一覧の「ほか」に足すと同じ文字を二度数える。詳細は text と HTML に出る
        level = pipeline.NOTE_TYPES.get(n["type"], "警告")
        if shown.get(level, 0) >= MANIFEST_MAX_PER_LEVEL:
            f = folded.setdefault(level, {"count": 0, "chars": 0})
            f["count"] += 1
            f["chars"] += n.get("chars", len(n["text"]))
            continue
        shown[level] = shown.get(level, 0) + 1
        pieces.append(f"[{level}] {n['type']}" + (f": {n['text']}" if n["text"] else ""))
    for level, o in item.get("notes_overflow", {}).items():
        f = folded.setdefault(level, {"count": 0, "chars": 0})
        f["count"] += o["count"]
        f["chars"] += o["chars"]
    for level in pipeline.NOTE_LEVELS:
        if level in folded:
            f = folded[level]
            pieces.append(f"[{level}] ほか {f['count']} 件（計 {f['chars']} 文字）")
    return "; ".join(pieces)


def format_manifest(manifest, run_dir, box_note=None, power_note=None):
    """manifest を一覧の text に整える。box_note は檻の強さの明記（砂箱の行）。
    power_note は読み係の電力制御の結果（#63。砂箱の行とは別の一行）。"""
    # パスは / 区切りで表示する。Windows のファイル名に \ は使えないので曖昧にならず、
    # visible() の \ エスケープ（#25）でパスが二重バックスラッシュだらけになるのを避ける
    lines = [
        f"# unfold manifest（{len(manifest)} 件）",
        f"# 写し先: {visible(Path(run_dir).as_posix())}",
    ]
    if box_note is not None:
        # どの強さの檻で読んだかを黙らせない。「なし」も書く
        lines.append(f"# 砂箱: {visible(box_note)}")
    if power_note is not None:
        # 読み係の電力の絞りをどう扱ったか。檻の行とは混ぜず、子の申告でなく親の集計
        lines.append(f"# 電力の絞り: {visible(power_note)}")
    failed = []
    for i, item in enumerate(manifest, start=1):
        notes = _notes_text(item)
        note = f"  <{visible(notes)}>" if notes else ""
        lines.append(
            f"{i:03d}  {visible(item['kind'])}  {item['bytes']:>10} bytes{note}  {visible(Path(item['source']).as_posix())}"
        )
        if any(pipeline.NOTE_TYPES.get(n["type"]) == "失敗" for n in item.get("notes", [])):
            failed.append(f"{i:03d}")
    if failed:
        # 守りの失敗が「じゃあ普通に開こう」の後押しにならないように、案内まで出す（#27）
        lines.append(f"! 失敗した項目がある: {', '.join(failed)}")
        lines.append("! 時間切れ・異常終了は意図的な細工の可能性がある。該当ファイルをネイティブのアプリで開かないこと")
    return "\n".join(lines) + "\n"


def _run_apart(number, item, timeout, box=None):
    """項目ひとつを小部屋に通す。長く待つかもしれないときは、始める前に一行知らせる。

    許す時間は大きさに応じて伸びるので、大きなファイルでは何も出ないまま何十秒も待つことがある。
    固まったように見せない: 何番を・どの大きさで・最大何秒待つかを先に出す（やめるなら Ctrl+C）。
    選ばせはしない: 重さは中身の形で決まり、大きさだけでは使い手に選ぶ材料が無い。待ちたくない
    ときの口は --max-bytes と --timeout。知らせは標準エラーに出し、一覧（標準出力）には混ぜない。
    """
    allowed = worker.time_allowed(item) if timeout is None else timeout
    if allowed > worker.TIMEOUT_SECONDS and not pipeline.has_note(item, "大きすぎる"):
        print(f"# {number:03d} を確認中（{item['bytes']} bytes、最大 {allowed:g} 秒）…", file=sys.stderr, flush=True)
    return worker.run_apart(item, timeout=timeout, box=box)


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
        default=None,
        help=(
            "1 ファイルの分解に許す秒数を固定する。超えたら「未完」"
            f"（既定: 大きさに応じて {worker.TIMEOUT_SECONDS} 秒 + 1MB あたり {worker.TIMEOUT_PER_MB} 秒、"
            f"最大 {worker.TIMEOUT_MAX_SECONDS} 秒）"
        ),
    )
    parser.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default="auto",
        help="分解結果を端末で装飾して出すか（既定: auto = 端末に出すときだけ。NO_COLOR があれば出さない）。保存する text は常に素のまま",
    )
    parser.add_argument(
        "--no-sandbox",
        action="store_true",
        help="読み係を砂箱（檻）に入れずに動かす（既定: 作れる環境では常に檻の中。一覧に檻の強さが出る）",
    )
    args = parser.parse_args(argv)

    try:
        manifest, run_dir = intake.take(args.path, args.work, max_bytes=args.max_bytes)
        if args.no_sandbox:
            box, box_note = None, "なし（--no-sandbox の指定）"
        else:
            box, box_note = sandbox.open_box(run_dir)
        try:
            manifest = [_run_apart(i, item, args.timeout, box) for i, item in enumerate(manifest, start=1)]
        finally:
            if box is not None:
                box.close()  # 足した ACL を消し、檻を畳む
        # 電力の行は子を起こし終えてから確定する（檻の行の流用はしない。#63）
        text = format_manifest(manifest, run_dir, box_note, sandbox.power_note(box))
        print(text, end="")
        with open(run_dir / "manifest.txt", "x", encoding="utf-8") as f:  # 写しと同じく排他的に新規作成
            f.write(text)
        color = wants_color(args.color, sys.stdout)
        for item in manifest:
            if "text" in item:
                print()
                text_ = defuse(item["text"])  # 可視化を子任せにしない（#35）
                print(decorate(text_) if color else text_, end="")
        views = [item["view_file"] for item in manifest if "view_file" in item]
        if views:
            print()
            print("# ブラウザで見るビュー（部品から組み直した HTML。リンクもスクリプトも動かない）:")
            for v in views:
                print(f"#   {visible(Path(str(v)).as_posix())}")
    except (FileNotFoundError, ValueError, FileExistsError) as e:
        print(f"unfold: {visible(str(e))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
