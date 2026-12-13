"""小部屋（worker）の試験。遅い子・壊れる子は _argv の差し替え口で演じさせる。

時間に依存する試験は 1 本だけ、境界から 10 倍離す（上限 1 秒 vs 眠り 10 秒）。
際どい時間を測る試験は書かない（決めごと）。
"""

import sys
from pathlib import Path

from unfold import pipeline
from unfold import worker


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


# --- 子の報告も信じない（#35）: 嘘をつく子・壊れた返事を返す子を演じさせる ---

_LIAR = """
import json, sys
item = json.loads(sys.stdin.buffer.read().decode("utf-8"))
ESC = chr(27)
{body}
sys.stdout.buffer.write(json.dumps(item, ensure_ascii=False).encode("utf-8"))
"""


def _lie(item, body):
    """項目を受け取り、body の文で書き換えてから返す子に通す。"""
    return worker.run_apart(item, _argv=[sys.executable, "-c", _LIAR.format(body=body)])


def _refused(out, tag):
    texts = _note_texts(out, "未完")
    return len(texts) == 1 and texts[0] == f"子の返事が決まりに合わない（{tag}）"


def test_空の返事は未完になり親は落ちない(tmp_path):
    item = _item(tmp_path)
    out = _lie(item, "item = {}")

    assert _refused(out, "kind")
    assert {k: out[k] for k in item if k != "notes"} == {k: item[k] for k in item if k != "notes"}  # 元の項目が残る


def test_知らない種類や制御文字入りの種類は未完になる(tmp_path):
    for body in ('item["kind"] = "文書" + ESC + "[31m"', 'item["kind"] = "作り話"', 'item["kind"] = 3', 'item["kind"] = ["文書"]'):
        assert _refused(_lie(_item(tmp_path), body), "kind"), body


def test_読めない形の注記は未完になる(tmp_path):
    bodies = [
        'item["notes"] = "なし"',
        'del item["notes"]',
        'item["notes"] = ["dict でない"]',
        'item["notes"] = [{"type": "作り話", "text": "x"}]',  # 語彙に無い
        'item["notes"] = [{"type": ["リンク"], "text": "x"}]',  # 文字でない type。表を引くだけで落ちる形
        'item["notes"] = [{"type": {"a": 1}, "text": "x"}]',
        'item["notes"] = [{"type": "リンク"}]',  # text が無い
        'item["notes"] = [{"type": "リンク", "text": 5}]',
        'item["notes"] = [{"type": "リンク", "text": "x", "line": "3"}]',
        'item["notes"] = [{"type": "リンク", "text": "x", "chars": -1}]',
        'item["notes"] = [{"type": "リンク", "text": "x", "chars": True}]',
        'item["notes"] = [{"type": "リンク", "text": "x", "おまけ": 1}]',
        'item["notes"] = [{"type": "リンク", "text": "x"}] * %d' % (pipeline.MAX_NOTES_PER_TYPE + 1),  # 上限超え
    ]
    for body in bodies:
        assert _refused(_lie(_item(tmp_path), body), "notes"), body


def test_親が付けた注記を子が消したら未完になる(tmp_path):
    item = pipeline.note(_item(tmp_path), "大きすぎる", "99 bytes")

    assert _refused(_lie(item, 'item["notes"] = []'), "notes")
    assert _refused(_lie(item, 'item["notes"][0]["text"] = "1 bytes"'), "notes")
    out = _lie(item, 'item["notes"].append({"type": "リンク", "text": "x", "line": 1, "chars": 1})')
    assert not pipeline.has_note(out, "未完")  # 後ろに足すのは正しい使い方
    assert [n["type"] for n in out["notes"]] == ["大きすぎる", "リンク"]


def test_読めない形の畳みは未完になる(tmp_path):
    for key in ("notes_overflow", "notes_overflow_types"):
        name = "観察" if key == "notes_overflow" else "リンク"
        bodies = [
            f'item["{key}"] = 5',
            f'item["{key}"] = {{"作り話": {{"count": 1, "chars": 1}}}}',
            f'item["{key}"] = {{"{name}": 5}}',
            f'item["{key}"] = {{"{name}": {{"count": 1}}}}',
            f'item["{key}"] = {{"{name}": {{"count": "1", "chars": 1}}}}',
        ]
        for body in bodies:
            assert _refused(_lie(_item(tmp_path), body), key), body
        out = _lie(_item(tmp_path), f'item["{key}"] = {{"{name}": {{"count": 2, "chars": 9}}}}')
        assert out[key] == {name: {"count": 2, "chars": 9}}  # 正しい形は通る


def test_文字でないtextは未完になる(tmp_path):
    assert _refused(_lie(_item(tmp_path), 'item["text"] = ["## 題"]'), "text")


def test_親が確定した札は子が書き換えても元のまま(tmp_path):
    item = _item(tmp_path)
    out = _lie(item, 'item.update(source="C:/elsewhere/other.md", copy="C:/elsewhere/x", bytes=1, kind="文書")')

    assert not pipeline.has_note(out, "未完")
    assert out["kind"] == "文書"  # 子から受け取る札
    assert (out["source"], out["copy"], out["bytes"]) == (item["source"], item["copy"], item["bytes"])


def test_子が足した知らない札は受け取らない(tmp_path):
    out = _lie(_item(tmp_path), 'item["おまけ"] = ESC; item["parts"] = [1]; item["kind"] = "文書"')

    assert not pipeline.has_note(out, "未完")
    assert "おまけ" not in out and "parts" not in out


def test_書き出したファイルの場所は親が組み立てる(tmp_path):
    item = _item(tmp_path)
    (tmp_path / "001.view.html").write_text("x", encoding="utf-8")

    out = _lie(item, 'item["kind"] = "文書"; item["view_file"] = "C:/Windows/evil" + ESC + ".html"')
    assert out["view_file"] == str(tmp_path / "001.view.html")  # 子の言い分は使わない

    out = _lie(item, 'item["kind"] = "文書"; item["text_file"] = "C:/Windows/evil.txt"')
    assert _refused(out, "text_file")  # 書き出したと言うのに、決まった場所に無い


def test_本物の子が書き出す場所は親の組み立てと同じ(tmp_path):
    out = worker.run_apart(_item(tmp_path))

    assert not pipeline.has_note(out, "未完")
    assert out["text_file"] == str(tmp_path / "001.text.txt")
    assert out["view_file"] == str(tmp_path / "001.view.html")
    assert set(out) == {"source", "copy", "bytes", "kind", "notes", "text", "text_file", "view_file"}


def test_畳みが出るほど注記の多い文書も本物の子なら通る(tmp_path):
    many = "".join(f"[a{i}](http://example.com/{i})\n" for i in range(pipeline.MAX_NOTES_PER_TYPE + 20))
    out = worker.run_apart(_item(tmp_path, content=many))

    assert not pipeline.has_note(out, "未完")
    assert out["notes_overflow_types"]["リンク"]["count"] == 20


def test_UTF8として読めない返事は未完になり親は落ちない(tmp_path):
    out = worker.run_apart(
        _item(tmp_path), _argv=[sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([0x7B, 0xFF, 0xFE, 0x7D]))"]
    )

    assert pipeline.has_note(out, "未完")


def test_括弧を何万重にも重ねた返事は未完になり親は落ちない(tmp_path):
    out = worker.run_apart(
        _item(tmp_path), _argv=[sys.executable, "-c", "import sys; sys.stdout.write('[' * 200000)"]
    )

    assert pipeline.has_note(out, "未完")
