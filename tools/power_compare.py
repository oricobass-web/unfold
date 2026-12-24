"""#63 の基点と変更後を比べる計測器（設計図 版1 ＋ 版2 第2・3節）。

pytest の外で動く独立のスクリプト（conftest の電力設定を取り込まない）。
二つのリポジトリ（基点の worktree と変更後）の CLI を同じ入力で走らせて比べる。

- timing（P8）: 窓なしで交互に直列実行し、CLI 全体の秒数・完了/未完・CPU 負荷の
  前後を測る。生の記録（機械の情報を含む）は --record に JSON で残し、Git に入れない
- outputs（P4）: 両方の出力（manifest・text・HTML・写し）を突き合わせる。
  manifest は「写し先」と「電力の絞り」の行だけ除いて比べる（それ以外の差は隠さない）

設計図で決まっている判定（版1 に 版2 第2・3節を重ねる）:

- 比較は材料が揃ったときだけ。双方未完・片側未完・出力欠測・全体打切りは
  「比較不能」で、一致欄は未判定（None 同士を一致に繰り上げない）
- 終了コード: outputs は全件一致 0 / 比較不能あり 2 / 差ありのみ 1。空入力は 2。
  timing は計画した全試行が正常完了し、測定条件も全部揃ったときだけ 0
- timing の測定条件（電源プラン・給電・前後の CPU 負荷・正の有限な経過秒）の
  取得失敗は欠測。照会失敗・非ゼロ終了・空・不明・矛盾・範囲外も欠測（負荷の 0 は有効）。
  欠測が分かった時点で後続の試行は未実施にし、中央値も比率も出さない。
  outputs では機械条件は参考（警告に留め、一致判定を変えない）
- 全体 600 秒を単調時計で管理し、期限後は新規起動しない。最後の負荷取得・
  出力読出しを終えた時点でも期限以上なら打切り（版2 第1節）
- 失敗は安定した理由コードで、場所（回・側・工程・項目）と次に確かめる箇所を
  端末と記録の両方に残す。診断は定型文と検証済みの値だけから組み立て、
  子や補助の生の出力・例外全文・個人のパス・制御文字を転記しない（版2 第3節）
- 強制終了の後は停止・撤収の結果を二次失敗として順に残す。確認の機構は
  監督・撤収の工程（版2 第1節）で入るまで「未確認」とし、確認できたとは言わない
- 実行開始後に失敗したら、--record が無くても実行領域（読み係が書けない階層）へ
  新規保存する。保存は排他的な新規作成で、書けなければ元の理由と記録失敗を
  端末に出して終了 2（書けなかったものを保存済みと表示しない）

使い方の例:
    python tools/power_compare.py timing --base 基点repo --impl 変更repo \
        --input 見本.md --runs 2 --record work/p63-timing.json
    python tools/power_compare.py outputs --base 基点repo --impl 変更repo \
        --inputs-dir p4フォルダ --record work/p63-outputs.json

理由コード（版2 第3節。観測できた範囲で区別する）:
    input_refused 入力拒否 / helper_launch 補助の起動失敗 / helper_exit 補助の非ゼロ終了 /
    helper_empty 補助の値なし / helper_value 補助の値不正（不明・矛盾・範囲外を含む） /
    helper_timeout 補助の時間切れ / reader_timeout 読み係の時間切れ（CLI の報告による） /
    cli_launch CLI の起動失敗 / cli_exit CLI の異常終了（内部原因は不明） /
    run_deadline 個別期限 / total_deadline 全体期限 / output_missing 出力欠測 /
    stop_unconfirmed 停止未確認 / revoke_failed 許可撤回失敗 /
    profile_delete_failed プロファイル削除失敗 / record_failed 記録失敗 / unknown 原因不明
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
_TOTAL_BUDGET = 600  # 秒。比較器一回の実行の全体予算
_HELPER_CAP = 20  # 秒。計測補助の子（powershell / powercfg）の個別上限

# 残留の疑いがある理由コード。端末で目立たせ、人手の確認前の再試行を止める
_RESIDUE_CODES = ("stop_unconfirmed", "revoke_failed", "profile_delete_failed")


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


def _clean(text, limit=200):
    """記録に載せる外来の一行から制御文字を除き、長さを限る（版2 第3節）。"""
    if text is None:
        return None
    cleaned = "".join(ch for ch in str(text) if ch.isprintable())
    return cleaned[:limit]


class Diag:
    """失敗・警告の診断。定型文と検証済みの値だけで組み立てる（版2 第3節）。

    子や補助の生の出力・例外全文・個人のパス・制御文字を載せない。
    最初の失敗と、その後の停止・撤収・記録の失敗を起きた順に残す。
    """

    def __init__(self, mode):
        self.mode = mode
        self.failures = []
        self.warnings = []

    def _entry(self, code, 説明, 影響, 次, 回, 側, 工程, 項目):
        entry = {"モード": self.mode}
        for key, value in (("回", 回), ("側", 側), ("工程", 工程), ("項目", 項目)):
            if value is not None:
                entry[key] = value
        entry["理由コード"] = code
        entry["説明"] = 説明
        entry["影響"] = 影響
        entry["次の確認"] = 次
        return entry

    def _line(self, entry):
        place = [entry["モード"]]
        if "回" in entry:
            place.append(f"{entry['回']}回目")
        for key in ("側", "工程", "項目"):
            if key in entry:
                place.append(str(entry[key]))
        return (f"{'、'.join(place)} — {entry['理由コード']}（{entry['説明']}）"
                f"→ {entry['影響']}。次の確認: {entry['次の確認']}")

    def fail(self, code, 説明, 影響, 次, 回=None, 側=None, 工程=None, 項目=None):
        entry = self._entry(code, 説明, 影響, 次, 回, 側, 工程, 項目)
        self.failures.append(entry)
        head = "# 要確認（残留の疑い）" if code in _RESIDUE_CODES else "# 失敗"
        print(f"{head}: {self._line(entry)}")

    def warn(self, code, 説明, 影響, 次, 回=None, 側=None, 工程=None, 項目=None):
        entry = self._entry(code, 説明, 影響, 次, 回, 側, 工程, 項目)
        self.warnings.append(entry)
        print(f"# 警告: {self._line(entry)}")


def _helper_text(argv, deadline, what):
    """計測補助の子を一つ走らせる。(出力の文字列, None) か (None, (理由コード, 説明))。"""
    if deadline.expired():
        return None, ("total_deadline", f"全体期限後は{what}を起動しない")
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                           timeout=deadline.helper_timeout())
    except OSError:
        return None, ("helper_launch", f"{what}を起動できない")
    except subprocess.TimeoutExpired:
        return None, ("helper_timeout", f"{what}が制限秒内に返らない")
    if r.returncode != 0:
        return None, ("helper_exit", f"{what}が終了値 {r.returncode} で失敗")
    text = (r.stdout or "").strip()
    if not text:
        return None, ("helper_empty", f"{what}の出力が空")
    return text, None


def _cpu_load(deadline):
    """CPU 負荷。(0〜100 の有限値, None) か (None, (理由コード, 説明))。0 は有効。"""
    text, d = _helper_text(
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"],
        deadline, "負荷取得の補助")
    if d:
        return None, d
    try:
        value = float(text)
    except ValueError:
        return None, ("helper_value", "負荷取得の補助の出力を数値として読めない")
    if not math.isfinite(value) or not (0.0 <= value <= 100.0):
        return None, ("helper_value", f"負荷が 0〜100 の有限値でない（{value}）")
    return value, None


def _power_supply(deadline):
    """給電状態。("AC" か "電池", None) か (None, (理由コード, 説明))。

    電源線の観測（GetSystemPowerStatus）を根拠にし、電池が見つからないだけで
    AC と決めない。電池の状態と矛盾したら欠測にする（版2 第2節）。
    """
    text, d = _helper_text(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Windows.Forms; "
         "[System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus"],
        deadline, "給電取得の補助")
    if d:
        return None, d
    if text == "Online":
        supply = "AC"
    elif text == "Offline":
        supply = "電池"
    else:
        return None, ("helper_value", "給電状態を判定できない（電源線が不明）")
    btext, bd = _helper_text(
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_Battery).BatteryStatus"],
        deadline, "電池状態取得の補助")
    if bd is None:
        if (supply == "AC" and btext == "1") or (supply == "電池" and btext == "2"):
            return None, ("helper_value", "給電の観測が矛盾（電源線と電池の状態が逆）")
    return supply, None


def _machine_info(deadline):
    """機械条件。(情報, 欠測) を返す。欠測は (項目, 理由コード, 説明) の列。

    timing では全項目が必須（欠測＝測定不成立）。outputs では参考（警告どまり）。
    """
    if deadline.expired():
        return ({"状態": "打切り（全体予算。条件取得を起動していない）"},
                [("機械条件", "total_deadline", "全体期限後は条件取得を起動しない")])
    info = {"os": platform.platform(), "python": sys.version,
            "cpu": os.environ.get("PROCESSOR_IDENTIFIER", "")}
    missing = []
    for key in ("os", "python", "cpu"):
        if not info[key]:
            info[key] = "不明"
            missing.append((key, "helper_empty", f"{key} の識別が取れない"))
    scheme, d = _helper_text(["powercfg", "/getactivescheme"], deadline, "電源プラン取得の補助")
    if d:
        info["電源プラン"] = "不明"
        missing.append(("電源プラン", d[0], d[1]))
    else:
        info["電源プラン"] = scheme
    supply, d = _power_supply(deadline)
    if d:
        info["給電"] = "不明"
        missing.append(("給電", d[0], d[1]))
    else:
        info["給電"] = supply
    return info, missing


def _teardown_result(deadline):
    """停止・撤収の確認結果。失敗・未確認の (理由コード, 説明) の列（空なら確認済み）。

    実際の監督・撤収の機構は版2 第1節の別工程で入れる。未導入の間は「未確認」を
    返し、確認できたとは言わない（close() を呼んだ事実だけでは合格にしない、の側）。
    """
    return [("stop_unconfirmed", "停止・撤収の確認手段は未導入（確認できたとは言わない）")]


def _after_kill(diag, deadline, 回=None, 側=None):
    """強制終了の後に停止・撤収の結果を確かめ、二次失敗として順に残す（版2 第3節）。"""
    failures = _teardown_result(deadline)
    for code, 説明 in failures:
        diag.fail(code, 説明,
                  影響="撤収未確認。後続を起動せず、人手の確認まで同じ対象で再試行しない",
                  次="今回分の残留（子孫・追加の許可・プロファイル）を手で確認",
                  回=回, 側=側, 工程="撤収")
    return failures


def _launch_cli(repo, input_path, work_dir, budget, deadline):
    """repo の CLI を窓なしの子として走らせ、記録を返す。負荷・条件の取得は呼び出し側。

    状態は親が観測できた事実（終了値・経過・上限）から決める。読み係の時間切れだけは
    CLI の報告（出力の文言）によるため、説明にその旨を残す。
    """
    argv = [sys.executable, "-B", "-X", "utf8", "-m", "unfold.cli",
            str(input_path), "--work", str(work_dir), "--color", "never"]
    timeout = min(budget, max(0.0, deadline.remaining()))  # 個別上限と全体の残りの小さい方
    cut = ("total_deadline", "全体期限") if deadline.remaining() < budget else ("run_deadline", "個別期限")
    t0 = time.perf_counter()
    try:
        r = subprocess.run(argv, cwd=str(repo), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except OSError:
        return {"repo": str(repo), "秒": None, "結果": "起動失敗",
                "理由コード": "cli_launch", "説明": "CLI を起動できない",
                "電力の行": None, "強制終了": False}
    except subprocess.TimeoutExpired:
        elapsed = time.perf_counter() - t0
        return {"repo": str(repo), "秒": elapsed,
                "結果": f"予算切れ（{cut[1]}。{timeout:.0f} 秒で強制終了）",
                "理由コード": cut[0], "説明": f"{cut[1]}（上限 {timeout:.0f} 秒）で強制終了",
                "電力の行": None, "強制終了": True}
    elapsed = time.perf_counter() - t0
    out = r.stdout or ""
    if r.returncode != 0:
        status = f"未完（exit {r.returncode}）"
        code, desc = "cli_exit", f"CLI が終了値 {r.returncode}（内部原因は不明）"
    elif "時間切れ" in out:
        status = "未完（読み係の時間切れ）"
        code, desc = "reader_timeout", "CLI の報告による読み係の時間切れ（既定枠）"
    else:
        status, code, desc = "完了", None, None
    power_line = _clean(next((l for l in out.splitlines() if l.startswith("# 電力の絞り:")), None))
    return {"repo": str(repo), "秒": elapsed, "結果": status,
            "理由コード": code, "説明": desc, "電力の行": power_line, "強制終了": False}


def _timing(args, deadline, exec_root, diag):
    machine, missing = _machine_info(deadline)
    for 項目, code, 説明 in missing:
        diag.fail(code, 説明, 影響="条件欠測。後続の測定を止め、比率は出さない",
                  次="条件取得の補助だけを先に確認", 工程="条件取得", 項目=項目)
    plan = []
    for i in range(args.runs):
        plan += ([("base", args.base), ("impl", args.impl)] if i % 2 == 0
                 else [("impl", args.impl), ("base", args.base)])
    records = []
    raw_secs = {"base": [], "impl": []}
    stop = missing[0][1] if missing else None  # 停止理由コード（後続の未実施を結び付ける）
    for n, (label, repo) in enumerate(plan, 1):
        side_name = "基点" if label == "base" else "対策"
        rec = {"repo": str(repo), "label": label, "秒": None,
               "負荷前": None, "負荷後": None, "電力の行": None}
        if stop is not None:
            rec["結果"] = f"未実施（停止: {stop}）"
            records.append(rec)
            continue
        if deadline.expired():
            stop = "total_deadline"
            diag.fail("total_deadline", "全体期限に達した",
                      影響=f"{n} 回目以降は未実施。比率は出さない",
                      次="全体の所要と予算の配分を確認", 回=n, 側=side_name)
            rec["結果"] = "未実施（全体打切り）"
            records.append(rec)
            continue
        before, d = _cpu_load(deadline)
        if d:
            stop = d[0]
            diag.fail(d[0], d[1],
                      影響=f"前負荷の欠測。{n} 回目は起動せず未実施、以降も未実施。比率は出さない",
                      次="負荷取得だけを先に確認", 回=n, 側=side_name, 工程="前負荷", 項目="CPU")
            rec["結果"] = "未実施（前負荷の欠測）"
            records.append(rec)
            continue
        work = exec_root / f"{label}-{n}"
        rec = _launch_cli(Path(repo), Path(args.input), work, args.budget, deadline)
        rec["label"] = label
        rec["負荷前"] = before
        rec["負荷後"] = None
        records.append(rec)
        if rec["結果"] != "完了":
            stop = rec.get("理由コード") or "unknown"
            diag.fail(stop, rec.get("説明") or "CLI が正常完了しなかった",
                      影響="この回は不成立。以降の試行は未実施にし、比率は出さない",
                      次=("全体の所要と予算の配分を確認"
                          if stop in ("run_deadline", "total_deadline")
                          else "該当側の CLI を単独で確認"),
                      回=n, 側=side_name, 工程="実行", 項目="CLI")
            if rec.get("強制終了"):
                _after_kill(diag, deadline, 回=n, 側=side_name)
            continue
        after, d = _cpu_load(deadline)
        rec["負荷後"] = after
        if d:
            stop = d[0]
            diag.fail(d[0], d[1],
                      影響=f"実施 {n} 回目の後負荷が欠測。以降は未実施、比率は出さない",
                      次="負荷取得だけを先に確認", 回=n, 側=side_name, 工程="後負荷", 項目="CPU")
            rec["結果"] = "完了（後負荷は欠測）"
            continue
        if not (isinstance(rec["秒"], (int, float)) and math.isfinite(rec["秒"]) and rec["秒"] > 0):
            stop = "unknown"
            diag.fail("unknown", "経過秒が正の有限値でない",
                      影響="この回は不成立。以降は未実施、比率は出さない",
                      次="親側の時計と計測の仕組みを確認", 回=n, 側=side_name, 工程="実行", 項目="経過秒")
            rec["結果"] = "完了（経過秒が不正）"
            continue
        if deadline.expired():
            # 版2 第1節: 最後の負荷取得を終えた時点でも全体期限以上なら打切り
            stop = "total_deadline"
            diag.fail("total_deadline", "負荷取得を終えた時点で全体期限以上",
                      影響="打切り。以降は未実施、比率は出さない",
                      次="全体の所要と予算の配分を確認", 回=n, 側=side_name, 工程="後負荷")
            continue
        raw_secs[label].append(rec["秒"])
        shown = None if rec["秒"] is None else round(rec["秒"], 2)
        print(f"{label}\t{shown} 秒\t{rec['結果']}\t負荷 {rec['負荷前']}→{rec['負荷後']}")
    not_run = sum(1 for r in records if r["結果"].startswith("未実施"))
    complete = (stop is None and not missing
                and all(r["結果"] == "完了" for r in records))
    result = {"mode": "timing", "input": str(args.input), "machine": machine,
              "runs": records, "計画回数": len(plan), "実施回数": len(plan) - not_run,
              "未実施": not_run,
              "全体": "完了" if complete else "打切り・欠測あり"}
    if stop is not None:
        result["停止理由"] = stop
    # 改善比率は全計画の比較が揃った場合だけ出す。中央値は丸め前の値から計算する
    if complete:
        medians = {label: statistics.median(raw_secs[label]) for label in ("base", "impl")}
        for label in ("base", "impl"):
            result[f"{label}_中央値"] = round(medians[label], 2)
        result["impl/base"] = round(medians["impl"] / medians["base"], 3)
        print(f"中央値: base {result['base_中央値']} 秒 / impl {result['impl_中央値']} 秒"
              f"（impl/base = {result['impl/base']}）")
    else:
        done = sum(1 for r in records if r["結果"] == "完了")
        print(f"計画 {len(plan)} 回のうち完了 {done} 回。改善比率は出さない（全計画が揃っていない）")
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
    """完了した CLI の出力を取りに行く。(出力, None) か (None, (理由コード, 定型の説明))。"""
    if deadline.expired():
        return None, ("total_deadline", "全体打切り。取得を始めていない")
    try:
        dirs = [d for d in Path(work).iterdir() if d.is_dir()]
    except OSError:
        return None, ("output_missing", "保存先を読めない")
    if len(dirs) != 1:
        return None, ("output_missing", f"保存先の中の実行フォルダが {len(dirs)} 個")
    try:
        return {"manifest": _normalized_manifest(dirs[0]),
                "files": _hash_outputs(dirs[0])}, None
    except OSError:
        return None, ("output_missing", "出力の読み出しに失敗")


def _outputs(args, deadline, exec_root, diag):
    machine, missing = _machine_info(deadline)
    for 項目, code, 説明 in missing:
        # outputs の機械条件は参考: 欠測は警告に留め、一致判定を変えない（版2 第2節）
        diag.warn(code, 説明, 影響="参考条件の欠測。一致判定は変えない",
                  次="条件取得の補助だけを先に確認", 工程="条件取得", 項目=項目)
    machine_cut = any(code == "total_deadline" for _item, code, _desc in missing)
    inputs = sorted(Path(args.inputs_dir).glob("*.md"))
    rows = []
    if not inputs:
        diag.fail("input_refused", "入力フォルダに *.md が無い", 影響="比較不能（終了 2）",
                  次="--inputs-dir の中身を確認", 工程="入力")
        return ({"mode": "outputs", "machine": machine, "rows": rows,
                 "計画": 0, "実施": 0, "未実施": 0, "全体": "比較不能（入力が空）"}, 2)
    not_run = 0
    stop = None
    for idx, src in enumerate(inputs, 1):
        pair = {}
        for label, repo in (("base", args.base), ("impl", args.impl)):
            side_name = "基点" if label == "base" else "対策"
            if stop is not None:
                pair[label] = {"結果": f"未実施（停止: {stop}）"}
                continue
            if deadline.expired():
                # 理由は一度だけ残す。後続の未実施を別の故障に数えない（版2 第3節）
                if not any(f["理由コード"] == "total_deadline" for f in diag.failures):
                    diag.fail("total_deadline", "全体期限に達した",
                              影響="この側から後は未実施。この組は比較不能・一致欄は未判定",
                              次="全体の所要と予算の配分を確認", 回=idx, 側=side_name)
                pair[label] = {"結果": "未実施（全体打切り）"}
                continue
            work = exec_root / f"out-{label}-{src.stem}"
            rec = _launch_cli(Path(repo), src, work, args.budget, deadline)
            side = {"結果": rec["結果"]}
            if rec["結果"] == "完了":
                got, miss = _collect_side(work, deadline)
                if got is None:
                    side["結果"] = f"出力欠測（{miss[1]}）"
                    diag.fail(miss[0], miss[1], 影響="この組は比較不能・一致欄は未判定",
                              次="該当側の保存先と CLI の出力を確認",
                              回=idx, 側=side_name, 工程="出力読出し")
                else:
                    side.update(got)
            else:
                diag.fail(rec.get("理由コード") or "unknown",
                          rec.get("説明") or "CLI が正常完了しなかった",
                          影響="この組は比較不能・一致欄は未判定",
                          次=("全体の所要と予算の配分を確認"
                              if rec.get("理由コード") in ("run_deadline", "total_deadline")
                              else "該当側の CLI を単独で確認"),
                          回=idx, 側=side_name, 工程="実行", 項目="CLI")
                if rec.get("強制終了"):
                    # 外側の打切りは計画を止める（版2 第1節）。撤収結果は二次失敗として残す
                    _after_kill(diag, deadline, 回=idx, 側=side_name)
                    stop = rec.get("理由コード") or "unknown"
            pair[label] = side
        comparable = all("manifest" in pair[s] and "files" in pair[s] for s in ("base", "impl"))
        if comparable and deadline.expired():
            # 版2 第1節・C15: 読出しを終えた時点で全体期限以上なら、揃っていても打切り
            comparable = False
            for label in ("base", "impl"):
                pair[label] = {"結果": pair[label]["結果"] + "（読出し後に全体期限）"}
            diag.fail("total_deadline", "出力読出しを終えた時点で全体期限以上",
                      影響="この組は比較不能・一致欄は未判定。以降は未実施",
                      次="全体の所要と予算の配分を確認", 回=idx, 工程="出力読出し")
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
                diff = sorted(_clean(k) for k in keys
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
    cut = (not_run > 0 or machine_cut or stop is not None
           or any("全体打切り" in (r["base結果"] + r["impl結果"]) for r in rows)
           or any(f["理由コード"] == "total_deadline" for f in diag.failures))
    result = {"mode": "outputs", "machine": machine, "rows": rows,
              "計画": len(inputs), "実施": len(inputs) - not_run, "未実施": not_run,
              "全体": "完了" if not cut else "打切り・欠測あり"}
    if stop is not None:
        result["停止理由"] = stop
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

    # --- 入口の検査。通らなければ CLI も条件取得も始めない（終了 2、端末だけ） ---
    def refuse(msg):
        print(f"power_compare: 入力拒否(input_refused): {msg}", file=sys.stderr)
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

    # --- 全体予算の時計と診断はここで一度だけ作る --------------------------------
    diag = Diag(args.mode)
    deadline = Deadline(clock=clock)
    t0 = time.perf_counter()
    if args.mode == "timing":
        result, code = _timing(args, deadline, exec_root, diag)
    else:
        result, code = _outputs(args, deadline, exec_root, diag)
    measured = time.perf_counter() - t0

    # --- 片付けと最終記録の時間は別記する（600 秒以内だったとは偽らない） ------
    t1 = time.perf_counter()
    result["実行領域"] = str(exec_root)
    result["全体実測秒"] = round(measured, 2)
    result["全体予算秒"] = deadline.total
    if measured > deadline.total:
        result["予算超過"] = True
    result["失敗"] = diag.failures
    result["警告"] = diag.warnings
    result["終了コード"] = code

    # --- 保存は排他的な新規作成。実行開始後に失敗したら --record が無くても、
    #     読み係が書けない実行領域の階層へ新規保存する（版2 第3節） ---------------
    save_path, auto = record, False
    if save_path is None and diag.failures:
        save_path = exec_root / "失敗の記録.json"
        auto = True
    if save_path is not None:
        try:
            save_path.parent.mkdir(parents=True, exist_ok=True)
            result["片付けと記録の秒"] = round(time.perf_counter() - t1, 2)
            with open(save_path, "x", encoding="utf-8") as f:
                f.write(json.dumps(result, ensure_ascii=False, indent=1))
            note = "（--record 未指定のため実行領域へ自動保存）" if auto else ""
            print(f"# 記録: {save_path}{note}")
        except OSError:
            code = 2
            first = "、".join(dict.fromkeys(f["理由コード"] for f in diag.failures)) or "なし"
            diag.fail("record_failed", "記録を新規保存できない（既存を上書きせず、保存済みとも言わない）",
                      影響="記録は残っていない。終了 2", 次="保存先の場所と既存ファイルを確認",
                      工程="記録")
            print(f"# 元の失敗: {first} ／ さらに record_failed（記録失敗）")
    print(f"# 終了コード: {code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
