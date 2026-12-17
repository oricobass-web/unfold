"""#63 の基点と変更後を比べる計測器（設計図 issue-63-comparison-tool 版 1）。

pytest の外で動く独立のスクリプト（conftest の電力設定を取り込まない）。
二つのリポジトリ（基点の worktree と変更後）の CLI を同じ入力で走らせて比べる。

- timing（P8）: 窓なしで交互に直列実行し、CLI 全体の秒数・完了/未完・CPU 負荷の
  前後を測る。生の記録（機械の情報を含む）は --record に JSON で残し、Git に入れない
- outputs（P4）: 両方の出力（manifest・text・HTML・写し）を突き合わせる。
  manifest は「写し先」と「電力の絞り」の行だけ除いて比べる（それ以外の差は隠さない）

設計図で決まっている判定:

- 比較は材料が揃ったときだけ。双方未完・片側未完・出力欠測・全体打切りは
  「比較不能」で、一致欄は未判定（None 同士を一致に繰り上げない）
- 終了コード: outputs は全件一致 0 / 比較不能あり 2 / 差ありのみ 1。空入力は 2。
  timing は計画した全試行が正常完了したときだけ 0、それ以外は 2
- 保存先は親（この道具）の作業場所を基準に入口で絶対パスへ確定し、実行ごとに
  新しい実行領域を切る（旧結果は上書き・削除せず、拾いもしない）
- 全体 600 秒を単調時計で管理し、CPU 負荷・機械条件・CLI 待機・出力取得の
  すべてに残り時間を渡す。期限後は新規起動せず、打切りと未実施分を記録する

使い方の例:
    python tools/power_compare.py timing --base 基点repo --impl 変更repo \
        --input 見本.md --runs 2 --record work/p63-timing.json
    python tools/power_compare.py outputs --base 基点repo --impl 変更repo \
        --inputs-dir p4フォルダ --record work/p63-outputs.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

_BUDGET_PER_RUN = 120  # 秒。設計図 P8 の一回の予算（--budget の上限でもある）
_TOTAL_BUDGET = 600  # 秒。比較器一回の実行の全体予算（設計図の「変えてはいけないこと 4」）
_HELPER_CAP = 20  # 秒。計測補助の子（powershell / powercfg）の個別上限


class Deadline:
    """全体予算の単調時計。比較器一回の実行で一度だけ作り、試行ごとに作り直さない。"""

    def __init__(self, total=_TOTAL_BUDGET, clock=time.monotonic):
        self.clock = clock
        self.total = total
        self._end = clock() + total

    def remaining(self):
        return self._end - self.clock()

    def expired(self):
        return self.remaining() <= 0

    def helper_timeout(self, cap=_HELPER_CAP):
        """計測補助の子に渡す秒数: 個別上限と全体の残りの小さい方。"""
        return max(0.0, min(cap, self.remaining()))


def _cpu_load(deadline):
    """CPU 負荷（%）。期限後は起動せず「打切り」、取れなければ None（条件未確認）。"""
    if deadline.expired():
        return "打切り"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"],
            capture_output=True, text=True, errors="replace",
            timeout=deadline.helper_timeout())
        return float(r.stdout.strip())
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None


def _machine_info(deadline):
    if deadline.expired():
        return {"状態": "打切り（全体予算。条件取得を起動していない）"}
    try:
        scheme = (subprocess.run(["powercfg", "/getactivescheme"], capture_output=True,
                                 text=True, errors="replace",
                                 timeout=deadline.helper_timeout()).stdout or "").strip() or "不明"
    except (OSError, subprocess.TimeoutExpired):
        scheme = "不明"
    if deadline.expired():
        return {"状態": "打切り（全体予算。途中まで）", "電源プラン": scheme}
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Battery).BatteryStatus"],
            capture_output=True, text=True, errors="replace",
            timeout=deadline.helper_timeout())
        battery = (r.stdout or "").strip() or "なし"
    except (OSError, subprocess.TimeoutExpired):
        battery = "不明"
    return {
        "os": platform.platform(),
        "python": sys.version,
        "cpu": os.environ.get("PROCESSOR_IDENTIFIER", "不明"),
        "電源プラン": scheme,
        "電池の状態(2=AC)": battery,
    }


def _run_cli(repo, input_path, work_dir, budget, deadline):
    """repo の CLI を窓なしの子として走らせ、記録を返す。期限後は起動しない。"""
    if deadline.expired():
        return {"repo": str(repo), "秒": None, "結果": "未実施（全体打切り）",
                "負荷前": None, "負荷後": None, "電力の行": None}
    argv = [sys.executable, "-B", "-X", "utf8", "-m", "unfold.cli",
            str(input_path), "--work", str(work_dir), "--color", "never"]
    before = _cpu_load(deadline)
    if deadline.expired():  # 負荷取得で残りを使い切ったら、ここでも起動しない
        return {"repo": str(repo), "秒": None, "結果": "未実施（全体打切り）",
                "負荷前": before, "負荷後": None, "電力の行": None}
    timeout = min(budget, deadline.remaining())  # 個別上限と全体の残りの小さい方
    t0 = time.perf_counter()
    try:
        r = subprocess.run(argv, cwd=str(repo), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        elapsed = time.perf_counter() - t0
        out = r.stdout
        status = "完了"
        if "時間切れ" in out:
            status = "未完（時間切れ）"
        elif "未完" in out or r.returncode != 0:
            status = f"未完（exit {r.returncode}）"
    except subprocess.TimeoutExpired:
        elapsed = time.perf_counter() - t0
        out = ""
        which = "全体" if timeout < budget else "一回"
        status = f"予算切れ（{which}の残り {timeout:.0f} 秒で強制終了）"
    after = _cpu_load(deadline)
    power_line = next((l for l in out.splitlines() if l.startswith("# 電力の絞り:")), None)
    return {"repo": str(repo), "秒": round(elapsed, 2), "結果": status,
            "負荷前": before, "負荷後": after, "電力の行": power_line}


def _timing(args, deadline, exec_root):
    machine = _machine_info(deadline)
    plan = []
    for i in range(args.runs):
        plan += ([("base", args.base), ("impl", args.impl)] if i % 2 == 0
                 else [("impl", args.impl), ("base", args.base)])
    records = []
    for n, (label, repo) in enumerate(plan):
        work = exec_root / f"{label}-{n}"
        rec = _run_cli(Path(repo), Path(args.input), work, args.budget, deadline)
        rec["label"] = label
        records.append(rec)
        print(f"{label}\t{rec['秒']} 秒\t{rec['結果']}\t負荷 {rec['負荷前']}→{rec['負荷後']}")
    done = [r for r in records if r["結果"] == "完了"]
    not_run = [r for r in records if r["結果"].startswith("未実施")]
    complete = len(done) == len(plan) and "状態" not in machine
    result = {"mode": "timing", "input": str(args.input), "machine": machine,
              "runs": records, "計画回数": len(plan), "実施回数": len(plan) - len(not_run),
              "未実施": len(not_run),
              "全体": "完了" if complete else "打切り・欠測あり"}
    # 改善比率は全計画の比較が揃った場合だけ出す（成功した一部で全体を代表しない）
    if complete:
        for label in ("base", "impl"):
            secs = [r["秒"] for r in records if r["label"] == label]
            result[f"{label}_中央値"] = round(statistics.median(secs), 2)
        ratio = result["impl_中央値"] / result["base_中央値"]
        result["impl/base"] = round(ratio, 3)
        print(f"中央値: base {result['base_中央値']} 秒 / impl {result['impl_中央値']} 秒"
              f"（impl/base = {result['impl/base']}）")
    else:
        print(f"計画 {len(plan)} 回のうち完了 {len(done)} 回。改善比率は出さない（全計画が揃っていない）")
    return result, (0 if complete else 2)


def _normalized_manifest(run_dir):
    text = (run_dir / "manifest.txt").read_text(encoding="utf-8")
    keep = [l for l in text.splitlines()
            if not l.startswith("# 写し先:") and not l.startswith("# 電力の絞り:")]
    return "\n".join(keep)


def _hash_outputs(run_dir):
    """manifest 以外の全ファイルを 相対名 → sha256 で返す。"""
    out = {}
    for p in sorted(run_dir.rglob("*")):
        if p.is_file() and p.name != "manifest.txt":
            out[p.relative_to(run_dir).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _collect_side(work, deadline):
    """完了した CLI の出力を取りに行く。取れなければ理由つきの欠測を返す。"""
    if deadline.expired():
        return None, "出力欠測（全体打切り。取得を始めていない）"
    try:
        dirs = [d for d in Path(work).iterdir() if d.is_dir()]
    except OSError as e:
        return None, f"出力欠測（保存先を読めない: {e}）"
    if len(dirs) != 1:
        return None, f"出力欠測（保存先の中の実行フォルダが {len(dirs)} 個）"
    try:
        return {"manifest": _normalized_manifest(dirs[0]),
                "files": _hash_outputs(dirs[0])}, None
    except OSError as e:
        return None, f"出力欠測（読み出しに失敗: {e}）"


def _outputs(args, deadline, exec_root):
    machine = _machine_info(deadline)
    inputs = sorted(Path(args.inputs_dir).glob("*.md"))
    rows = []
    if not inputs:
        print("入力が空: 比較不能（終了 2）")
        return ({"mode": "outputs", "machine": machine, "rows": rows,
                 "計画": 0, "実施": 0, "未実施": 0, "全体": "比較不能（入力が空）"}, 2)
    not_run = 0
    for src in inputs:
        pair = {}
        for label, repo in (("base", args.base), ("impl", args.impl)):
            work = exec_root / f"out-{label}-{src.stem}"
            rec = _run_cli(Path(repo), src, work, args.budget, deadline)
            side = {"結果": rec["結果"]}
            if rec["結果"] == "完了":
                got, miss = _collect_side(work, deadline)
                if got is None:
                    side["結果"] = miss
                else:
                    side.update(got)
            pair[label] = side
        comparable = all("manifest" in pair[s] and "files" in pair[s] for s in ("base", "impl"))
        if not comparable:
            verdict, same_manifest, same_files, diff = "比較不能", None, None, []
            if any(pair[s]["結果"].startswith("未実施") for s in ("base", "impl")):
                not_run += 1
        else:
            same_manifest = pair["base"]["manifest"] == pair["impl"]["manifest"]
            same_files = pair["base"]["files"] == pair["impl"]["files"]
            verdict = "一致" if (same_manifest and same_files) else "差あり"
            diff = []
            if not same_files:
                keys = set(pair["base"]["files"]) | set(pair["impl"]["files"])
                diff = sorted(k for k in keys
                              if pair["base"]["files"].get(k) != pair["impl"]["files"].get(k))
        rows.append({"input": src.name, "判定": verdict,
                     "manifest一致": same_manifest, "ファイル一致": same_files,
                     "差のファイル": diff,
                     "base結果": pair["base"]["結果"], "impl結果": pair["impl"]["結果"]})
        print(f"{src.name}\t{verdict}" + (f"\t差: {', '.join(diff)}" if diff else ""))
    if any(r["判定"] == "比較不能" for r in rows):
        code = 2  # 比較不能は差ありより優先する
    elif any(r["判定"] == "差あり" for r in rows):
        code = 1
    else:
        code = 0
    # 行の側に残った打切り（最後の入力の出力取得中に切れた場合など）も「全体」に映す
    cut = (not_run > 0 or "状態" in machine
           or any("全体打切り" in (r["base結果"] + r["impl結果"]) for r in rows))
    result = {"mode": "outputs", "machine": machine, "rows": rows,
              "計画": len(inputs), "実施": len(inputs) - not_run, "未実施": not_run,
              "全体": "完了" if not cut else "打切り・欠測あり"}
    return result, code


def _exec_area(work_root):
    """実行ごとに新しい領域を切る（旧結果を拾わず、上書きも削除もしないため）。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i in range(1000):
        cand = Path(work_root) / (stamp if i == 0 else f"{stamp}-{i}")
        try:
            cand.mkdir(parents=True, exist_ok=False)
            return cand
        except FileExistsError:
            continue
    raise OSError(f"実行領域を {work_root} の下に作れない")


def main(argv=None, clock=time.monotonic):
    parser = argparse.ArgumentParser(description="#63 の基点と変更後の比較")
    parser.add_argument("mode", choices=("timing", "outputs"))
    parser.add_argument("--base", required=True, help="基点リポジトリ（worktree 可）")
    parser.add_argument("--impl", required=True, help="変更後リポジトリ")
    parser.add_argument("--input", help="timing: 入力ファイル")
    parser.add_argument("--inputs-dir", help="outputs: 入力フォルダ（*.md 全部）")
    parser.add_argument("--runs", type=int, default=2, help="timing: 交互の往復数（1〜4、既定 2）")
    parser.add_argument("--budget", type=float, default=_BUDGET_PER_RUN,
                        help=f"一回の実行の予算秒（0 より大きく {_BUDGET_PER_RUN} 以下、既定 {_BUDGET_PER_RUN}）")
    parser.add_argument("--work-root", default="work/p63-compare", help="保存先の根")
    parser.add_argument("--record", help="生の記録を書く JSON（work/ の下に。Git に入れない）")
    args = parser.parse_args(argv)

    # --- 入口の検査。通らなければ CLI も条件取得も始めない（終了 2） -----------
    def refuse(msg):
        print(f"power_compare: {msg}", file=sys.stderr)
        return 2

    if not (1 <= args.runs <= 4):
        return refuse(f"--runs は 1〜4 の整数（指定: {args.runs}）")
    if not math.isfinite(args.budget) or args.budget <= 0 or args.budget > _BUDGET_PER_RUN:
        return refuse(f"--budget は 0 より大きく {_BUDGET_PER_RUN} 以下の有限な数（指定: {args.budget}）")
    if args.mode == "timing" and not args.input:
        return refuse("timing には --input が要る")
    if args.mode == "outputs" and not args.inputs_dir:
        return refuse("outputs には --inputs-dir が要る")

    # --- 保存先と入力を、呼び出し元の作業場所を基準に入口で確定する ------------
    args.base = Path(args.base).resolve()
    args.impl = Path(args.impl).resolve()
    for name in ("base", "impl"):
        if not getattr(args, name).is_dir():
            return refuse(f"--{name} がフォルダでない: {getattr(args, name)}")
    if args.input:
        args.input = Path(args.input).resolve()
        if not args.input.is_file():
            return refuse(f"--input が見つからない: {args.input}")
    if args.inputs_dir:
        args.inputs_dir = Path(args.inputs_dir).resolve()
        if not args.inputs_dir.is_dir():
            return refuse(f"--inputs-dir がフォルダでない: {args.inputs_dir}")
    record = Path(args.record).resolve() if args.record else None
    if record is not None and record.exists():
        return refuse(f"記録先が既にある（上書きしない）: {record}")
    exec_root = _exec_area(Path(args.work_root).resolve())
    print(f"# 実行領域: {exec_root}")

    # --- 全体予算の時計はここで一度だけ作る ------------------------------------
    deadline = Deadline(clock=clock)
    t0 = time.perf_counter()
    if args.mode == "timing":
        result, code = _timing(args, deadline, exec_root)
    else:
        result, code = _outputs(args, deadline, exec_root)
    measured = time.perf_counter() - t0

    # --- 片付けと最終記録の時間は別記する（600 秒以内だったとは偽らない） ------
    t1 = time.perf_counter()
    result["実行領域"] = str(exec_root)
    result["全体実測秒"] = round(measured, 2)
    result["全体予算秒"] = deadline.total
    if measured > deadline.total:
        result["予算超過"] = True
    result["終了コード"] = code
    if record is not None:
        record.parent.mkdir(parents=True, exist_ok=True)
        result["片付けと記録の秒"] = round(time.perf_counter() - t1, 2)
        record.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"# 記録: {record}")
    print(f"# 終了コード: {code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
