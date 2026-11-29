"""cli の試験: 入口から出口まで通して、manifest が画面と work/ に出ること。"""

from pathlib import Path

import cli


def test_cliが一覧を表示してmanifestを書き出す(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")
    work = tmp_path / "work"

    rc = cli.main([str(src), "--work", str(work)])

    assert rc == 0
    out = capsys.readouterr().out
    assert "a.txt" in out
    assert "不明" in out
    saved = list(work.glob("*/manifest.txt"))  # 実行ごとの保存先の中にできる
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == out


def test_制御文字入りの名前は可視化される():
    assert cli.visible("a\x1b[31mb") == "a\\u001b[31mb"


def test_拒んだときは一行のエラーで終わる(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    rc = cli.main([str(tmp_path), "--work", str(tmp_path)])  # 入力と work が同一

    assert rc == 1
    err = capsys.readouterr().err
    assert err.startswith("unfold: ")
    assert "Traceback" not in err
