"""取り込み（intake）の試験。fixtures はその場で作る（実データは使わない）。"""

import pytest

import intake


def test_取り込んだファイルが一覧に載る(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")

    manifest = intake.take(src, tmp_path / "work")

    assert len(manifest) == 1
    item = manifest[0]
    assert item["source"] == str(src.resolve())
    assert item["kind"] == "不明"
    assert item["note"] == ""


def test_写しは元と同じバイト列(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"\x00\x01\xff ascii \xe3\x81\x82")

    manifest = intake.take(src, tmp_path / "work")

    from pathlib import Path

    assert Path(manifest[0]["copy"]).read_bytes() == src.read_bytes()
    assert manifest[0]["bytes"] == len(src.read_bytes())


def test_ディレクトリなら中のファイルが全部載る(tmp_path):
    src = tmp_path / "src"
    (src / "deep").mkdir(parents=True)
    (src / "a.txt").write_text("a", encoding="utf-8")
    (src / "deep" / "b.txt").write_text("b", encoding="utf-8")

    manifest = intake.take(src, tmp_path / "work")

    assert len(manifest) == 2
    from pathlib import Path

    assert {Path(m["source"]).name for m in manifest} == {"a.txt", "b.txt"}


def test_同じ名前のファイルでも写しが衝突しない(tmp_path):
    src = tmp_path / "src"
    (src / "x").mkdir(parents=True)
    (src / "y").mkdir()
    (src / "x" / "same.txt").write_text("x", encoding="utf-8")
    (src / "y" / "same.txt").write_text("y", encoding="utf-8")

    manifest = intake.take(src, tmp_path / "work")

    copies = {m["copy"] for m in manifest}
    assert len(copies) == 2


def test_大きすぎるファイルは写すが札が付く(tmp_path):
    src = tmp_path / "big.txt"
    src.write_bytes(b"x" * 100)

    manifest = intake.take(src, tmp_path / "work", max_bytes=10)

    item = manifest[0]
    assert item["note"] == "大きすぎる"
    from pathlib import Path

    assert Path(item["copy"]).exists()  # 写しは作る（分解しないだけ）


def test_見つからないパスは素直に拒む(tmp_path):
    with pytest.raises(FileNotFoundError):
        intake.take(tmp_path / "無い.txt", tmp_path / "work")
