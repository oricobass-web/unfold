"""種類判定（detect）の試験。写しに相当するファイルをその場で作って通す。"""

import detect


def _item(tmp_path, name, content: bytes, notes=None):
    copy = tmp_path / "001"
    copy.write_bytes(content)
    return {
        "source": str(tmp_path / name),
        "copy": str(copy),
        "bytes": len(content),
        "kind": "不明",
        "notes": notes or [],
    }


def _note_texts(out, type_):
    return [n["text"] for n in out["notes"] if n["type"] == type_]


def test_mdとtxtは文書になる(tmp_path):
    out = detect.scan(_item(tmp_path, "a.md", "# 見出し\n本文".encode("utf-8")))
    assert out["kind"] == "文書"
    assert out["notes"] == []


def test_pyはコードになる(tmp_path):
    out = detect.scan(_item(tmp_path, "a.py", b"print('hi')\n"))
    assert out["kind"] == "コード"


def test_知らない拡張子の不明には観察が付く(tmp_path):
    out = detect.scan(_item(tmp_path, "a.xyz", b"hello"))

    assert out["kind"] == "不明"
    assert [n["type"] for n in out["notes"]] == ["拡張子", "マジックバイト", "バイナリらしさ"]
    assert _note_texts(out, "拡張子") == [".xyz"]
    assert _note_texts(out, "マジックバイト") == ["68 65 6c 6c 6f"]
    assert _note_texts(out, "バイナリらしさ") == ["文字らしい"]


def test_マジックバイトは頭の8バイトまでで量が付く(tmp_path):
    out = detect.scan(_item(tmp_path, "a.xyz", b"0123456789"))

    magic = next(n for n in out["notes"] if n["type"] == "マジックバイト")
    assert magic["text"] == "30 31 32 33 34 35 36 37"
    assert magic["chars"] == 8


def test_拡張子なしの空ファイルも観察で黙らない(tmp_path):
    out = detect.scan(_item(tmp_path, "noext", b""))

    assert out["kind"] == "不明"
    assert _note_texts(out, "拡張子") == ["（なし）"]
    assert _note_texts(out, "バイナリらしさ") == ["空（0 バイト）"]
    assert _note_texts(out, "マジックバイト") == []  # 頭が無いものは無いと言う（作らない）


def test_食い違いで不明に倒れた項目にも観察が付く(tmp_path):
    out = detect.scan(_item(tmp_path, "a.txt", b"PK\x03\x04zip"))

    assert [n["type"] for n in out["notes"]] == ["食い違い", "拡張子", "マジックバイト", "バイナリらしさ"]
    assert _note_texts(out, "バイナリらしさ") == ["バイナリらしい"]


def test_拡張子は文書でも中身がzipなら食い違い(tmp_path):
    out = detect.scan(_item(tmp_path, "a.txt", b"PK\x03\x04zipzipzip"))
    assert out["kind"] == "不明"
    assert "zip" in _note_texts(out, "食い違い")[0]


def test_拡張子は文書でも中身がバイナリなら食い違い(tmp_path):
    out = detect.scan(_item(tmp_path, "a.txt", b"\x00\x01\x02\x03binary"))
    assert out["kind"] == "不明"
    assert "バイナリ" in _note_texts(out, "食い違い")[0]


def test_実行ファイルの頭は拡張子に関わらず不明に倒す(tmp_path):
    out = detect.scan(_item(tmp_path, "a.md", b"MZ\x90\x00program"))
    assert out["kind"] == "不明"
    assert "実行ファイル" in _note_texts(out, "食い違い")[0]


def test_既にある札は消さずに食い違いと観察を足す(tmp_path):
    out = detect.scan(
        _item(tmp_path, "a.txt", b"PK\x03\x04", notes=[{"type": "大きすぎる", "text": ""}])
    )
    assert [n["type"] for n in out["notes"]] == [
        "大きすぎる", "食い違い", "拡張子", "マジックバイト", "バイナリらしさ"
    ]


def test_枠経由でも不明の列からdetectが呼ばれる(tmp_path):
    import pipeline

    item = _item(tmp_path, "a.md", "本文".encode("utf-8"))
    out = pipeline.run(item)
    assert out["kind"] == "文書"


def test_空のファイルは拡張子の言い分どおり(tmp_path):
    out = detect.scan(_item(tmp_path, "a.txt", b""))
    assert out["kind"] == "文書"
