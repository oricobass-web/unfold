"""取り込み: 受け取ったファイルを作業用ディレクトリに写し、manifest（項目の一覧）を作る。

ここだけが元ファイルに触る。触るのは読むときだけで、原本には何も書かない:
- 入力と作業用ディレクトリが同一・内包の指定は拒む
- 入力の走査から作業用ディレクトリ配下は除外する
- 写しは実行ごとの新しい保存先（work_dir/<時刻>/）に置き、既存ファイルを上書きしない
- 写しの名前は連番＋拡張子だけ（元の名前が長くても名前長制限を超えない）。元の名前は manifest が保持する

項目の札:
- source: 元の絶対パス
- copy:   写しの絶対パス
- bytes:  大きさ
- kind:   種類。ここでは全部「不明」。v0.2 の detect が書き換える
- note:   特記。上限を超えたファイルは写すだけで分解しないので「大きすぎる」と書く
"""

import shutil
import time
from pathlib import Path

MAX_BYTES = 10_000_000  # これを超えるファイルは写すだけで分解しない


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
        size = path.stat().st_size
        copy_to = run_dir / f"{i:03d}{path.suffix}"
        if copy_to.exists():
            raise FileExistsError(f"写し先が既にある。中止する: {copy_to}")
        shutil.copyfile(path, copy_to)
        manifest.append(
            {
                "source": str(path),
                "copy": str(copy_to),
                "bytes": size,
                "kind": "不明",
                "note": "大きすぎる" if size > max_bytes else "",
            }
        )
    return manifest, run_dir
