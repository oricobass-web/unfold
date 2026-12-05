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


def test_許す時間は大きさに応じて伸び天井で止まる():
    mb = 1_000_000
    assert worker.time_allowed({"bytes": 5}) == worker.TIMEOUT_SECONDS  # 小さいものは土台のまま
    assert worker.time_allowed({"bytes": 300_000}) == worker.TIMEOUT_SECONDS
    assert worker.time_allowed({"bytes": 5 * mb}) == worker.TIMEOUT_SECONDS + 5 * worker.TIMEOUT_PER_MB
    assert worker.time_allowed({"bytes": 10 * mb}) == worker.TIMEOUT_SECONDS + 10 * worker.TIMEOUT_PER_MB
    assert worker.time_allowed({"bytes": 5000 * mb}) == worker.TIMEOUT_MAX_SECONDS  # どんな大きさでも天井まで
    # 大きさの上限（10MB）いっぱいの文書が、天井に当たらず幅をもらえること
    assert worker.TIMEOUT_SECONDS + 10 * worker.TIMEOUT_PER_MB <= worker.TIMEOUT_MAX_SECONDS


def test_大きさの札が無いか変なら土台の時間になる():
    for item in ({}, {"bytes": None}, {"bytes": "9999999999"}, {"bytes": -5}, {"bytes": 1e12}):
        assert worker.time_allowed(item) == worker.TIMEOUT_SECONDS


def test_時間を省くと大きさに応じた秒数で子を待つ(tmp_path, monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        raise worker.subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(worker.subprocess, "run", fake_run)
    item = {**_item(tmp_path), "bytes": 4_000_000}

    out = worker.run_apart(item)
    assert seen["timeout"] == worker.TIMEOUT_SECONDS + 4 * worker.TIMEOUT_PER_MB
    assert f"時間切れ（{seen['timeout']} 秒）" in _note_texts(out, "未完")[0]  # 何秒待ったかが一覧に出る

    worker.run_apart(item, timeout=3)
    assert seen["timeout"] == 3  # 指定すれば固定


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
