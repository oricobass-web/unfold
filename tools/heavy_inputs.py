"""#63 の確かめ用の合成入力の生成器（設計図 issue-63-worker-power 版 1）。

原本は Git に入れない。代わりにこの生成器の版と、書き出した UTF-8 のバイト数・
SHA-256 で同一性を確かめる（P4・P8）。newline='' で書き、OS の改行変換で
バイト列が揺れないようにする。

使い方:
    python tools/heavy_inputs.py p4 出力フォルダ   # P4 の六種（小さめ。出力同等の確かめ用）
    python tools/heavy_inputs.py p8 出力フォルダ   # P8 の二種（約 9.6MB。実機比較用）
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

VERSION = 1  # 中身を変えたら上げる（P4/P8 の記録はこの版とハッシュで同一性を言う）

_EN_SENT = "The quick brown fox jumps over the lazy dog near the quiet river bank. "
_JA_SENT = "これは日本語の見本の文です。句読点と、読みやすい長さを持つ。"


def _p4_samples():
    """P4 の六種: 日本語・英語・長い一行・短い行の山・長いコメント・見えない文字。"""
    ja = ("# 見出し\n\n" + (_JA_SENT + "\n") * 2000)
    en = ("# Heading\n\n" + ((_EN_SENT * 2).strip() + "\n") * 1000)
    one_line = ("abcdefg " * 25000).strip()  # 改行なしの一行（約 20 万字）
    short_lines = "あ。\n" * 20000
    comment = (
        "前の本文。\n"
        + "<!-- " + "中" * 5000 + " -->\n" * 1
        + "<!--\n" + ("行をまたぐコメント。\n" * 500) + "-->\n"
        + "後の本文。\n"
    )
    invisible = (
        "見える文字" + chr(0x200B) + "の間に\n"
        + chr(0x202E) + "向きの制御\n"
        + "soft" + chr(0x00AD) + "hyphen と " + chr(0xFEFF) + " を含む行\n"
    ) * 200
    return {
        "p4-日本語.md": ja,
        "p4-英語.md": en,
        "p4-長い一行.md": one_line,
        "p4-短い行の山.md": short_lines,
        "p4-長いコメント.md": comment,
        "p4-見えない文字.md": invisible,
    }


def _p8_samples():
    """P8 の二種: 英語 約 9.6MB と `[a]: b` 約 137 万行（#63 の実測と同じ形）。"""
    line = (_EN_SENT * 2).strip() + "\n"
    en = line * (9_600_000 // len(line))
    ref = "[a]: b\n" * (9_600_000 // len("[a]: b\n"))
    return {"p8-英語.md": en, "p8-参照定義.md": ref}


def main(argv=None):
    parser = argparse.ArgumentParser(description="#63 の合成入力を作る")
    parser.add_argument("which", choices=("p4", "p8"))
    parser.add_argument("out_dir")
    args = parser.parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    samples = _p4_samples() if args.which == "p4" else _p8_samples()
    print(f"# heavy_inputs 版 {VERSION}")
    for name, text in samples.items():
        path = out / name
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        data = path.read_bytes()
        print(f"{name}\t{len(data)} bytes\tsha256={hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
