"""種類の判定: 拡張子と、中身の頭の照合の二段で、項目に kind の札を書く。

枠に乗る最初の部品。項目（dict）を受け取り、札を書き換えて返す。読むのは写しだけ。

- 一段目（拡張子）: 元の名前の拡張子から 文書／コード／不明 を仮決めする
- 二段目（中身の頭）: 写しの先頭バイトを見る。よく知られた頭（zip、PDF、実行ファイル等）や
  バイナリらしさが拡張子の言い分と食い違えば、kind は「不明」に倒し、note に食い違いを書く。
  拡張子は偽装されるので、迷ったら信じないほうに倒す（docs/filetypes.md 参照）
"""

from pathlib import Path

from unfold import pipeline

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
MAGIC_SHOWN = 8  # 不明の観察で見せる頭のバイト数


def _read_head(copy):
    """写しの頭だけを読む。全量を読んでから切らない: 「大きすぎる」の札が付いた項目も
    種類の判定には来るので、ここで全量を確保すると大きさの上限が効かなくなる（#34）。"""
    with open(copy, "rb") as f:
        return f.read(HEAD_BYTES)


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


def _suffix_as_written(name):
    """名前の拡張子を、書かれた綴りのまま返す。無ければ ""。

    種類の仮決め（_kind_by_ext）は小文字にして比べるが、観察は見たままを書く（#41）。
    `a.XYZ` は `.XYZ`。`file.` のように点で終わる名前は、点だけの拡張子 `.` として言う
    （Path.suffix は末尾の点を拡張子に数えず、何も無かったことになる）。
    """
    name = Path(name).name
    if name.endswith(".") and name.strip("."):
        return "."
    return Path(name).suffix


def _observe_unknown(out, head):
    """「不明」に鑑定の観察を付ける。鑑定しきれなくても、受け取った人が次の行動
    （捨てる・隔離して調べる・送り主に聞く）を選べる材料は必ず出す（#28）。

    判定の言葉は書かず、見た事実だけを書く（#41）: 「文字らしい」は、頭が zip や PDF の
    ファイルにも付き、「安全な文書」と読まれる口になる。数えたものをそのまま言う。
    量（chars）は、見た対象の量にそろえる: 拡張子は拡張子の字数、ほかは見たバイト数。
    観察は三つまで: 不明は分解に進まないので、一覧の一行だけが見え場で、そこに並ぶのは
    階層ごとに cli.MANIFEST_MAX_PER_LEVEL 件まで。四つ目を足すと黙って畳まれる
    （tests/test_detect.py が見張っている）。
    """
    suffix = _suffix_as_written(out["source"])
    out = pipeline.note(out, "拡張子", suffix if suffix else "（なし）", chars=len(suffix))
    if head:
        shown = head[:MAGIC_SHOWN]
        out = pipeline.note(out, "マジックバイト", " ".join(f"{b:02x}" for b in shown), chars=len(shown))
        nul = head.count(0)
        control = sum(1 for b in head if 0 < b < 0x20 and b not in (0x09, 0x0A, 0x0D))
        seen = f"頭 {len(head)} バイト中、NUL {nul} 個・ほかの制御文字 {control} 個"
    else:
        seen = "空（0 バイト）"
    return pipeline.note(out, "バイナリらしさ", seen, chars=len(head))


@pipeline.part("detect")
def scan(item):
    """kind を判定して札を書く。食い違いは note に残し、不明には観察を添える。"""
    by_ext = _kind_by_ext(item["source"])
    head = _read_head(item["copy"])

    magic_name = next((name for magic, name in MAGICS if head.startswith(magic)), None)

    kind = by_ext
    mismatch = ""
    if magic_name:
        kind = "不明"
        mismatch = f"中身の頭は {magic_name}"
        if by_ext != "不明":
            mismatch += f"（拡張子は {by_ext} と言っている）"
    elif by_ext in ("文書", "コード") and _looks_binary(head):
        kind = "不明"
        mismatch = f"拡張子は {by_ext} だが中身はバイナリらしい"

    out = {**item, "kind": kind}
    if mismatch:
        out = pipeline.note(out, "食い違い", mismatch)
    if kind == "不明":
        out = _observe_unknown(out, head)
    return out
