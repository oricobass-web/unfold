"""比較道具（tools/power_compare.py）の試験。

設計図 版1 の C1〜C9 に、版2 第2・3節の C13〜C15・C17〜C19 を重ねる。
CLI・時計・負荷・給電・撤収結果は作り物に置き換え、長い待機を持ち込まない（C9 だけ実 CLI）。
実際の権限は変更しない（撤収の失敗は模擬結果を渡したときの報告までを見る）。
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


# timing の必須条件が全部そろった機械情報（欠測なし）。
# C5・C8 など時計・未完の試験では、別の欠測で偶然通らないようにこれを使う
_FULL_MACHINE = {"os": "fake-os", "python": "fake-py", "cpu": "fake-cpu",
                 "電源プラン": "fake-plan", "給電": "AC"}


def _quiet(monkeypatch, cpu=None):
    monkeypatch.setattr(pc, "_machine_info", lambda deadline: (dict(_FULL_MACHINE), []))
    monkeypatch.setattr(pc, "_cpu_load", cpu or (lambda deadline: (1.0, None)))


@pytest.fixture
def quiet_machine(monkeypatch):
    """条件取得を即答の作り物にする（本物は powershell を呼んで遅い）。"""
    _quiet(monkeypatch)


def _load_seq(fail_at=None, diag=("helper_exit", "負荷取得の補助が終了値 1 で失敗"), values=None):
    """呼ばれた順に数えて、fail_at 回目だけ欠測を返す負荷取得の作り物。"""
    state = {"n": 0}

    def load(deadline):
        state["n"] += 1
        if fail_at is not None and state["n"] == fail_at:
            return None, diag
        if values:
            return values[(state["n"] - 1) % len(values)], None
        return 1.0, None

    load.state = state
    return load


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
    """_launch_cli の作り物。plan[(repo名, 入力名)] = spec か spec の列（試行順に消費）。

    spec: status / files / manifest / advance（時計を進める）/ no_output /
          secs（経過秒）/ kill（強制終了）/ code・説明（理由コード）/ power_line。
    status が「完了」の側だけ出力を作る。calls に (key, 残り秒, 予算) を記録。
    """

    def run(repo, input_path, work_dir, budget, deadline):
        key = (Path(repo).name, Path(input_path).name)
        spec = plan[key]
        if isinstance(spec, list):
            spec = spec.pop(0)
        if calls is not None:
            calls.append((key, round(deadline.remaining(), 1), budget))
        if spec.get("advance"):
            deadline.clock.advance(spec["advance"])
        status = spec["status"]
        if status == "完了" and not spec.get("no_output"):
            _write_side(work_dir, manifest=spec.get("manifest", "# 見本\n001 文書"),
                        files=spec.get("files"))
        if status == "完了":
            code, desc = None, None
        elif spec.get("code"):
            code, desc = spec["code"], spec.get("説明", "作り物の失敗")
        elif "時間切れ" in status:
            code, desc = "reader_timeout", "CLI の報告による読み係の時間切れ（既定枠）"
        elif status.startswith("予算切れ"):
            code, desc = "run_deadline", "個別期限で強制終了"
        else:
            code, desc = "cli_exit", "CLI が非ゼロ終了（内部原因は不明）"
        return {"repo": str(repo), "秒": spec.get("secs", 1.0), "結果": status,
                "理由コード": code, "説明": desc,
                "電力の行": spec.get("power_line"), "強制終了": bool(spec.get("kill"))}

    return run


def _run_outputs(tmp_path, monkeypatch, plan, inputs, record_name="rec.json", clock=None):
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "in"
    src.mkdir(exist_ok=True)
    for name in inputs:
        (src / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_launch_cli", _fake_cli(plan))
    record = tmp_path / record_name
    code = pc.main(["outputs", "--base", str(base), "--impl", str(impl),
                    "--inputs-dir", str(src), "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=clock or FakeClock())
    return code, json.loads(record.read_text(encoding="utf-8"))


def _run_timing(tmp_path, monkeypatch, plan, runs=2, record_name="rec.json", clock=None,
                calls=None, record_arg=True):
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    if not src.exists():
        src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_launch_cli", _fake_cli(plan, calls))
    argv = ["timing", "--base", str(base), "--impl", str(impl), "--input", str(src),
            "--runs", str(runs), "--work-root", str(tmp_path / "wr")]
    record = tmp_path / record_name
    if record_arg:
        argv += ["--record", str(record)]
    code = pc.main(argv, clock=clock or FakeClock())
    rec = json.loads(record.read_text(encoding="utf-8")) if record.exists() else None
    return code, rec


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
    assert rec["失敗"][0]["理由コード"] == "input_refused"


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
    monkeypatch.setattr(pc, "_launch_cli", spy)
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
    monkeypatch.setattr(pc, "_launch_cli", _fake_cli(plan, calls))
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
    plan = {("base-repo", "a.md"): [{"status": "完了", "advance": 400}] * 2,
            ("impl-repo", "a.md"): [{"status": "完了", "advance": 400}] * 2}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=2, clock=clock)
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

    monkeypatch.setattr(pc.subprocess, "run", fake_subprocess_run)
    rec = pc._launch_cli(tmp_path, tmp_path / "x.md", tmp_path / "w", 120, deadline)
    assert seen["timeout"] == pytest.approx(50, abs=1)
    assert rec["結果"].startswith("予算切れ")
    assert rec["理由コード"] == "total_deadline"  # 全体の残りが先に尽きる側
    assert rec["強制終了"] is True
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

    monkeypatch.setattr(pc, "_launch_cli", boom)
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

    monkeypatch.setattr(pc, "_launch_cli", boom)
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

    monkeypatch.setattr(pc, "_launch_cli", boom)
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
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1)
    assert code == 2
    assert "impl/base" not in rec
    assert "base_中央値" not in rec
    # 読み係自身の既定枠による未完は、外側の打切りと分けて記録する
    assert rec["失敗"][0]["理由コード"] == "reader_timeout"


# --- C13: 測定条件を一つずつ欠かす --------------------------------------------

@pytest.mark.parametrize("item, code_name", [
    ("電源プラン", "helper_exit"),
    ("給電", "helper_value"),
])
def test_機械条件の欠測はtimingを全試行未実施で止める(tmp_path, monkeypatch, item, code_name):
    def boom(*a, **k):
        raise AssertionError("条件欠測が分かったら読み係を起動しない")

    monkeypatch.setattr(pc, "_machine_info",
                        lambda d: (dict(_FULL_MACHINE, **{item: "不明"}),
                                   [(item, code_name, "作り物の欠測")]))
    monkeypatch.setattr(pc, "_cpu_load", lambda d: (1.0, None))
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    monkeypatch.setattr(pc, "_launch_cli", boom)
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    record = tmp_path / "rec.json"
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--runs", "2", "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=FakeClock())
    rec = json.loads(record.read_text(encoding="utf-8"))
    assert code == 2
    assert rec["計画回数"] == 4 and rec["実施回数"] == 0 and rec["未実施"] == 4
    assert "impl/base" not in rec
    f = rec["失敗"][0]
    assert f["項目"] == item and f["理由コード"] == code_name


def test_前負荷の欠測は起動せず未実施(tmp_path, monkeypatch):
    _quiet(monkeypatch, cpu=_load_seq(fail_at=1))
    calls = []
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=2, calls=calls)
    assert code == 2
    assert calls == []  # 前負荷の欠測が分かった回は起動しない
    assert rec["計画回数"] == 4 and rec["実施回数"] == 0 and rec["未実施"] == 4
    assert rec["runs"][0]["結果"] == "未実施（前負荷の欠測）"
    assert all(r["結果"].startswith("未実施") for r in rec["runs"])
    assert "impl/base" not in rec


def test_後負荷の欠測は実施済みで以降を未実施に(tmp_path, monkeypatch):
    # runs=2 → 4 試行。負荷取得は各試行の前後で呼ばれるので、4 回目 = 2 試行目の後負荷
    _quiet(monkeypatch, cpu=_load_seq(fail_at=4))
    plan = {("base-repo", "a.md"): [{"status": "完了"}] * 2,
            ("impl-repo", "a.md"): [{"status": "完了"}] * 2}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=2)
    assert code == 2
    assert rec["計画回数"] == 4 and rec["実施回数"] == 2 and rec["未実施"] == 2
    assert rec["runs"][1]["結果"] == "完了（後負荷は欠測）"
    assert rec["runs"][2]["結果"].startswith("未実施")
    assert "impl/base" not in rec


@pytest.mark.parametrize("text, expected", [
    ("nan", "helper_value"), ("inf", "helper_value"), ("150", "helper_value"),
    ("-1", "helper_value"), ("abc", "helper_value"), ("", "helper_empty"),
])
def test_負荷の値不正や空は欠測(monkeypatch, text, expected):
    if text == "":
        monkeypatch.setattr(pc, "_helper_text",
                            lambda argv, d, what: (None, ("helper_empty", f"{what}の出力が空")))
    else:
        monkeypatch.setattr(pc, "_helper_text", lambda argv, d, what: (text, None))
    value, d = pc._cpu_load(pc.Deadline(clock=FakeClock()))
    assert value is None
    assert d[0] == expected


def test_負荷の0と100は有効(monkeypatch):
    for text, want in (("0", 0.0), ("100", 100.0)):
        monkeypatch.setattr(pc, "_helper_text", lambda argv, d, what, t=text: (t, None))
        value, d = pc._cpu_load(pc.Deadline(clock=FakeClock()))
        assert d is None and value == want


def test_給電は電池が無いだけでACと決めず矛盾は欠測(monkeypatch):
    # 電源線 Online ＋ 電池が放電中（1）→ 矛盾で欠測
    answers = iter([("Online", None), ("1", None)])
    monkeypatch.setattr(pc, "_helper_text", lambda argv, d, what: next(answers))
    supply, d = pc._power_supply(pc.Deadline(clock=FakeClock()))
    assert supply is None and d[0] == "helper_value"
    # 電源線 Online ＋ 電池なし（補助の値なし）→ AC と判定してよい（電源線が根拠）
    answers = iter([("Online", None), (None, ("helper_empty", "電池状態取得の補助の出力が空"))])
    monkeypatch.setattr(pc, "_helper_text", lambda argv, d, what: next(answers))
    supply, d = pc._power_supply(pc.Deadline(clock=FakeClock()))
    assert supply == "AC" and d is None
    # 電源線が不明 → 欠測（電池を見ずに決めない）
    answers = iter([("Unknown", None)])
    monkeypatch.setattr(pc, "_helper_text", lambda argv, d, what: next(answers))
    supply, d = pc._power_supply(pc.Deadline(clock=FakeClock()))
    assert supply is None and d[0] == "helper_value"


def test_outputsは参考条件の欠測で一致判定を変えない(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pc, "_machine_info",
        lambda d: ({"os": "fake", "電源プラン": "不明", "給電": "不明"},
                   [("電源プラン", "helper_exit", "電源プラン取得の補助が終了値 1 で失敗"),
                    ("給電", "helper_value", "給電状態を判定できない（電源線が不明）")]))
    plan = {("base-repo", "same.md"): {"status": "完了"},
            ("impl-repo", "same.md"): {"status": "完了"}}
    code, rec = _run_outputs(tmp_path, monkeypatch, plan, ["same.md"])
    assert code == 0
    assert rec["rows"][0]["判定"] == "一致"
    assert rec["失敗"] == []
    assert [w["理由コード"] for w in rec["警告"]] == ["helper_exit", "helper_value"]
    assert rec["全体"] == "完了"


# --- C14: 全条件ありの正常系と、最後の後負荷だけの欠測 ------------------------

def test_全条件ありなら終了0で比率は丸め前の中央値から(tmp_path, monkeypatch):
    _quiet(monkeypatch, cpu=_load_seq(values=[0.0, 100.0]))  # 0% と 100% は有効
    plan = {("base-repo", "a.md"): [{"status": "完了", "secs": 2.0}] * 2,
            ("impl-repo", "a.md"): [{"status": "完了", "secs": 1.0}] * 2}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=2)
    assert code == 0
    assert rec["impl/base"] == 0.5
    assert rec["base_中央値"] == 2.0 and rec["impl_中央値"] == 1.0
    assert rec["計画回数"] == 4 and rec["実施回数"] == 4 and rec["未実施"] == 0
    assert rec["全体"] == "完了"
    assert rec["失敗"] == []


def test_最後の後負荷だけ欠けても実施4で比率なし終了2(tmp_path, monkeypatch):
    _quiet(monkeypatch, cpu=_load_seq(fail_at=8))  # 4 試行目の後負荷だけ欠測
    plan = {("base-repo", "a.md"): [{"status": "完了", "secs": 2.0}] * 2,
            ("impl-repo", "a.md"): [{"status": "完了", "secs": 1.0}] * 2}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=2)
    assert code == 2
    assert rec["計画回数"] == 4 and rec["実施回数"] == 4 and rec["未実施"] == 0
    assert "impl/base" not in rec and "base_中央値" not in rec
    assert rec["runs"][3]["結果"] == "完了（後負荷は欠測）"


# --- C15: 最後の取得・読出しを終えた時点の全体期限 ----------------------------

@pytest.mark.parametrize("to", [1600.0, 1601.0])  # 開始 1000.0 ＋ 600 ちょうど / 601
def test_timingは最後の後負荷の後でも期限以上なら打切り(tmp_path, monkeypatch, to):
    clock = FakeClock()
    state = {"n": 0}

    def cpu(deadline):
        state["n"] += 1
        if state["n"] == 4:  # 最終試行（2 回目）の後負荷の「途中」で期限到達
            clock.now = to
        return 1.0, None

    monkeypatch.setattr(pc, "_machine_info", lambda d: (dict(_FULL_MACHINE), []))
    monkeypatch.setattr(pc, "_cpu_load", cpu)
    calls = []
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1, clock=clock, calls=calls)
    assert code == 2
    assert "impl/base" not in rec
    assert rec["停止理由"] == "total_deadline"
    assert "打切り" in rec["全体"]
    f = [x for x in rec["失敗"] if x["理由コード"] == "total_deadline"]
    assert f and f[0]["工程"] == "後負荷"
    # 期限後の測定・補助の起動なし
    assert state["n"] == 4
    assert len(calls) == 2


@pytest.mark.parametrize("to", [1600.0, 1601.0])
def test_outputsは最後の読出しの後でも期限以上なら比較不能(tmp_path, monkeypatch, quiet_machine, to):
    clock = FakeClock()
    orig = pc._collect_side
    state = {"n": 0}

    def collect(work, deadline):
        state["n"] += 1
        got = orig(work, deadline)
        if state["n"] == 2:  # 最後（対策側）の読出しの「途中」で期限到達
            clock.now = to
        return got

    monkeypatch.setattr(pc, "_collect_side", collect)
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_outputs(tmp_path, monkeypatch, plan, ["a.md"], clock=clock)
    assert code == 2
    row = rec["rows"][0]
    assert row["判定"] == "比較不能"
    assert row["manifest一致"] is None and row["ファイル一致"] is None
    assert "打切り" in rec["全体"]
    f = [x for x in rec["失敗"] if x["理由コード"] == "total_deadline"]
    assert f and f[0]["工程"] == "出力読出し"


@pytest.mark.parametrize("when", ["条件取得", "基点の読出し"])
def test_outputsは途中で期限が切れても理由と記録を残す(tmp_path, monkeypatch, capsys, when):
    # 最後の読出しより前で切れた場合も、黙って未実施にせず理由を一度だけ残す（版2 第3節）
    clock = FakeClock()

    def machine(deadline):
        if when == "条件取得":
            clock.advance(600)
        return dict(_FULL_MACHINE), []

    real_collect = pc._collect_side

    def collect(work, deadline):
        got = real_collect(work, deadline)
        if when == "基点の読出し":
            clock.advance(600)
        return got

    monkeypatch.setattr(pc, "_machine_info", machine)
    monkeypatch.setattr(pc, "_collect_side", collect)
    calls = []
    plan = {(r, n): {"status": "完了"} for r in ("base-repo", "impl-repo") for n in ("a.md", "b.md")}
    monkeypatch.setattr(pc, "_launch_cli", _fake_cli(plan, calls))
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "in"
    src.mkdir()
    for name in ("a.md", "b.md"):
        (src / name).write_text("x", encoding="utf-8")
    code = pc.main(["outputs", "--base", str(base), "--impl", str(impl),
                    "--inputs-dir", str(src), "--work-root", str(tmp_path / "wr")], clock=clock)
    assert code == 2
    assert len(calls) == (0 if when == "条件取得" else 1)  # 期限後の起動なし
    out = capsys.readouterr().out
    assert out.count("# 失敗:") == 1 and "total_deadline" in out
    saved = list((tmp_path / "wr").rglob("失敗の記録.json"))  # --record 未指定でも残る
    assert len(saved) == 1
    rec = json.loads(saved[0].read_text(encoding="utf-8"))
    assert [f["理由コード"] for f in rec["失敗"]] == ["total_deadline"]
    assert rec["失敗"][0]["回"] == 1
    assert rec["失敗"][0]["側"] == ("基点" if when == "条件取得" else "対策")
    assert [r["判定"] for r in rec["rows"]] == ["比較不能"] * 2


# --- C17: 理由コードが場所と次の確認に対応し、原因を区別する ------------------

@pytest.mark.parametrize("d", [
    ("helper_exit", "負荷取得の補助が終了値 1 で失敗"),
    ("helper_empty", "負荷取得の補助の出力が空"),
    ("helper_value", "負荷が 0〜100 の有限値でない（150.0）"),
])
def test_後負荷欠測の三原因を区別して場所と次を示す(tmp_path, monkeypatch, capsys, d):
    _quiet(monkeypatch, cpu=_load_seq(fail_at=4, diag=d))  # runs=1 の 2 試行目（対策）の後負荷
    plan = {("base-repo", "a.md"): {"status": "完了"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1)
    assert code == 2
    f = rec["失敗"][0]
    assert f["理由コード"] == d[0]
    assert f["回"] == 2 and f["側"] == "対策" and f["工程"] == "後負荷" and f["項目"] == "CPU"
    out = capsys.readouterr().out
    assert "# 失敗: timing、2回目、対策、後負荷、CPU" in out  # 端末と記録が対応
    assert d[0] in out
    assert "次の確認" in out


def test_CLI非ゼロ終了は終了値を添えて内部原因は不明(tmp_path, monkeypatch, capsys, quiet_machine):
    plan = {("base-repo", "a.md"): {"status": "未完（exit 7）", "code": "cli_exit",
                                    "説明": "CLI が終了値 7（内部原因は不明）"},
            ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1)
    assert code == 2
    f = rec["失敗"][0]
    assert f["理由コード"] == "cli_exit"
    assert "内部原因は不明" in f["説明"] and "7" in f["説明"]
    assert rec["runs"][1]["結果"].startswith("未実施（停止: cli_exit")
    out = capsys.readouterr().out
    assert "次の確認" in out and "cli_exit" in out


# --- C18: 一次失敗（期限）と二次失敗（撤収・記録）の記録 ----------------------

_KILL = {"status": "予算切れ（個別期限。50 秒で強制終了）", "kill": True,
         "code": "run_deadline", "説明": "個別期限（上限 50 秒）で強制終了", "secs": 50.0}


def test_個別期限と許可撤回失敗は順に残り自動保存される(tmp_path, monkeypatch, capsys):
    _quiet(monkeypatch)
    monkeypatch.setattr(pc, "_teardown_result",
                        lambda deadline: [("revoke_failed", "許可撤回に失敗（模擬）")])
    plan = {("base-repo", "a.md"): dict(_KILL), ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1, record_arg=False)
    assert code == 2
    assert rec is None  # --record は未指定
    exec_dirs = list((tmp_path / "wr").iterdir())
    assert len(exec_dirs) == 1
    saved = exec_dirs[0] / "失敗の記録.json"
    assert saved.exists()  # 読み係が書けない実行領域の階層へ新規保存
    auto = json.loads(saved.read_text(encoding="utf-8"))
    codes = [f["理由コード"] for f in auto["失敗"]]
    assert codes == ["run_deadline", "revoke_failed"]  # 最初の期限、次に撤収失敗の順
    assert auto["runs"][1]["結果"] == "未実施（停止: run_deadline）"
    out = capsys.readouterr().out
    assert "要確認（残留の疑い）" in out
    assert "再試行しない" in out  # 促すのは確認であって再試行ではない
    assert str(saved) in out  # 場所を親から知らせる


def test_強制終了だけでも停止未確認を残す(tmp_path, monkeypatch):
    _quiet(monkeypatch)  # 撤収の確認手段は未導入のまま（既定）
    plan = {("base-repo", "a.md"): dict(_KILL), ("impl-repo", "a.md"): {"status": "完了"}}
    code, rec = _run_timing(tmp_path, monkeypatch, plan, runs=1)
    assert code == 2
    codes = [f["理由コード"] for f in rec["失敗"]]
    assert codes == ["run_deadline", "stop_unconfirmed"]  # 確認できたとは言わない


def test_保存失敗は元の理由と記録失敗を端末に出して終了2(tmp_path, monkeypatch, capsys):
    _quiet(monkeypatch)
    monkeypatch.setattr(pc, "_teardown_result",
                        lambda deadline: [("revoke_failed", "許可撤回に失敗（模擬）")])
    blocker = tmp_path / "block"
    blocker.write_text("x", encoding="utf-8")  # 保存先の親がファイル → 新規保存できない
    record = blocker / "sub" / "rec.json"
    plan = {("base-repo", "a.md"): dict(_KILL), ("impl-repo", "a.md"): {"status": "完了"}}
    base, impl = _repo_dirs(tmp_path)
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(pc, "_launch_cli", _fake_cli(plan))
    code = pc.main(["timing", "--base", str(base), "--impl", str(impl),
                    "--input", str(src), "--runs", "1", "--work-root", str(tmp_path / "wr"),
                    "--record", str(record)], clock=FakeClock())
    assert code == 2
    assert not record.exists()
    out = capsys.readouterr().out
    assert "record_failed" in out
    assert "run_deadline" in out and "revoke_failed" in out  # 両方の理由と記録失敗
    assert "# 記録:" not in out  # 書けなかったものを保存済みと表示しない


# --- C19: 診断に子の生の出力・制御文字を転記しない ----------------------------

def test_子の出力の制御文字や偽の行は転記されず状態も変えない(tmp_path, monkeypatch):
    crafted = ("ふつうの行\n"
               "# 電力の絞り: 解除を設定した" + chr(1) + "C:/Users/dare/secret\n"
               "完了 すべて成功（偽の成功行）\n")

    def fake_run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout=crafted, stderr="")

    monkeypatch.setattr(pc.subprocess, "run", fake_run)
    deadline = pc.Deadline(clock=FakeClock())
    rec = pc._launch_cli(tmp_path, tmp_path / "x.md", tmp_path / "w", 120, deadline)
    assert rec["結果"] == "完了"  # 偽の成功行で判定は変わらない（終了値が根拠）
    assert rec["理由コード"] is None
    assert chr(1) not in rec["電力の行"]  # 制御文字を転記しない
    assert rec["電力の行"].startswith("# 電力の絞り:")


def test_差ありのみは子の文言に関わらず終了1で診断は定型のまま(tmp_path, monkeypatch,
                                                               quiet_machine, capsys):
    weird = "# 見本" + chr(7) + "\n001 文書"
    plan = {("base-repo", "diff.md"): {"status": "完了", "manifest": weird,
                                       "files": {"a.txt": "A"}},
            ("impl-repo", "diff.md"): {"status": "完了", "manifest": weird,
                                       "files": {"a.txt": "B"}}}
    code, rec = _run_outputs(tmp_path, monkeypatch, plan, ["diff.md"])
    assert code == 1  # 差ありだけなら終了 1 を維持
    assert rec["rows"][0]["判定"] == "差あり"
    assert rec["失敗"] == []
    dumped = json.dumps(rec["失敗"] + rec["警告"], ensure_ascii=False)
    assert chr(7) not in dumped  # 診断に生の文字列が混ざらない
    assert chr(7) not in capsys.readouterr().out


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
