"""檻（sandbox）の試験。

Windows では本物の AppContainer で、壁が効いていること（許していない場所が
読めない）と、普通の項目が箱の中でも従来どおり分解できることを確かめる。
他の OS では「作れない」と正直に言うことを確かめる（作り物の檻は立てない）。
AppContainer が作れない Windows（CI の実行機など）では、本物の檻の試験は
理由つきで飛ばす。
"""

import subprocess
import sys
from pathlib import Path

import pytest

from unfold import cli
from unfold import intake
from unfold import sandbox
from unfold import worker


def _sample(tmp_path, name="見本.md"):
    doc = tmp_path / name
    doc.write_text("# 見出し\n\n本文です。\n", encoding="utf-8")
    return doc


def _take(tmp_path, doc):
    manifest, run_dir = intake.take(str(doc), str(tmp_path / "work"))
    assert len(manifest) == 1
    return manifest[0], run_dir


def _open_box_or_skip(run_dir):
    box, note = sandbox.open_box(run_dir)
    if box is None:
        pytest.skip(f"この環境では檻が作れない: {note}")
    return box, note


def test_open_box_says_none_elsewhere(tmp_path):
    """Windows 以外では (None, なしの明記) が返る。黙って守りを落とさない。"""
    if sys.platform == "win32":
        pytest.skip("win32 では本物の檻の試験の側で見る")
    box, note = sandbox.open_box(tmp_path)
    assert box is None
    assert "なし" in note


def test_manifest_mentions_box_note(tmp_path):
    """一覧に檻の強さの行が出る。渡さなければ出ない（既存の呼び手の互換）。"""
    text = cli.format_manifest([], tmp_path, "AppContainer（試験）")
    assert "# 砂箱: AppContainer（試験）" in text
    assert "# 砂箱" not in cli.format_manifest([], tmp_path)


def test_cli_no_sandbox_flag(tmp_path, capsys, monkeypatch):
    """--no-sandbox なら檻を立てず、一覧に「なし（--no-sandbox の指定）」が出る。"""
    doc = _sample(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main([str(doc), "--work", str(tmp_path / "work"), "--no-sandbox"]) == 0
    out = capsys.readouterr().out
    assert "# 砂箱: なし（--no-sandbox の指定）" in out


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_box_runs_normal_item(tmp_path):
    """普通の項目は箱の中でも従来どおり分解でき、出力は保存先に書かれる。"""
    item, run_dir = _take(tmp_path, _sample(tmp_path))
    box, note = _open_box_or_skip(run_dir)
    try:
        out = worker.run_apart(item, box=box)
    finally:
        box.close()
    assert "AppContainer" in note
    assert out["kind"] == "文書"
    assert "text" in out and "見出し" in out["text"]
    assert Path(out["text_file"]).is_file()  # 書けるのは保存先だけ、はちゃんと書ける


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_box_blocks_reading_outside(tmp_path):
    """許していない場所の写しは、箱の中の子には読めない（壁が効いている）。

    同じ細工（copy を保存先の外に向ける）が、箱なしなら通ってしまうことも
    合わせて確かめる。差は檻だけ、という形の証明。
    """
    outside = tmp_path / "外の文書.md"
    outside.write_text("# 外\n\n箱の外の文字。\n", encoding="utf-8")
    item, run_dir = _take(tmp_path, _sample(tmp_path))
    tampered = {**item, "copy": str(outside)}

    unboxed = worker.run_apart(dict(tampered))
    assert "text" in unboxed  # 箱なしでは読めてしまう（これが #6 の穴だった）

    box, _note = _open_box_or_skip(run_dir)
    try:
        boxed = worker.run_apart(dict(tampered), box=box)
    finally:
        box.close()
    assert "text" not in boxed  # 箱の中では読めない
    assert any(n["type"] in ("未完", "失敗") for n in boxed.get("notes", []))


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_box_close_removes_grants_and_reopens(tmp_path):
    """close で足した許可が消える。同じプロセスでもう一度開ける（プロファイル再利用）。"""
    item, run_dir = _take(tmp_path, _sample(tmp_path))
    box, _ = _open_box_or_skip(run_dir)
    sid = box._sid_str
    box.close()
    shown = subprocess.run(["icacls", str(run_dir)], capture_output=True, text=True).stdout
    assert sid not in shown  # 保存先から檻の SID が消えている

    box2, note2 = sandbox.open_box(run_dir)  # 開き直せる
    assert box2 is not None, note2
    try:
        out = worker.run_apart(item, box=box2)
        assert out["kind"] == "文書"
    finally:
        box2.close()
