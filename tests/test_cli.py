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
    assert (work / "manifest.txt").read_text(encoding="utf-8") == out


def test_制御文字入りの名前は可視化される():
    assert cli.visible("a\x1b[31mb") == "a\\u001b[31mb"
