"""取り込み: 受け取ったファイルを作業用ディレクトリに写し、manifest（項目の一覧）を作る。

ここだけが元ファイルに触る。以降の係は写し（copy の札）だけを読む。

項目の札:
- source: 元の絶対パス
- copy:   写しの絶対パス（連番つき。名前の衝突を避ける）
- bytes:  大きさ
- kind:   種類。ここでは全部「不明」。v0.2 の detect が書き換える
- note:   特記。上限を超えたファイルは写すだけで分解しないので「大きすぎる」と書く
"""

import shutil
from pathlib import Path

MAX_BYTES = 10_000_000  # これを超えるファイルは写すだけで分解しない


def take(src, work_dir="work", max_bytes=MAX_BYTES):
    """ファイルまたはディレクトリを受け取り、work_dir に写して manifest を返す。

    取り込みは「パス → 項目の列」の入口係であり、部品の約束（項目 → 項目）とは形が違う。
    そのため枠には登録せず、cli が直接呼ぶ。枠に乗るのは取り込みの後の係から。
    """
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"見つからない: {src}")

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    if src.is_dir():
        files = sorted(p for p in src.rglob("*") if p.is_file())
    else:
        files = [src]

    manifest = []
    for i, path in enumerate(files, start=1):
        size = path.stat().st_size
        copy_to = work_dir / f"{i:03d}_{path.name}"
        shutil.copyfile(path, copy_to)
        manifest.append(
            {
                "source": str(path.resolve()),
                "copy": str(copy_to.resolve()),
                "bytes": size,
                "kind": "不明",
                "note": "大きすぎる" if size > max_bytes else "",
            }
        )
    return manifest
