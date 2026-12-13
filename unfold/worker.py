"""小部屋: 項目ひとつを、使い捨ての子プロセスで枠に通す。

写しを読む作業（detect・unfold・hidden・unclear・reconcile・render・view）は全部ここを通る。
悪いファイルで読み係が固まっても壊れても、被害はその子プロセス一つで終わる。

決めごと（issue #5 のコメント参照）:
- 親子の受け渡しは文字（JSON）だけ。pickle のような「受けた瞬間に動く」形式は使わない
- 子は -I（隔離モード）で起動し、作業ディレクトリも work/ の外。差し込みモジュールを拾わない
- 子の報告も信じない: JSON として読み、親の表示が読める形かを確かめてから、親が使う札だけを
  受け取る（_accept、#35）。決まりに合わない返事は「未完」。乗っ取られた子にできるのは
  嘘の報告までで、親でのコード実行には至らない（親に対する被害範囲は「誤報告まで」。
  子は使い手と同じ権限で動くので、ファイルの権限の境界ではない: DESIGN.md「保証の範囲」）
- 親が止まらないのは、子の時間切れ・異常終了・決まりに合わない返事に対して。メモリには
  上限が無い: 子の返事は終わるまで全部メモリに貯めるので、巨大な返事で親のメモリを
  使い切らせる形は防げていない（#57）
- 時間切れ・異常終了は「未完」の注記になり、項目は分解されないまま一覧に残る
"""

import json
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent  # unfold パッケージの場所
if str(_HERE.parent) not in sys.path:
    # -I（隔離モード）で起動された子は import パスが素のままで、unfold パッケージが
    # 見つからない。パッケージの親（リポジトリの根、または site-packages）だけ明示して
    # 許す（work/ やカレントディレクトリは入れない）
    sys.path.insert(0, str(_HERE.parent))

from unfold import pipeline  # noqa: E402

TIMEOUT_SECONDS = 10  # 1 ファイルあたりの土台。大きさに関わらず、ここまでは待つ
TIMEOUT_PER_MB = 3  # 大きさに応じて足す幅（1MB あたりの秒数）
TIMEOUT_MAX_SECONDS = 60  # 天井。どんな大きさでも、1 ファイルにこれ以上は待たない


def time_allowed(item):
    """項目ひとつに許す秒数: 土台＋大きさに比例する幅。天井で頭打ち。

    時間の上限が固定だと、大きさの上限（10MB）近い文書は細工が無くても時間切れになる
    （9.6MB の普通の文書で 14 秒）。量に応じて幅を持たせる。
    物差しは bytes だけ: intake が写した結果から親が自分で確定した数字で、信じてよい。
    文の数や進み具合は子にしか分からず、子の報告は信じないので物差しにしない
    （乗っ取られた子が「進んでいる」と言い続ければ、止められなくなる）。
    """
    size = item.get("bytes", 0)
    if not isinstance(size, int) or size < 0:
        size = 0
    return min(TIMEOUT_MAX_SECONDS, TIMEOUT_SECONDS + TIMEOUT_PER_MB * size // 1_000_000)


def run_apart(item, timeout=None, _argv=None, box=None):
    """項目ひとつを子プロセスの枠に通して返す。失敗は「未完」の注記として返す。

    timeout を省くと、大きさに応じた秒数（time_allowed）になる。指定すればその秒数で固定。
    box を渡すと、子は檻（sandbox の Box）の中で動く。この係は檻の中身を知らず、
    box.run_worker(入力の文字, 秒数) が (exit code, stdout の文字) を返し、時間切れを
    subprocess.TimeoutExpired で言う、という約束だけに頼る。受け渡しと確かめは従来と同じ。
    _argv は試験用の差し替え口（遅い子・壊れる子を演じさせる。box より優先）。
    """
    if timeout is None:
        timeout = time_allowed(item)
    payload = json.dumps(item, ensure_ascii=False)
    try:
        if box is not None and _argv is None:
            returncode, stdout = box.run_worker(payload, timeout)
        else:
            argv = _argv or [sys.executable, "-I", str(_HERE / "worker.py")]
            proc = subprocess.run(
                argv,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",  # 読めないバイトで親が落ちない。置換文字になり、JSON として読めなければ未完
                timeout=timeout,
                cwd=str(_HERE),  # work/ の中では動かさない
            )
            returncode, stdout = proc.returncode, proc.stdout
    except subprocess.TimeoutExpired:
        return pipeline.note(item, "未完", f"時間切れ（{timeout} 秒）")
    if returncode != 0:
        return pipeline.note(item, "未完", f"異常終了（exit {returncode}）")
    try:
        out = json.loads(stdout)
    except (ValueError, RecursionError):  # 括弧を何万重にも重ねた返事は RecursionError になる
        out = None
    if not isinstance(out, dict):
        return pipeline.note(item, "未完", "子の返事が JSON として読めない")
    return _accept(item, out)


# 子が書いてよい札。親はこれだけを受け取り、他は元の項目（親が自分で確定した札）のまま使う
_NOTE_KEYS = {"type", "text", "line", "chars"}
# 子が書き出すファイル。場所は子の言い分を使わず、親が写しの場所から自分で組み立てる
_OUTPUT_FILES = {"text_file": ".text.txt", "view_file": ".view.html"}


def _is_count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _notes_problem(item, out):
    """注記まわりの札が、親の表示がそのまま読める形か。おかしければ札の名前を返す。"""
    notes = out.get("notes")
    if not isinstance(notes, list):
        return "notes"
    mine = item.get("notes", [])
    if notes[: len(mine)] != mine:
        return "notes"  # 親が付けた注記（大きすぎる、など）を子が消したり書き換えたりしている
    kept = {}
    for n in notes:
        if not isinstance(n, dict) or not set(n) <= _NOTE_KEYS:
            return "notes"
        if not isinstance(n.get("type"), str) or not isinstance(n.get("text"), str):
            return "notes"  # 型を先に見る: 文字でない type（リストなど）は、表を引くだけで落ちる
        if n["type"] not in pipeline.NOTE_TYPES:
            return "notes"
        if any(k in n and not _is_count(n[k]) for k in ("line", "chars")):
            return "notes"
        kept[n["type"]] = kept.get(n["type"], 0) + 1
    if any(c > pipeline.MAX_NOTES_PER_TYPE for c in kept.values()):
        return "notes"
    for key, names in (("notes_overflow", pipeline.NOTE_LEVELS), ("notes_overflow_types", pipeline.NOTE_TYPES)):
        folded = out.get(key, {})
        if not isinstance(folded, dict):
            return key
        for name, o in folded.items():
            if name not in names or not isinstance(o, dict) or set(o) != {"count", "chars"}:
                return key
            if not (_is_count(o["count"]) and _is_count(o["chars"])):
                return key
    return None


def _accept(item, out):
    """子の返事を確かめ、親が使う札だけを元の項目に載せて返す。おかしければ「未完」。

    読むのは人なので、確かめるのは三つだけ（#35）: 親が落ちないこと、読む人の画面に
    生の制御文字が届かないこと、おかしかったら「どの札が」と文字で言うこと。
    - 親が自分で確定した札（source・copy・bytes）は、子の返事を見ずに元の値を使う
    - 子から受け取るのは kind・注記・text だけ。親の表示が読める形かを確かめる
    - 書き出したファイルの場所は、親が写しの場所から組み立てる。在ることも確かめる
    - 一つでもおかしければ、項目ごと「未完」にする: 決まりを外した子の、残りの報告は信用しない
    中身の嘘（観察を消す、「一致」と言い張る）は、ここでは見抜けない（被害範囲は「誤報告まで」）。
    生の制御文字は、出す直前に親が可視化する（cli）。
    """

    def refuse(tag):
        return pipeline.note(item, "未完", f"子の返事が決まりに合わない（{tag}）")

    kind = out.get("kind")
    if not isinstance(kind, str) or kind not in pipeline.ROUTES:
        return refuse("kind")
    tag = _notes_problem(item, out)
    if tag:
        return refuse(tag)
    if "text" in out and not isinstance(out["text"], str):
        return refuse("text")

    accepted = {**item, "kind": kind, "notes": out["notes"]}
    for key in ("notes_overflow", "notes_overflow_types", "text"):
        if key in out:
            accepted[key] = out[key]
    for key, suffix in _OUTPUT_FILES.items():
        if key not in out:
            continue
        try:
            copy = Path(item["copy"])
            path = copy.parent / f"{copy.stem}{suffix}"
            found = path.is_file()
        except (KeyError, TypeError, ValueError, OSError):
            found = False
        if not found:
            return refuse(key)  # 書き出したと言うのに、決まった場所に無い
        accepted[key] = str(path)
    return accepted


def _child_main():
    """子プロセスの入口: stdin の項目を枠に通し、結果を stdout に JSON で返す。"""
    from unfold import detect  # noqa: F401  部品の登録（子プロセスの中で）
    from unfold import hidden  # noqa: F401
    from unfold import unclear  # noqa: F401
    from unfold import reconcile  # noqa: F401
    from unfold import render  # noqa: F401
    from unfold import unfold  # noqa: F401
    from unfold import view  # noqa: F401

    # 入出力はバイトで持ち、UTF-8 を明示する。-I の子は環境変数を無視するので、
    # 端末のコードページ任せにすると Windows で中身が化け、枠が素通りする
    item = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    out = pipeline.run(item)
    # 中間生成物は返さない。親が使うのは札と text だけで、返事は小さいほどよい
    out.pop("parts", None)
    out.pop("dropped", None)
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    _child_main()
