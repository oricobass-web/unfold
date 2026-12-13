"""取り込み: 受け取ったファイルを作業用ディレクトリに写し、manifest（項目の一覧）を作る。

ここだけが元ファイルに触る。触るのは読むときだけで、原本には何も書かない:
- 入力が作業用ディレクトリの中（または同一）の指定は拒む
- 作業用ディレクトリが入力の中にあるときは、その配下を走査から除外する
- 写しは実行ごとの新しい保存先（work_dir/<時刻>/）に、排他的な新規作成（O_EXCL）で書く。
  存在確認と書き込みの間に割り込まれても、既存のファイル（やリンクの先）を上書きしない
- 写しの名前は連番＋短い拡張子だけ。長い拡張子は引き継がず、名前長の制限を超えない。
  元の名前と拡張子は manifest の source が保持する
- bytes と「大きすぎる」の札は、写した結果そのものから確定する（コピー前の情報を信じない）

項目の札:
- source: 元の絶対パス
- copy:   写しの絶対パス
- bytes:  写しの大きさ
- kind:   種類。ここでは全部「不明」。v0.2 の detect が書き換える
- notes:  注記の列（pipeline の閉じた語彙）。上限超えは「大きすぎる」を付けて分解しない
"""

import time
from pathlib import Path

from unfold import pipeline

MAX_BYTES = 10_000_000  # これを超えるファイルは写すだけで分解しない
MAX_SUFFIX = 16  # 写しの名前に引き継ぐ拡張子の長さの上限（ドット込み）


def _new_run_dir(work_dir):
    """実行ごとの保存先を work_dir の中に新しく作る。既存の名前とは衝突させない。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1, 1000):
        candidate = work_dir / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            candidate.mkdir()  # 排他的に作る。既にあれば FileExistsError
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"作業用ディレクトリに保存先を作れない: {work_dir}")


def _copy_new(src, dst):
    """dst を排他的に新規作成してから写し、写した大きさを返す。

    exists() の確認ではなく "xb"（O_EXCL）で開く。確認と書き込みの間に
    何か（ファイルやハードリンク）を差し込まれても、開く時点で安全に失敗し、
    その先にある既存の中身を切り詰めない。
    """
    size = 0
    with open(src, "rb") as s, open(dst, "xb") as d:
        while True:
            chunk = s.read(1024 * 1024)
            if not chunk:
                break
            d.write(chunk)
            size += len(chunk)
    return size


def take(src, work_dir="work", max_bytes=MAX_BYTES):
    """ファイルまたはディレクトリを受け取り、写して (manifest, 保存先) を返す。

    取り込みは「パス → 項目の列」の入口係であり、部品の約束（項目 → 項目）とは形が違う。
    そのため枠には登録せず、cli が直接呼ぶ。枠に乗るのは取り込みの後の係から。
    """
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"見つからない: {src}")

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    src_r = src.resolve()
    work_r = work_dir.resolve()

    if src_r == work_r or work_r in src_r.parents:
        raise ValueError(
            f"入力が作業用ディレクトリと重なっている。--work で別の場所を指定する: {src}"
        )

    if src_r.is_dir():
        files = sorted(
            p
            for p in src_r.rglob("*")
            if p.is_file()
            and p.resolve() != work_r
            and work_r not in p.resolve().parents
        )
    else:
        files = [src_r]

    run_dir = _new_run_dir(work_r)

    manifest = []
    for i, path in enumerate(files, start=1):
        suffix = path.suffix if len(path.suffix) <= MAX_SUFFIX else ""
        copy_to = run_dir / f"{i:03d}{suffix}"
        try:
            size = _copy_new(path, copy_to)
        except FileExistsError:
            raise FileExistsError(f"写し先が既にある。中止する: {copy_to}")
        item = {
            "source": str(path),
            "copy": str(copy_to),
            "bytes": size,
            "kind": "不明",
            "notes": [],
        }
        if size > max_bytes:
            item = pipeline.note(item, "大きすぎる", f"{size} bytes")
        manifest.append(item)
    return manifest, run_dir
