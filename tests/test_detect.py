"""種類判定（detect）の試験。写しに相当するファイルをその場で作って通す。"""

from unfold import detect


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
    assert _note_texts(out, "バイナリらしさ") == ["頭 5 バイト中、NUL 0 個・ほかの制御文字 0 個"]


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
    assert _note_texts(out, "バイナリらしさ") == ["頭 7 バイト中、NUL 0 個・ほかの制御文字 2 個"]


# --- #41: 不明の観察は、判定の言葉ではなく見た事実を、見たままの綴りで書く ---


def test_頭がzipやPDFの文字だらけのファイルに文字らしいと書かない(tmp_path):
    # 「文字らしい」は事実（制御文字が少ない）でも、「安全な文書」と読まれる口になる
    for name, head in (("a.txt", b"PK\x03\x04"), ("b.xyz", b"%PDF-1.4\n")):
        out = detect.scan(_item(tmp_path, name, head + b"A" * 600))

        text = _note_texts(out, "バイナリらしさ")[0]
        assert "らしい" not in text
        assert text.startswith("頭 512 バイト中、NUL 0 個・ほかの制御文字 ")  # 見るのは頭の 512 バイトまで


def test_バイナリらしさはNULとほかの制御文字を数えて言う(tmp_path):
    out = detect.scan(_item(tmp_path, "a.xyz", b"\x00\x00\x01\x1b\t\r\nabc"))

    # タブ・CR・LF は制御文字に数えない。NUL は別に数える
    assert _note_texts(out, "バイナリらしさ") == ["頭 10 バイト中、NUL 2 個・ほかの制御文字 2 個"]


def test_拡張子の観察は書かれた綴りのまま(tmp_path):
    cases = {"a.XYZ": ".XYZ", "b.Tar.GZ": ".GZ", "file.": ".", "noext": "（なし）", ".profile": "（なし）", "..": "（なし）"}
    for name, shown in cases.items():
        out = detect.scan(_item(tmp_path, name, b"hello"))
        assert _note_texts(out, "拡張子") == [shown], name


def test_大文字の拡張子でも種類の判定は変わらない(tmp_path):
    assert detect.scan(_item(tmp_path, "A.MD", "本文".encode("utf-8")))["kind"] == "文書"
    assert detect.scan(_item(tmp_path, "A.PY", b"x = 1\n"))["kind"] == "コード"


def test_観察の量は見た対象の量(tmp_path):
    out = detect.scan(_item(tmp_path, "a.XYZ", b"0123456789" * 100))
    chars = {n["type"]: n["chars"] for n in out["notes"]}
    assert chars == {"拡張子": 4, "マジックバイト": 8, "バイナリらしさ": 512}  # 拡張子は字数、ほかは見たバイト数

    out = detect.scan(_item(tmp_path, "noext", b""))
    assert {n["type"]: n["chars"] for n in out["notes"]} == {"拡張子": 0, "バイナリらしさ": 0}


def test_不明の観察は一覧の一行に全部並ぶ数に収まる(tmp_path):
    # 不明は分解に進まないので、一覧の一行だけが見え場。観察を四つにすると黙って畳まれる
    from unfold import cli

    out = detect.scan(_item(tmp_path, "a.txt", b"PK\x03\x04" + b"A" * 600))
    observed = [n for n in out["notes"] if detect.pipeline.NOTE_TYPES[n["type"]] == "観察"]

    assert len(observed) <= cli.MANIFEST_MAX_PER_LEVEL
    line = cli._notes_text(out)
    assert "] ほか " not in line  # 畳まれると「[観察] ほか n 件」が出る
    for n in observed:
        assert n["text"] in line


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
    from unfold import pipeline

    # detect が「文書」と書くと、枠は文書の列（unfold から view まで）に乗り換える。その部品が
    # 登録されていないと KeyError になる。ほかの試験ファイルが先に import してくれることに
    # 頼らず、ここで登録する（このファイルだけを回しても通るように。#41 で気づいた）
    from unfold import hidden, reconcile, render, unclear, unfold, view  # noqa: E401, F401

    item = _item(tmp_path, "a.md", "本文".encode("utf-8"))
    out = pipeline.run(item)
    assert out["kind"] == "文書"


def test_空のファイルは拡張子の言い分どおり(tmp_path):
    out = detect.scan(_item(tmp_path, "a.txt", b""))
    assert out["kind"] == "文書"


def test_判定は写しの頭だけを読む(tmp_path, monkeypatch):
    # #34: 全量を読んでから 512 バイトに切っていた。大きい写しでも読む量は頭だけにする
    import pathlib

    item = _item(tmp_path, "big.txt", b"a" * (2 * 1024 * 1024))

    asked = []
    real_open = open

    class Spy:
        def __init__(self, f):
            self.f = f

        def read(self, n=-1):
            asked.append(n)
            return self.f.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

    def no_full_read(self):
        raise AssertionError("写しを全量で読んでいる")

    monkeypatch.setattr(detect, "open", lambda path, mode: Spy(real_open(path, mode)), raising=False)
    monkeypatch.setattr(pathlib.Path, "read_bytes", no_full_read)

    out = detect.scan(item)

    assert out["kind"] == "文書"
    assert asked == [detect.HEAD_BYTES]


def test_頭より短い写しや空の写しでも判定できる(tmp_path):
    assert detect.scan(_item(tmp_path, "a.txt", b"hi"))["kind"] == "文書"
    assert detect.scan(_item(tmp_path, "b.bin", b""))["kind"] == "不明"
