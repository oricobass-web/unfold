"""枠（pipeline）の試験。部品は偽物をその場で作って通す。"""

import pytest

import pipeline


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


def test_名前の重複登録は拒まれる():
    pipeline.part("試験用の重複名")(lambda item: item)
    try:
        with pytest.raises(ValueError):
            pipeline.part("試験用の重複名")(lambda item: item)
    finally:
        del pipeline.REGISTRY["試験用の重複名"]
