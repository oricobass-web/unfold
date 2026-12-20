"""このリポジトリ自身の試験: 見えない文字を、生のままリポジトリに置かない。

見えない文字を探す道具のソースに、見えない文字そのものが 60 個埋まっていた（2026-12-05 に発見。
いちばん古いものは v0.3 から）。エスケープで書いたつもりが、書き込みの道具が本物の文字に変えて
いた。動きは同じなので試験は通り、差分でも見えず、レビューも CI も素通りした。

この道具は、混入を見えるようにして注意を向けさせるためのもの。自分のソースに見えない文字が
あると、読む人には細工（Trojan Source）と区別がつかず、探す文字の一覧も読んで確かめられない。
だから、試験の材料も含めて、見えない文字は必ずエスケープか chr() で書く。

もう一つの見張り: 追跡されるファイルは許可表の中だけ（2026-12-13 の転び。`git add -A` が
個人の一時ファイルまで commit に入れて public に push した）。個人や機械の情報を含むファイル
（診断レポート・設定・ログ・スクリーンショット）は、そもそも repo に置かない。新しい種類の
ファイルを置くときは、ここに意図して一行足すのが関門になる。
"""

import subprocess
from fnmatch import fnmatch
from pathlib import Path

import pytest

from unfold import hidden

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = {"\n", "\r", "\t", chr(0x3000)}  # 改行・タブと、日本語でふつうに使う全角空白

# 見張る場所。ソースと試験、文書、CI の設定（CI の設定は、細工されると一番困る場所）
PATTERNS = ("*.py", "*.toml", "unfold/*.py", "tests/*.py", "tools/*.py", "*.md", "docs/*.md", "docs/designs/*.md", "docs/seats/*.md", ".github/**/*.yml", ".github/**/*.yaml", ".gitignore", ".gitattributes")

# 追跡してよいファイルの許可表。名指しの根のファイルと、場所ごとの形
TRACKED_NAMES = {
    "README.md", "DESIGN.md", "CLAUDE.md", "LICENSE",
    "pyproject.toml", "requirements.txt", ".gitignore", ".gitattributes",
}
TRACKED_GLOBS = (
    "unfold/*.py",
    "tests/*.py",
    "docs/*.md",
    "docs/designs/*.md",
    "docs/seats/*.md",
    "tools/*.py",
    ".github/workflows/*.yml",
    ".github/workflows/*.yaml",
)


def _raw_invisibles(text):
    return [
        (text.count("\n", 0, i) + 1, "U+{:04X}".format(ord(ch)))
        for i, ch in enumerate(text)
        if (not ch.isprintable() and ch not in ALLOWED) or hidden._INVISIBLE.fullmatch(ch)
    ]


def _watched():
    return sorted({p for pattern in PATTERNS for p in ROOT.glob(pattern) if p.is_file()})


def test_見張る場所にソースと文書とCIの設定が入っている():
    # 探す場所を間違えて、空振りで通らないように
    names = {p.relative_to(ROOT).as_posix() for p in _watched()}
    assert {"unfold/hidden.py", "unfold/reconcile.py", "tests/test_hidden.py", "README.md", "DESIGN.md"} <= names
    assert any(n.startswith(".github/") for n in names)
    assert len(names) > 20


def test_リポジトリに生の見えない文字が無い():
    found = {}
    for path in _watched():
        hits = _raw_invisibles(path.read_bytes().decode("utf-8"))
        if hits:
            found[path.relative_to(ROOT).as_posix()] = hits[:5]

    assert found == {}  # {ファイル: [(行, 符号), ...]}。頭の BOM もここに出る


def test_追跡されているファイルは許可表の中だけ():
    # git が追跡している全ファイルを許可表と突き合わせる。個人や機械の情報を
    # 含むファイル（診断レポートなど）が紛れ込んだら、ここが PR の CI で止める
    try:
        out = subprocess.run(
            ["git", "ls-files"], capture_output=True, text=True, cwd=ROOT, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git が使えない場所では見張れない")
    files = [f for f in out.stdout.splitlines() if f]
    assert len(files) > 20  # 空振りで通らないように
    strays = [
        f
        for f in files
        if f not in TRACKED_NAMES and not any(fnmatch(f, g) for g in TRACKED_GLOBS)
    ]
    assert strays == []  # 新しい種類を置くなら、許可表に意図して一行足す


def test_見張りは生の見えない文字を見つけられる():
    # 見張り自身の試験。chr() で作った文字は、本物の文字
    sample = "a" + chr(0x202E) + "b\n" + chr(0x200B) + chr(0xFE0F) + "\n" + chr(0xFEFF) + "全角" + chr(0x3000) + "空白\tタブ\n"
    assert _raw_invisibles(sample) == [(1, "U+202E"), (2, "U+200B"), (2, "U+FE0F"), (3, "U+FEFF")]
