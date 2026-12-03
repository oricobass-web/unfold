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
    assert "文書" in out  # v0.2: detect が枠経由で kind を書く
    saved = list(work.glob("*/manifest.txt"))  # 実行ごとの保存先の中にできる
    assert len(saved) == 1
    assert out.startswith(saved[0].read_text(encoding="utf-8"))  # 一覧の後に分解結果が続く
    assert "\\\\" not in out  # パスは / 表示にして二重バックスラッシュを出さない
    assert "の分解" in out  # v0.3: 文書は分解結果まで出る
    assert len(list(work.glob("*/001.text.txt"))) == 1


def test_失敗した項目があると開かない案内が出る(tmp_path, capsys, monkeypatch):
    import pipeline

    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        cli.worker, "run_apart", lambda item, timeout=None: pipeline.note(item, "未完", "時間切れ")
    )

    rc = cli.main([str(src), "--work", str(tmp_path / "w")])

    assert rc == 0
    out = capsys.readouterr().out
    assert "[失敗] 未完" in out
    assert "ネイティブのアプリで開かないこと" in out


def test_制御文字入りの名前は可視化される():
    assert cli.visible("a\x1b[31mb") == "a\\u001b[31mb"


def test_一覧の保存の衝突も一行のエラーで終わり中身は無傷(tmp_path, capsys, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.txt").write_text("先にある中身", encoding="utf-8")
    monkeypatch.setattr(cli.intake, "take", lambda *a, **k: ([], run_dir))

    rc = cli.main([str(tmp_path), "--work", str(tmp_path / "w")])

    assert rc == 1
    err = capsys.readouterr().err
    assert err.startswith("unfold: ")
    assert "Traceback" not in err
    assert (run_dir / "manifest.txt").read_text(encoding="utf-8") == "先にある中身"


def test_拒んだときは一行のエラーで終わる(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    rc = cli.main([str(tmp_path), "--work", str(tmp_path)])  # 入力と work が同一

    assert rc == 1
    err = capsys.readouterr().err
    assert err.startswith("unfold: ")
    assert "Traceback" not in err
