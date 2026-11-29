"""種類の判定: 拡張子と、中身の頭の照合の二段で、項目に kind の札を書く。

枠に乗る最初の部品。項目（dict）を受け取り、札を書き換えて返す。読むのは写しだけ。

- 一段目（拡張子）: 元の名前の拡張子から 文書／コード／不明 を仮決めする
- 二段目（中身の頭）: 写しの先頭バイトを見る。よく知られた頭（zip、PDF、実行ファイル等）や
  バイナリらしさが拡張子の言い分と食い違えば、kind は「不明」に倒し、note に食い違いを書く。
  拡張子は偽装されるので、迷ったら信じないほうに倒す（docs/filetypes.md 参照）
"""

from pathlib import Path

import pipeline

DOC_EXTS = {".md", ".txt"}
CODE_EXTS = {".py", ".js", ".rb", ".sh", ".ps1", ".bat", ".cmd", ".c", ".h", ".java", ".go", ".rs", ".ts"}

# 中身の頭でわかる、文書でもコードでもないもの
MAGICS = [
    (b"MZ", "実行ファイル"),
    (b"\x7fELF", "実行ファイル"),
    (b"%PDF", "PDF"),
    (b"PK\x03\x04", "zip 系（Office 文書や書庫）"),
    (b"\xd0\xcf\x11\xe0", "旧 Office（OLE2）"),
]

HEAD_BYTES = 512


def _kind_by_ext(name):
    suffix = Path(name).suffix.lower()
    if suffix in DOC_EXTS:
        return "文書"
    if suffix in CODE_EXTS:
        return "コード"
    return "不明"


def _looks_binary(head):
    """頭のバイト列がバイナリらしいか。NUL か、改行・タブ以外の制御文字が多ければ真。"""
    if not head:
        return False
    if b"\x00" in head:
        return True
    control = sum(1 for b in head if b < 0x20 and b not in (0x09, 0x0A, 0x0D))
    return control / len(head) > 0.05


@pipeline.part("detect")
def scan(item):
    """kind を判定して札を書く。食い違いは note に残す。"""
    by_ext = _kind_by_ext(item["source"])
    head = Path(item["copy"]).read_bytes()[:HEAD_BYTES]

    magic_name = next((name for magic, name in MAGICS if head.startswith(magic)), None)

    kind = by_ext
    mismatch = ""
    if magic_name:
        kind = "不明"
        mismatch = f"食い違い: 中身の頭は {magic_name}"
        if by_ext != "不明":
            mismatch += f"（拡張子は {by_ext} と言っている）"
    elif by_ext in ("文書", "コード") and _looks_binary(head):
        kind = "不明"
        mismatch = f"食い違い: 拡張子は {by_ext} だが中身はバイナリらしい"

    notes = [n for n in (item.get("note", ""), mismatch) if n]
    return {**item, "kind": kind, "note": "; ".join(notes)}
