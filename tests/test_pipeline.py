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


def test_名前の重複登録は拒まれる():
    pipeline.part("試験用の重複名")(lambda item: item)
    try:
        with pytest.raises(ValueError):
            pipeline.part("試験用の重複名")(lambda item: item)
    finally:
        del pipeline.REGISTRY["試験用の重複名"]
