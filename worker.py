"""小部屋: 項目ひとつを、使い捨ての子プロセスで枠に通す。

写しを読む作業（detect・unfold・hidden・reconcile・render・view）は全部ここを通る。
悪いファイルで読み係が固まっても壊れても、被害はその子プロセス一つで終わる。

決めごと（issue #5 のコメント参照）:
- 親子の受け渡しは文字（JSON）だけ。pickle のような「受けた瞬間に動く」形式は使わない
- 子は -I（隔離モード）で起動し、作業ディレクトリも work/ の外。差し込みモジュールを拾わない
- 子の報告も信じない: JSON として読むだけ。乗っ取られた子にできるのは嘘の報告までで、
  親でのコード実行には至らない（被害範囲は「誤報告まで」）
- 時間切れ・異常終了は「未完」の注記になり、項目は分解されないまま一覧に残る
"""

import json
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    # -I（隔離モード）で起動された子は自分のディレクトリが import パスに入らないため、
    # ここだけ明示して許す（work/ やカレントディレクトリは入れない）
    sys.path.insert(0, str(_HERE))

import pipeline  # noqa: E402

TIMEOUT_SECONDS = 10  # 1 ファイルあたりの既定。cli の --timeout で変更できる


def run_apart(item, timeout=TIMEOUT_SECONDS, _argv=None):
    """項目ひとつを子プロセスの枠に通して返す。失敗は「未完」の注記として返す。

    _argv は試験用の差し替え口（遅い子・壊れる子を演じさせる）。
    """
    argv = _argv or [sys.executable, "-I", str(_HERE / "worker.py")]
    try:
        proc = subprocess.run(
            argv,
            input=json.dumps(item, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=str(_HERE),  # work/ の中では動かさない
        )
    except subprocess.TimeoutExpired:
        return pipeline.note(item, "未完", f"時間切れ（{timeout} 秒）")
    if proc.returncode != 0:
        return pipeline.note(item, "未完", f"異常終了（exit {proc.returncode}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = None
    if not isinstance(out, dict):
        return pipeline.note(item, "未完", "子の返事が JSON として読めない")
    return out


def _child_main():
    """子プロセスの入口: stdin の項目を枠に通し、結果を stdout に JSON で返す。"""
    import detect  # noqa: F401  部品の登録（子プロセスの中で）
    import hidden  # noqa: F401
    import reconcile  # noqa: F401
    import render  # noqa: F401
    import unfold  # noqa: F401
    import view  # noqa: F401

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
