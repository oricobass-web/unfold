"""#63 の基点と変更後を比べる計測器（設計図 issue-63-worker-power 版 1 の P4・P8）。

pytest の外で動く独立のスクリプト（conftest の電力設定を取り込まない）。
二つのリポジトリ（基点の worktree と変更後）の CLI を同じ入力で走らせて比べる。

- timing（P8）: 窓なしで交互に直列実行し、CLI 全体の秒数・完了/未完・CPU 負荷の
  前後を測る。生の記録（機械の情報を含む）は --record に JSON で残し、Git に入れない
- outputs（P4）: 両方の出力（manifest・text・HTML・写し）を突き合わせる。
  manifest は「写し先」と「電力の絞り」の行だけ除いて比べる（それ以外の差は隠さない）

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
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

_BUDGET_PER_RUN = 120  # 秒。設計図 P8 の予算


def _cpu_load():
    """CPU 負荷（%）。取れなければ None（条件未確認として記録される）。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"],
            capture_output=True, text=True, errors="replace", timeout=20)
        return float(r.stdout.strip())
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None


def _machine_info():
    try:
        scheme = (subprocess.run(["powercfg", "/getactivescheme"], capture_output=True,
                                 text=True, errors="replace", timeout=20).stdout or "").strip() or "不明"
    except (OSError, subprocess.TimeoutExpired):
        scheme = "不明"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Battery).BatteryStatus"],
            capture_output=True, text=True, errors="replace", timeout=20)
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


def _run_cli(repo, input_path, work_dir, budget):
    """repo の CLI を窓なしの子として走らせ、記録を返す。"""
    argv = [sys.executable, "-B", "-X", "utf8", "-m", "unfold.cli",
            str(input_path), "--work", str(work_dir), "--color", "never"]
    before = _cpu_load()
    t0 = time.perf_counter()
    try:
        r = subprocess.run(argv, cwd=str(repo), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=budget)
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
        status = f"予算切れ（{budget} 秒）"
    after = _cpu_load()
    power_line = next((l for l in out.splitlines() if l.startswith("# 電力の絞り:")), None)
    return {"repo": str(repo), "秒": round(elapsed, 2), "結果": status,
            "負荷前": before, "負荷後": after, "電力の行": power_line}


def _timing(args):
    records = []
    order = []
    for i in range(args.runs):
        order += [("base", args.base), ("impl", args.impl)] if i % 2 == 0 else [("impl", args.impl), ("base", args.base)]
    for n, (label, repo) in enumerate(order):
        work = Path(args.work_root) / f"{label}-{n}"
        rec = _run_cli(Path(repo), Path(args.input).resolve(), work, args.budget)
        rec["label"] = label
        records.append(rec)
        print(f"{label}\t{rec['秒']} 秒\t{rec['結果']}\t負荷 {rec['負荷前']}→{rec['負荷後']}")
    result = {"mode": "timing", "input": str(args.input), "machine": _machine_info(),
              "runs": records}
    for label in ("base", "impl"):
        secs = [r["秒"] for r in records if r["label"] == label and r["結果"] == "完了"]
        if secs:
            result[f"{label}_中央値"] = round(statistics.median(secs), 2)
    if "base_中央値" in result and "impl_中央値" in result:
        ratio = result["impl_中央値"] / result["base_中央値"]
        result["impl/base"] = round(ratio, 3)
        print(f"中央値: base {result['base_中央値']} 秒 / impl {result['impl_中央値']} 秒"
              f"（impl/base = {result['impl/base']}）")
    return result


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


def _only_run_dir(work):
    dirs = [d for d in Path(work).iterdir() if d.is_dir()]
    assert len(dirs) == 1, f"保存先がひとつでない: {dirs}"
    return dirs[0]


def _outputs(args):
    inputs = sorted(Path(args.inputs_dir).glob("*.md"))
    assert inputs, "入力が無い"
    rows = []
    for src in inputs:
        pair = {}
        for label, repo in (("base", args.base), ("impl", args.impl)):
            work = Path(args.work_root) / f"out-{label}-{src.stem}"
            rec = _run_cli(Path(repo), src.resolve(), work, args.budget)
            if rec["結果"] != "完了":
                pair[label] = {"結果": rec["結果"]}
                continue
            run_dir = _only_run_dir(work)
            pair[label] = {"結果": "完了", "manifest": _normalized_manifest(run_dir),
                           "files": _hash_outputs(run_dir)}
        same_manifest = pair["base"].get("manifest") == pair["impl"].get("manifest")
        same_files = pair["base"].get("files") == pair["impl"].get("files")
        verdict = "一致" if (same_manifest and same_files) else "差あり"
        diff = []
        if not same_files and "files" in pair["base"] and "files" in pair["impl"]:
            keys = set(pair["base"]["files"]) | set(pair["impl"]["files"])
            diff = sorted(k for k in keys
                          if pair["base"]["files"].get(k) != pair["impl"]["files"].get(k))
        rows.append({"input": src.name, "判定": verdict,
                     "manifest一致": same_manifest, "差のファイル": diff,
                     "base結果": pair["base"].get("結果"), "impl結果": pair["impl"].get("結果")})
        print(f"{src.name}\t{verdict}" + (f"\t差: {', '.join(diff)}" if diff else ""))
    return {"mode": "outputs", "machine": _machine_info(), "rows": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description="#63 の基点と変更後の比較")
    parser.add_argument("mode", choices=("timing", "outputs"))
    parser.add_argument("--base", required=True, help="基点リポジトリ（worktree 可）")
    parser.add_argument("--impl", required=True, help="変更後リポジトリ")
    parser.add_argument("--input", help="timing: 入力ファイル")
    parser.add_argument("--inputs-dir", help="outputs: 入力フォルダ（*.md 全部）")
    parser.add_argument("--runs", type=int, default=2, help="timing: 交互の往復数（既定 2）")
    parser.add_argument("--budget", type=float, default=_BUDGET_PER_RUN,
                        help=f"一回の実行の予算秒（既定 {_BUDGET_PER_RUN}）")
    parser.add_argument("--work-root", default="work/p63-compare", help="保存先の根")
    parser.add_argument("--record", help="生の記録を書く JSON（work/ の下に。Git に入れない）")
    args = parser.parse_args(argv)

    result = _timing(args) if args.mode == "timing" else _outputs(args)
    if args.record:
        p = Path(args.record)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"# 記録: {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
