"""取り込み（intake）の試験。fixtures はその場で作る（実データは使わない）。"""

from pathlib import Path

import pytest

from unfold import intake


def test_取り込んだファイルが一覧に載る(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")

    manifest, run_dir = intake.take(src, tmp_path / "work")

    assert len(manifest) == 1
    item = manifest[0]
    assert item["source"] == str(src.resolve())
    assert item["kind"] == "不明"
    assert item["notes"] == []
    assert Path(item["copy"]).parent == run_dir


def test_写しは元と同じバイト列(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"\x00\x01\xff ascii \xe3\x81\x82")

    manifest, _ = intake.take(src, tmp_path / "work")

    assert Path(manifest[0]["copy"]).read_bytes() == src.read_bytes()
    assert manifest[0]["bytes"] == len(src.read_bytes())


def test_ディレクトリなら中のファイルが全部載る(tmp_path):
    src = tmp_path / "src"
    (src / "deep").mkdir(parents=True)
    (src / "a.txt").write_text("a", encoding="utf-8")
    (src / "deep" / "b.txt").write_text("b", encoding="utf-8")

    manifest, _ = intake.take(src, tmp_path / "work")

    assert len(manifest) == 2
    assert {Path(m["source"]).name for m in manifest} == {"a.txt", "b.txt"}


def test_大きすぎるファイルは写すが札が付く(tmp_path):
    src = tmp_path / "big.txt"
    src.write_bytes(b"x" * 100)

    manifest, _ = intake.take(src, tmp_path / "work", max_bytes=10)

    item = manifest[0]
    assert [n["type"] for n in item["notes"]] == ["大きすぎる"]
    assert Path(item["copy"]).exists()  # 写しは作る（分解しないだけ）


def test_見つからないパスは素直に拒む(tmp_path):
    with pytest.raises(FileNotFoundError):
        intake.take(tmp_path / "無い.txt", tmp_path / "work")


# --- K のレビュー指摘（issue #19）への守り ---


def test_入力と作業用ディレクトリが同一なら拒む(tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    with pytest.raises(ValueError):
        intake.take(tmp_path, tmp_path)


def test_入力が作業用ディレクトリの中でも拒む(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    inside = work / "manifest.txt"
    inside.write_text("前回の一覧", encoding="utf-8")
    with pytest.raises(ValueError):
        intake.take(inside, work)


def test_入力配下の作業用ディレクトリは走査から除外する(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a", encoding="utf-8")
    work = src / "work"  # 作業用ディレクトリが入力の中にある

    first, _ = intake.take(src, work)
    second, _ = intake.take(src, work)  # 前回の写しがあっても

    assert len(first) == 1
    assert len(second) == 1  # 件数が増えない


def test_実行ごとに保存先が分かれ既存の写しを上書きしない(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("一回目", encoding="utf-8")
    work = tmp_path / "work"

    _, run1 = intake.take(src, work)
    src.write_text("二回目", encoding="utf-8")
    manifest2, run2 = intake.take(src, work)

    assert run1 != run2
    assert (run1 / "001.txt").read_text(encoding="utf-8") == "一回目"  # 前回の写しが残る
    assert Path(manifest2[0]["copy"]).read_text(encoding="utf-8") == "二回目"


def test_原本と同名の衝突でも原本に書かない(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "002_b.txt").write_text("ORIGINAL", encoding="utf-8")
    (src / "b.txt").write_text("other", encoding="utf-8")

    intake.take(src, tmp_path / "work")

    assert (src / "002_b.txt").read_text(encoding="utf-8") == "ORIGINAL"


def test_長い拡張子は写しの名前に引き継がない(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    long_ext = "a." + "x" * 30  # 拡張子が MAX_SUFFIX を超える名前
    (src / long_ext).write_text("x", encoding="utf-8")

    manifest, _ = intake.take(src, tmp_path / "work")

    assert Path(manifest[0]["copy"]).name == "001"  # 拡張子ごと落とす
    assert Path(manifest[0]["source"]).name == long_ext  # 元の拡張子は manifest が保持


def test_写し先が先に作られていたら切り詰めず中止する(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("new", encoding="utf-8")
    dst = tmp_path / "001.txt"
    dst.write_text("既にある中身", encoding="utf-8")

    with pytest.raises(FileExistsError):
        intake._copy_new(src, dst)

    assert dst.read_text(encoding="utf-8") == "既にある中身"  # 上書きも切り詰めもしない


def test_bytesと大きすぎる札は写した結果から確定する(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"x" * 100)

    manifest, _ = intake.take(src, tmp_path / "work", max_bytes=10)

    item = manifest[0]
    assert item["bytes"] == Path(item["copy"]).stat().st_size  # 写し自身の大きさ
    assert [n["type"] for n in item["notes"]] == ["大きすぎる"]


def test_写しの名前は連番と拡張子だけで長い名前でも写せる(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    long_name = "長" * 80 + ".txt"
    (src / long_name).write_text("x", encoding="utf-8")

    manifest, _ = intake.take(src, tmp_path / "work")

    assert Path(manifest[0]["copy"]).name == "001.txt"
    assert Path(manifest[0]["source"]).name == long_name  # 元の名前は manifest が保持
