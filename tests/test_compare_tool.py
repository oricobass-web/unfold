"""比較道具（tools/power_compare.py）の試験（設計図 issue-63-comparison-tool 版 1 の C1〜C9）。

CLI・時計・条件取得は作り物に置き換え、長い待機を持ち込まない（C9 だけ実 CLI）。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location("power_compare", ROOT / "tools" / "power_compare.py")
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)


class FakeClock:
    """手で進める単調時計。"""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, secs):
        self.now += secs


@pytest.fixture
def quiet_machine(monkeypatch):
    """条件取得を即答の作り物にする（本物は powershell を呼んで遅い）。"""
    monkeypatch.setattr(pc, "_machine_info", lambda deadline: {"os": "fake"})
    monkeypatch.setattr(pc, "_cpu_load", lambda deadline: 1.0)


def _repo_dirs(tmp_path):
    base = tmp_path / "base-repo"
    impl = tmp_path / "impl-repo"
    base.mkdir(exist_ok=True)
    impl.mkdir(exist_ok=True)
    return base, impl


def _write_side(work_dir, manifest="# 見本\n001 文書", files=None):
    rd = Path(work_dir) / "run"
    rd.mkdir(parents=True)
    (rd / "manifest.txt").write_text(manifest, encoding="utf-8")
    for name, content in (files if files is not None else {"a.txt": "A"}).items():
        (rd / name).write_text(content, encoding="utf-8")


def _fake_cli(plan, calls=None):
    """plan[(repo名, 入力名)] = {"status": ..., "files": ..., "manifest": ...}。

    status が「完了」の側だけ出力を作る。calls に (repo名, 入力名, 残り秒) を記録。
    """

    def run(repo, input_path, work_dir, budget, deadline):
        key = (Path(repo).name, Path(input_path).name)
        spec = plan[key]
        if calls is not None:
            calls.append((key, round(deadline.remaining(), 1), budget))
        if deadline.expired():
            return {"repo": str(repo), "秒": None, "結果": "未実施（全体打切り）",
                    "負荷前": None, "負荷後": None, "電力の行": None}
        if spec.get("advance"):
            deadline.clock.advance(spec["advance"])
        if spec["status"] == "完了" and not spec.get("no_output"):
            _write_side(work_dir, manifest=spec.get("manifest", "# 見本\n001 文書"),
                        files=spec.get("files"))
        return {"repo": str(repo), "秒": 1.0, "結果": spec["status"],
                "負荷前": 1.0, "負荷後": 1.0, "電力の行": None}

    return run


def _run_outputs(tmp_path, monkeypatch, plan, inputs, record_name="rec.json", clock=None):
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "in"
    src.mkdir(exist_ok=True)
    for name in inputs:
        (src / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_run_cli", _fake_cli(plan))
    record = tmp_path / record_name
    code = pc.main(["outputs", "--base", str(base), "--impl", str(impl),
                    "--inputs-dir", str(src), "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=clock or FakeClock())
    return code, json.loads(record.read_text(encoding="utf-8"))


# --- C1: 比較は材料が揃ったときだけ ------------------------------------------

def test_材料が揃わない組は比較不能で一致欄は未判定(tmp_path, monkeypatch, quiet_machine):
    plan = {
        ("base-repo", "both-bad.md"): {"status": "未完（exit 1）"},
        ("impl-repo", "both-bad.md"): {"status": "未完（時間切れ）"},
        ("base-repo", "one-bad.md"): {"status": "完了"},
        ("impl-repo", "one-bad.md"): {"status": "未完（exit 1）"},
        ("base-repo", "missing.md"): {"status": "完了", "no_output": True},
        ("impl-repo", "missing.md"): {"status": "完了"},
        ("base-repo", "same.md"): {"status": "完了"},
        ("impl-repo", "same.md"): {"status": "完了"},
        ("base-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "A"}},
        ("impl-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "B"}},
    }
    code, rec = _run_outputs(tmp_path, monkeypatch, plan,
                             ["both-bad.md", "one-bad.md", "missing.md", "same.md", "diff.md"])
    rows = {r["input"]: r for r in rec["rows"]}
    for name in ("both-bad.md", "one-bad.md", "missing.md"):
        assert rows[name]["判定"] == "比較不能"
        assert rows[name]["manifest一致"] is None
        assert rows[name]["ファイル一致"] is None
    assert rows["same.md"]["判定"] == "一致"
    assert rows["diff.md"]["判定"] == "差あり"
    assert code == 2  # 比較不能を含む


# --- C2: 混在・空入力の終了コード --------------------------------------------

def test_比較不能は差ありより優先して終了2(tmp_path, monkeypatch, quiet_machine):
    plan = {
        ("base-repo", "same.md"): {"status": "完了"},
        ("impl-repo", "same.md"): {"status": "完了"},
        ("base-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "A"}},
        ("impl-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "B"}},
        ("base-repo", "bad.md"): {"status": "未完（exit 1）"},
        ("impl-repo", "bad.md"): {"status": "完了"},
    }
    code, rec = _run_outputs(tmp_path, monkeypatch, plan, ["same.md", "diff.md", "bad.md"])
    assert code == 2  # 一つの成功（一致）で全体を合格にしない


def test_差ありのみは終了1で全件一致は終了0(tmp_path, monkeypatch, quiet_machine):
    plan = {
        ("base-repo", "same.md"): {"status": "完了"},
        ("impl-repo", "same.md"): {"status": "完了"},
        ("base-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "A"}},
        ("impl-repo", "diff.md"): {"status": "完了", "files": {"a.txt": "B"}},
    }
    code, _ = _run_outputs(tmp_path, monkeypatch, plan, ["same.md", "diff.md"])
    assert code == 1
    plan2 = {k: {"status": "完了"} for k in plan}
    code2, _ = _run_outputs(tmp_path, monkeypatch, plan2, ["same.md", "diff.md"],
                            record_name="rec2.json")
    assert code2 == 0


def test_空の入力集合は比較不能で終了2(tmp_path, monkeypatch, quiet_machine):
    code, rec = _run_outputs(tmp_path, monkeypatch, {}, [])
    assert code == 2
    assert rec["rows"] == []
    assert "比較不能" in rec["全体"]


# --- C3: 保存先は親の作業場所を基準に確定する --------------------------------

def test_相対の保存先は親の場所で確定し子のcwdに揺れない(tmp_path, monkeypatch, quiet_machine):
    parent_cwd = tmp_path / "parent"
    parent_cwd.mkdir()
    monkeypatch.chdir(parent_cwd)
    seen_works = []
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    orig = _fake_cli(plan)

    def spy(repo, input_path, work_dir, budget, deadline):
        seen_works.append(Path(work_dir))
        return orig(repo, input_path, work_dir, budget, deadline)

    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "in"
    src.mkdir()
    (src / "a.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_run_cli", spy)
    record = tmp_path / "rec.json"
    code = pc.main(["outputs", "--base", str(base), "--impl", str(impl),
                    "--inputs-dir", str(src), "--work-root", "wr",
                    "--record", str(record)], clock=FakeClock())
    assert code == 0
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert rec["rows"][0]["判定"] == "一致"  # 子へ渡した場所と親が読む場所が同じ
    for w in seen_works:
        assert w.is_absolute()
        assert (parent_cwd / "wr") in w.parents  # 親の作業場所が基準


def test_保存先の既存原本は不変(tmp_path, monkeypatch, quiet_machine):
    keep = tmp_path / "wr" / "大事な原本.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("原本", encoding="utf-8")
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, _ = _run_outputs(tmp_path, monkeypatch, plan, ["a.md"])
    assert code == 0
    assert keep.read_text(encoding="utf-8") == "原本"


# --- C4: 同じ保存先で二度実行しても旧結果を拾わず消さない --------------------

def test_再実行は領域を分け旧結果を拾わない(tmp_path, monkeypatch, quiet_machine):
    plan_same = {("base-repo", "a.md"): {"status": "完了"},
                 ("impl-repo", "a.md"): {"status": "完了"}}
    code1, _ = _run_outputs(tmp_path, monkeypatch, plan_same, ["a.md"])
    assert code1 == 0
    areas_after_first = set((tmp_path / "wr").iterdir())
    # 二度目は中身の違う出力。一度目の結果を拾えば「一致」になってしまう
    plan_diff = {("base-repo", "a.md"): {"status": "完了", "files": {"a.txt": "A"}},
                 ("impl-repo", "a.md"): {"status": "完了", "files": {"a.txt": "B"}}}
    code2, rec2 = _run_outputs(tmp_path, monkeypatch, plan_diff, ["a.md"],
                               record_name="rec2.json")
    assert code2 == 1
    assert rec2["rows"][0]["判定"] == "差あり"
    # 旧領域は上書きも削除もされていない
    assert areas_after_first <= set((tmp_path / "wr").iterdir())
    assert len(list((tmp_path / "wr").iterdir())) == 2


# --- C5: 途中で全体予算を使い切る --------------------------------------------

def test_期限後は新規起動せず打切りと未実施を残す(tmp_path, monkeypatch, quiet_machine):
    clock = FakeClock()
    calls = []
    # 一回ごとに 400 秒使う作り物: 2 回目で 800 秒 > 600 秒
    plan = {("base-repo", "a.md"): {"status": "完了", "advance": 400},
            ("impl-repo", "a.md"): {"status": "完了", "advance": 400},
            ("base-repo", "b.md"): {"status": "完了", "advance": 400},
            ("impl-repo", "b.md"): {"status": "完了", "advance": 400}}
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "in"
    src.mkdir()
    for name in ("a.md", "b.md"):
        (src / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_run_cli", _fake_cli(plan, calls))
    record = tmp_path / "rec.json"
    code = pc.main(["outputs", "--base", str(base), "--impl", str(impl),
                    "--inputs-dir", str(src), "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=clock)
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert code == 2
    rows = {r["input"]: r for r in rec["rows"]}
    # a.md は両側走った後に期限超過 → 出力取得が打切られ比較不能
    assert rows["a.md"]["判定"] == "比較不能"
    # b.md は期限後なので両側とも起動していない
    assert rows["b.md"]["base結果"].startswith("未実施")
    assert rows["b.md"]["impl結果"].startswith("未実施")
    assert rec["未実施"] >= 1
    assert "打切り" in rec["全体"]
    # 残り予算が呼び出しへ伝播している（減っていく）
    remains = [r for (_k, r, _b) in calls]
    assert remains == sorted(remains, reverse=True)


def test_最後の入力の出力取得中に切れても全体は打切り(tmp_path, monkeypatch, quiet_machine):
    # 未実施が 0 件でも、行の側に全体打切りが残れば「全体」欄は完了にしない（検収の指摘）
    clock = FakeClock()
    plan = {("base-repo", "a.md"): {"status": "完了", "advance": 300},
            ("impl-repo", "a.md"): {"status": "完了", "advance": 350}}
    code, rec = _run_outputs(tmp_path, monkeypatch, plan, ["a.md"], clock=clock)
    assert code == 2
    assert rec["rows"][0]["判定"] == "比較不能"
    assert rec["未実施"] == 0
    assert "打切り" in rec["全体"]


def test_timingも期限後の試行は未実施で比率を出さない(tmp_path, monkeypatch, quiet_machine):
    clock = FakeClock()
    plan = {("base-repo", "a.md"): {"status": "完了", "advance": 400},
            ("impl-repo", "a.md"): {"status": "完了", "advance": 400}}
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_run_cli", _fake_cli(plan))
    record = tmp_path / "rec.json"
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--runs", "2", "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=clock)
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert code == 2
    assert rec["未実施"] >= 1
    assert "impl/base" not in rec  # 成功した一部で全体を代表しない
    assert "打切り" in rec["全体"]


# --- C6: 各回の上限より全体の残りが短ければ残りが優先 ------------------------

def test_子の時間上限は個別予算と全体の残りの小さい方(monkeypatch, tmp_path):
    clock = FakeClock()
    deadline = pc.Deadline(clock=clock)
    clock.advance(550)  # 残り 50 秒 < 個別 120 秒
    seen = {}

    def fake_subprocess_run(argv, **kw):
        seen["timeout"] = kw.get("timeout")
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))

    monkeypatch.setattr(pc, "_cpu_load", lambda d: 1.0)
    monkeypatch.setattr(pc.subprocess, "run", fake_subprocess_run)
    rec = pc._run_cli(tmp_path, tmp_path / "x.md", tmp_path / "w", 120, deadline)
    assert seen["timeout"] == pytest.approx(50, abs=1)
    assert rec["結果"].startswith("予算切れ")
    # 全体期限はリセットされていない
    assert deadline.remaining() == pytest.approx(50, abs=1)


# --- C7: 入力する予算の検査 ---------------------------------------------------

@pytest.mark.parametrize("extra", [
    ["--runs", "0"], ["--runs", "5"], ["--runs", "-1"],
    ["--budget", "0"], ["--budget", "-5"], ["--budget", "nan"],
    ["--budget", "inf"], ["--budget", "121"],
])
def test_不正な予算は実行前に拒否(tmp_path, monkeypatch, extra):
    def boom(*a, **k):
        raise AssertionError("検査前に実行してはいけない")

    monkeypatch.setattr(pc, "_run_cli", boom)
    monkeypatch.setattr(pc, "_machine_info", boom)
    monkeypatch.setattr(pc, "_cpu_load", boom)
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    wr = tmp_path / "wr-refused"
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--work-root", str(wr)] + extra,
                   clock=FakeClock())
    assert code == 2
    assert not wr.exists()  # 拒否なら実行領域も作らない


@pytest.mark.parametrize("argv_build", [
    lambda b, i, s: ["timing", "--base", b, "--impl", i],  # --input 不足
    lambda b, i, s: ["outputs", "--base", b, "--impl", i],  # --inputs-dir 不足
    lambda b, i, s: ["timing", "--base", b + "-無い", "--impl", i, "--input", s],
    lambda b, i, s: ["timing", "--base", b, "--impl", i, "--input", s + "-無い"],
])
def test_不足や実在しない指定は実行前に拒否(tmp_path, monkeypatch, argv_build):
    def boom(*a, **k):
        raise AssertionError("検査前に実行してはいけない")

    monkeypatch.setattr(pc, "_run_cli", boom)
    monkeypatch.setattr(pc, "_machine_info", boom)
    monkeypatch.setattr(pc, "_cpu_load", boom)
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    code = pc.main(argv_build(str(base), str(impl), str(src)), clock=FakeClock())
    assert code == 2


def test_整数でないrunsはargparseが拒否する(tmp_path):
    base = str(tmp_path)
    with pytest.raises(SystemExit) as e:
        pc.main(["timing", "--base", base, "--impl", base,
                 "--input", base, "--runs", "1.5"], clock=FakeClock())
    assert e.value.code == 2


def test_既にある記録先には上書きしない(tmp_path, monkeypatch, quiet_machine):
    def boom(*a, **k):
        raise AssertionError("拒否なら実行しない")

    monkeypatch.setattr(pc, "_run_cli", boom)
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    record = tmp_path / "rec.json"
    record.write_text("旧記録", encoding="utf-8")
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--record", str(record)], clock=FakeClock())
    assert code == 2
    assert record.read_text(encoding="utf-8") == "旧記録"


# --- C8: timing の一部未完は全体を代表しない ----------------------------------

def test_timingの一部未完は比率を出さず終了2(tmp_path, monkeypatch, quiet_machine):
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "未完（時間切れ）"}}
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_run_cli", _fake_cli(plan))
    record = tmp_path / "rec.json"
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--runs", "1", "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=FakeClock())
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert code == 2
    assert "impl/base" not in rec
    assert "base_中央値" not in rec


# --- C9: 実 CLI で別フォルダのリポジトリ間の outputs --------------------------

def test_実CLIのoutputsを別フォルダのリポジトリ間で比較(tmp_path, monkeypatch):
    base_repo = tmp_path / "base-repo"
    base_repo.mkdir()
    shutil.copytree(ROOT / "unfold", base_repo / "unfold")
    src = tmp_path / "in"
    src.mkdir()
    (src / "小さな見本.md").write_text("# 見本\n\n本文の一行。\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # 相対 work-root が親の場所で確定することも併せて見る
    record = tmp_path / "rec.json"
    code = pc.main(["outputs", "--base", str(base_repo), "--impl", str(ROOT),
                    "--inputs-dir", str(src), "--work-root", "wr",
                    "--record", str(record)], clock=time.monotonic)
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert code == 0, rec
    assert rec["rows"][0]["判定"] == "一致"
    assert rec["rows"][0]["manifest一致"] is True
