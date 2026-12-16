"""#63 電力の絞りの解除の試験（設計図 docs/designs/issue-63-worker-power.md 版 1）。

親が、檻の中に作った読み係の子ハンドルに対してだけ、実行速度の絞りの解除を
OS に頼む。この試験が見るのは設計図の P1〜P3・P6 の機械で確かめられる部分:

- P1: 作れた子ごとに一回、正しいクラス・構造体・大きさで設定する。作成失敗には設定しない
- P2: API が無い・失敗戻り値・OS の拒否・混在でも、読み取りは檻のまま続き、成否が正しく数えられる
- P3: 一覧の表示契約（全部成功・全部失敗・混在・未試行・対象外の区別。既存の呼び出し互換）
- P6: 時間切れでも現行の未完と片付けのまま（設定の成否の両経路）

本物の檻が要る試験は win32 だけで、作れない環境では理由つきで飛ばす。
作り物（偽の kernel）の試験はどの OS でも走る。
"""

import ctypes as ct
import sys
import types
from ctypes import wintypes as wt
from pathlib import Path

import pytest

from unfold import cli
from unfold import intake
from unfold import sandbox
from unfold import worker


# --- 偽の kernel で _release_throttle の契約を見る（どの OS でも走る） ---------


class _FakeKernel:
    """SetProcessInformation の呼ばれ方を記録する作り物。"""

    def __init__(self, ret=1, raise_=None):
        self.calls = []
        self._ret = ret
        self._raise = raise_

        def fn(hprocess, cls, pstate, size):
            if self._raise is not None:
                raise self._raise
            state = ct.cast(pstate, ct.POINTER(sandbox._POWER_THROTTLING_STATE)).contents
            self.calls.append({
                "hprocess": hprocess,
                "class": cls,
                "size": size,
                "version": state.Version,
                "control": state.ControlMask,
                "state": state.StateMask,
            })
            return self._ret

        self.SetProcessInformation = fn


def test_解除はクラスと構造体と大きさを正しく渡す():
    fake = _FakeKernel(ret=1)
    assert sandbox._release_throttle(fake, 1234) is True
    assert len(fake.calls) == 1
    c = fake.calls[0]
    assert c["class"] == 4  # ProcessPowerThrottling
    assert c["size"] == ct.sizeof(sandbox._POWER_THROTTLING_STATE)
    assert ct.sizeof(sandbox._POWER_THROTTLING_STATE) == 3 * ct.sizeof(wt.ULONG)
    assert c["version"] == 1  # PROCESS_POWER_THROTTLING_CURRENT_VERSION
    assert c["control"] == 0x1  # EXECUTION_SPEED だけ
    assert c["state"] == 0  # 0 = 絞らない
    # 型の宣言がハンドル幅で付いている（64bit でハンドルが切り詰められない）
    assert fake.SetProcessInformation.argtypes[0] is wt.HANDLE


def test_解除はAPIが無ければ失敗として続く():
    class NoApi:
        pass

    assert sandbox._release_throttle(NoApi(), 1234) is False


def test_解除は失敗戻り値とOSの拒否を失敗に数える():
    assert sandbox._release_throttle(_FakeKernel(ret=0), 1234) is False
    assert sandbox._release_throttle(_FakeKernel(raise_=OSError("拒否")), 1234) is False


def test_解除は想定外の例外を隠さない():
    with pytest.raises(RuntimeError):
        sandbox._release_throttle(_FakeKernel(raise_=RuntimeError("想定外")), 1234)


# --- 表示の契約（どの OS でも走る） -------------------------------------------


def _box_with(results):
    return types.SimpleNamespace(power_results=results)


def test_電力の行の文言は五つの場合を区別する():
    assert "対象外" in sandbox.power_note(None)
    assert "未試行" in sandbox.power_note(_box_with([]))
    all_ok = sandbox.power_note(_box_with([True, True]))
    assert "設定した" in all_ok and "2 件" in all_ok and "保証ではない" in all_ok
    all_ng = sandbox.power_note(_box_with([False]))
    assert "できず" in all_ng and "1 件" in all_ng
    mixed = sandbox.power_note(_box_with([True, False, False]))
    assert "成功 1 件" in mixed and "失敗 2 件" in mixed
    # 混在が一律成功に見えないこと
    assert "設定した（" not in mixed


def test_manifestの電力の行は渡したときだけ出る():
    text = cli.format_manifest([], Path("w"), "檻", "解除を設定した（1 件）")
    assert "# 電力の絞り: 解除を設定した（1 件）" in text
    assert "# 砂箱: 檻" in text  # 檻の行と別の行
    # 渡さなければ出ない（既存の呼び出し互換。位置引数の古い形も変わらない）
    assert "# 電力の絞り" not in cli.format_manifest([], Path("w"), "檻")
    assert "# 電力の絞り" not in cli.format_manifest([], Path("w"))


def test_cliは檻の無い実行で対象外と書く(tmp_path, capsys, monkeypatch):
    doc = tmp_path / "見本.md"
    doc.write_text("# 見出し\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert cli.main([str(doc), "--work", str(tmp_path / "work"), "--no-sandbox"]) == 0
    out = capsys.readouterr().out
    assert "# 電力の絞り: 対象外" in out


# --- 本物の檻での試験（win32 だけ。作れなければ飛ばす） -----------------------


def _take(tmp_path, text="# 見出し\n\n本文です。\n"):
    doc = tmp_path / "見本.md"
    doc.write_text(text, encoding="utf-8")
    manifest, run_dir = intake.take(str(doc), str(tmp_path / "work"))
    return manifest[0], run_dir


def _open_box_or_skip(run_dir):
    box, note = sandbox.open_box(run_dir)
    if box is None:
        pytest.skip(f"この環境では檻が作れない: {note}")
    return box


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_子ごとに一回数えられ読み取りは成立する(tmp_path):
    src = tmp_path / "入"
    src.mkdir()
    (src / "甲.md").write_text("# 見出し\n\n本文です。\n", encoding="utf-8")
    (src / "乙.md").write_text("# 見出し\n\n別の本文。\n", encoding="utf-8")
    manifest, run_dir = intake.take(str(src), str(tmp_path / "work"))
    box = _open_box_or_skip(run_dir)
    try:
        out1 = worker.run_apart(dict(manifest[0]), box=box)
        out2 = worker.run_apart(dict(manifest[1]), box=box)
    finally:
        box.close()
    assert out1["kind"] == "文書" and out2["kind"] == "文書"
    assert len(box.power_results) == 2  # 子ふたつに一回ずつ
    assert all(isinstance(r, bool) for r in box.power_results)


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_作成失敗には設定せず数えない(tmp_path):
    item, run_dir = _take(tmp_path)
    box = _open_box_or_skip(run_dir)
    try:
        box._python = Path(r"C:\存在しない\python.exe")  # CreateProcessW を確実に失敗させる
        out = worker.run_apart(dict(item), box=box)
    finally:
        box.close()
    assert box.power_results == []  # 作れなかった子は数えない（未試行のまま）
    assert any(n["type"] in ("未完", "失敗") for n in out.get("notes", []))


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_解除が失敗しても檻のまま読み取りが続く(tmp_path, monkeypatch):
    item, run_dir = _take(tmp_path)
    box = _open_box_or_skip(run_dir)
    try:
        monkeypatch.setattr(sandbox, "_release_throttle", lambda kernel, h: False)
        out = worker.run_apart(dict(item), box=box)
    finally:
        box.close()
    assert out["kind"] == "文書" and "text" in out  # 読み取りは成立
    assert box.power_results == [False]
    assert "できず" in sandbox.power_note(box)


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_混在は成功と失敗を分けて数える(tmp_path, monkeypatch):
    item, run_dir = _take(tmp_path)
    box = _open_box_or_skip(run_dir)
    seq = iter([True, False])
    try:
        monkeypatch.setattr(sandbox, "_release_throttle", lambda kernel, h: next(seq))
        worker.run_apart(dict(item), box=box)
        worker.run_apart(dict(item), box=box)
    finally:
        box.close()
    assert box.power_results == [True, False]
    assert "成功 1 件・失敗 1 件" in sandbox.power_note(box)


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
def test_cliは空入力で未試行と書く(tmp_path, capsys, monkeypatch):
    empty = tmp_path / "空"
    empty.mkdir()
    monkeypatch.chdir(tmp_path)
    assert cli.main([str(empty), "--work", str(tmp_path / "work")]) == 0
    out = capsys.readouterr().out
    if "# 砂箱: なし" in out:
        pytest.skip("この環境では檻が作れない（未試行の行は檻がある環境で見る）")
    assert "# 電力の絞り: 未試行" in out


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
@pytest.mark.parametrize("release_ok", [True, False])
def test_異常終了は設定の成否によらず現行どおり(tmp_path, monkeypatch, release_ok):
    # 試験席の検収（2026-12-17）で「異常終了×設定成否の組が製品の試験に無い」と
    # 指摘された分。箱の中の子が読めない写しで失敗しても、現行の未完と片付けのまま
    item, run_dir = _take(tmp_path)
    box = _open_box_or_skip(run_dir)
    broken = {**item, "copy": str(tmp_path / "存在しない写し.md")}
    try:
        monkeypatch.setattr(sandbox, "_release_throttle", lambda kernel, h: release_ok)
        out = worker.run_apart(broken, box=box)
    finally:
        box.close()  # 異常終了でも片付けまで届く
    assert any(n["type"] in ("未完", "失敗") for n in out.get("notes", []))
    assert box.power_results == [release_ok]  # 失敗した実行でも試行は一回だけ数える


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer は Windows だけ")
@pytest.mark.parametrize("release_ok", [True, False])
def test_時間切れは設定の成否によらず現行どおり(tmp_path, monkeypatch, release_ok):
    item, run_dir = _take(tmp_path, "長い。" * 2000)
    box = _open_box_or_skip(run_dir)
    try:
        monkeypatch.setattr(sandbox, "_release_throttle", lambda kernel, h: release_ok)
        out = worker.run_apart(dict(item), timeout=0.001, box=box)
    finally:
        box.close()  # 時間切れでも片付けまで届く（ここで例外が出ないこと）
    assert any(n["type"] == "未完" and "時間切れ" in n["text"] for n in out.get("notes", []))
    assert box.power_results == [release_ok]  # 時間切れでも試行は一回だけ数える
