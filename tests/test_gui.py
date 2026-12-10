"""画面（gui）の試験（#70）。

画面の部品（tkinter）は、画面の無い環境では作れない。だから gui は tkinter を
main() の中でだけ読み込む約束にし、ここでは画面を作らずに確かめられる二つを見る:
import だけでは tkinter に触らないこと、表示用の整形が入力由来の文字を可視化すること。
画面そのもの（ボタンや一覧の動き）は人の目で確かめる。
"""

import subprocess
import sys
from pathlib import Path

import gui

ROOT = Path(__file__).resolve().parent.parent
ESC = chr(0x1B)


def test_importしただけでは画面の部品を読み込まない():
    # CI には画面が無い。gui を import しただけで tkinter が読み込まれると、
    # 画面の無い環境に置けないモジュールになる（tkinter は main() の中でだけ）
    code = "import sys, gui; sys.exit(0 if 'tkinter' not in sys.modules else 1)"
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT)
    assert r.returncode == 0


def test_一覧の行は入力由来の文字を可視化して返す():
    item = {"kind": f"文{ESC}書", "bytes": 1234, "source": f"a{ESC}[31m.md", "notes": []}
    row = gui.item_row(3, item)
    assert row[0] == "003"
    assert row[2] == "1,234"
    assert ESC not in "".join(row)  # 生の制御文字は画面に置く組に残らない
    assert "文" in row[1] and ".md" in row[4]


def test_分解結果の文字も出す直前に可視化する():
    # 子が返した text に生の制御文字が残っていても、画面に出す文字には残らない（#35）
    text = gui.item_text({"text": f"abc{ESC}]52;c;x{chr(7)}def"})
    assert ESC not in text and chr(7) not in text
    assert "abc" in text and "def" in text


def test_分解結果の無い項目はその旨を言う():
    assert "分解結果は無い" in gui.item_text({"kind": "不明", "bytes": 1, "source": "a.bin"})
