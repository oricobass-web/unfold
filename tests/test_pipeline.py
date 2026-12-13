"""枠（pipeline）の試験。部品は偽物をその場で作って通す。"""

import pytest

from unfold import pipeline


def test_登録した部品が順に呼ばれる():
    registry = {}
    registry["a"] = lambda item: {**item, "通った": item.get("通った", []) + ["a"]}
    registry["b"] = lambda item: {**item, "通った": item.get("通った", []) + ["b"]}
    routes = {"文書": ["a", "b"]}

    out = pipeline.run({"kind": "文書"}, routes=routes, registry=registry)

    assert out["通った"] == ["a", "b"]


def test_知らない種類は素通りする():
    out = pipeline.run({"kind": "謎"}, routes={"文書": ["a"]}, registry={})
    assert out == {"kind": "謎"}


def test_kindの札が無ければ不明として扱う():
    registry = {"x": lambda item: {**item, "通った": ["x"]}}
    routes = {"不明": ["x"]}

    out = pipeline.run({}, routes=routes, registry=registry)

    assert out["通った"] == ["x"]


def test_kindが変わったら新しい列に乗り換える():
    registry = {
        "判定": lambda item: {**item, "kind": "文書"},
        "分解": lambda item: {**item, "通った": item.get("通った", []) + ["分解"]},
    }
    routes = {"不明": ["判定"], "文書": ["分解"]}

    out = pipeline.run({"kind": "不明"}, routes=routes, registry=registry)

    assert out["kind"] == "文書"
    assert out["通った"] == ["分解"]


def test_乗り換えは列の途中でも起きて残りは呼ばれない():
    registry = {
        "a": lambda item: {**item, "kind": "文書"},
        "b": lambda item: {**item, "bは通った": True},
        "c": lambda item: {**item, "cは通った": True},
    }
    routes = {"不明": ["a", "b"], "文書": ["c"]}

    out = pipeline.run({"kind": "不明"}, routes=routes, registry=registry)

    assert "bは通った" not in out  # a で乗り換えたので b は呼ばれない
    assert out["cは通った"] is True


def test_kindを書き合ってもループしない():
    registry = {
        "a": lambda item: {**item, "kind": "B"},
        "b": lambda item: {**item, "kind": "A"},
    }
    routes = {"A": ["a"], "B": ["b"]}

    out = pipeline.run({"kind": "A"}, routes=routes, registry=registry)

    assert out["kind"] == "A"  # A→B→A で、一度通った A には戻らず止まる


def test_語彙に無い注記は拒まれる():
    with pytest.raises(ValueError):
        pipeline.note({"notes": []}, "勝手な新語")


def test_注記は重い順に並ぶ():
    item = pipeline.note({"notes": []}, "食い違い", "警告級")
    item = pipeline.note(item, "未完", "失敗級")

    assert [n["type"] for n in pipeline.sorted_notes(item)] == ["未完", "食い違い"]


def test_注記は種類ごとの上限で畳まれる():
    item = {"notes": []}
    for i in range(pipeline.MAX_NOTES_PER_TYPE + 5):
        item = pipeline.note(item, "食い違い", "x")

    assert len(item["notes"]) == pipeline.MAX_NOTES_PER_TYPE
    assert item["notes_overflow"]["警告"] == {"count": 5, "chars": 5}
    assert item["notes_overflow_types"] == {"食い違い": {"count": 5, "chars": 5}}


def test_ある種類が枠を使い切っても同じ階層の別の種類は残る():
    # 階層で一つの枠だと、先に並べた種類が後ろの種類を場所ごと畳ませる（埋もれ、#13）
    item = {"notes": []}
    for i in range(pipeline.MAX_NOTES_PER_TYPE + 3):
        item = pipeline.note(item, "リンク", "x", line=i, chars=2)
    item = pipeline.note(item, "見えない文字", "U+202E", line=9, chars=1)

    assert item["notes"][-1] == {"type": "見えない文字", "text": "U+202E", "line": 9, "chars": 1}
    assert pipeline.folded(item, ("リンク",)) == {"count": 3, "chars": 6}
    assert pipeline.folded(item, ("見えない文字", "コメント")) is None
    assert pipeline.folded(item, pipeline.ACTIVE_TYPES) == {"count": 3, "chars": 6}


def test_数え終えた畳む分はまとめて足せるが枠が空いていれば拒む():
    item = {"notes": []}
    with pytest.raises(ValueError):
        pipeline.note_folded(item, "コメント", 5, 50)  # 見せられるものを数だけにして隠させない
    with pytest.raises(ValueError):
        pipeline.note_folded(item, "勝手な新語", 1, 1)
    assert pipeline.note_folded(item, "コメント", 0, 0) == item

    for i in range(pipeline.MAX_NOTES_PER_TYPE):
        item = pipeline.note(item, "コメント", "<!--", line=i, chars=7)
    one = pipeline.note(pipeline.note(item, "コメント", "a", chars=10), "コメント", "b", chars=40)
    bulk = pipeline.note_folded(item, "コメント", 2, 50)

    assert bulk == one  # 一件ずつ畳んだのと同じ結果


def test_観察の注記は行と量の場を持てる():
    item = pipeline.note({"notes": []}, "リンク", "https://x", line=5, chars=60)
    assert item["notes"][0] == {"type": "リンク", "text": "https://x", "line": 5, "chars": 60}


def test_一括のnote_manyは一件ずつと同じ結果になる():
    records = [("リンク", "a", 1, 3), ("食い違い", "b", None, None), ("リンク", "c", 2, 4)]

    many = pipeline.note_many({"notes": []}, iter(records))
    one = {"notes": []}
    for type_, text, line, chars in records:
        one = pipeline.note(one, type_, text, line=line, chars=chars)

    assert many == one


def test_畳むときの文字数は抜粋ではなく量で数える():
    item = {"notes": []}
    for _ in range(pipeline.MAX_NOTES_PER_TYPE):
        item = pipeline.note(item, "リンク", "x", chars=1)
    item = pipeline.note(item, "リンク", "頭だけ", chars=100)

    assert item["notes_overflow"]["観察"] == {"count": 1, "chars": 100}


def test_名前の重複登録は拒まれる():
    pipeline.part("試験用の重複名")(lambda item: item)
    try:
        with pytest.raises(ValueError):
            pipeline.part("試験用の重複名")(lambda item: item)
    finally:
        del pipeline.REGISTRY["試験用の重複名"]
