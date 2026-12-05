"""小部屋（worker）の試験。遅い子・壊れる子は _argv の差し替え口で演じさせる。

時間に依存する試験は 1 本だけ、境界から 10 倍離す（上限 1 秒 vs 眠り 10 秒）。
際どい時間を測る試験は書かない（決めごと）。
"""

import sys
from pathlib import Path

import pipeline
import worker


def _item(tmp_path, name="a.md", content="# 題\n本文。"):
    copy = tmp_path / "001.md"
    copy.write_text(content, encoding="utf-8")
    return {
        "source": str(tmp_path / name),
        "copy": str(copy),
        "bytes": copy.stat().st_size,
        "kind": "不明",
        "notes": [],
    }


def _note_texts(out, type_):
    return [n["text"] for n in out["notes"] if n["type"] == type_]


def test_本物の子プロセスで文書が最後まで処理される(tmp_path):
    out = worker.run_apart(_item(tmp_path))

    assert out["kind"] == "文書"
    assert "text" in out  # render まで通った
    assert Path(out["text_file"]).exists()
    assert Path(out["view_file"]).exists()  # view（#7）まで通った
    assert "parts" not in out  # 中間生成物は返さない


def test_時間切れは未完になり元の項目が残る(tmp_path):
    item = _item(tmp_path)
    out = worker.run_apart(
        item, timeout=1, _argv=[sys.executable, "-c", "import time; time.sleep(10)"]
    )

    assert "時間切れ" in _note_texts(out, "未完")[0]
    assert out["kind"] == "不明"  # 分解されないまま一覧に残る


def test_異常終了は未完になる(tmp_path):
    out = worker.run_apart(
        _item(tmp_path), _argv=[sys.executable, "-c", "import sys; sys.exit(3)"]
    )

    assert "異常終了" in _note_texts(out, "未完")[0]
    assert "3" in _note_texts(out, "未完")[0]


def test_JSONでない返事は未完になる(tmp_path):
    out = worker.run_apart(
        _item(tmp_path), _argv=[sys.executable, "-c", "print('not json')"]
    )

    assert pipeline.has_note(out, "未完")
