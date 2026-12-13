"""照合: 部品から元の形に組み直し、元の写しと比べ、落としたものの一覧を出す。

分解は捨てる作業ではなく、全部に札を付けて並べ直す作業（DESIGN.md「分解の決めごと」）。
意図して落とした物（見出しの記号、空白、空行、BOM、改行）も黙って消さず、
「落とした: 種類、場所（行と桁）、量（文字数）」として一覧に載せる。

やり方: 行ごとに、部品から組み直した文字列が元の行の「部分列」として現れるかを歩いて確かめ、
飛ばした文字を位置つきで回収する。回収できれば「組み直し＋落としたもの＝元の行」が成り立つ。
部分列として現れなければ、分解が中身を変えたということなので「不一致」として報告する。
"""

from pathlib import Path

from unfold import pipeline

MAX_DROPPED = 1000  # 1 項目あたりの一覧の上限。超えた分は件数と文字数に畳む（#26）

# str.splitlines() が行を切る区切りの全種類。分解（unfold）も照合もこれで行を数えるので、
# ここに無い区切りで切られた行があると、その区切りは黙って消える（#33）。
# CRLF は 2 文字で 1 つの区切り。表示名は端末に出すので ASCII のみにする
SEPARATORS = {
    "\n": "LF",
    "\r\n": "CRLF",
    "\r": "CR",
    "\x0b": "VT",
    "\x0c": "FF",
    "\x1c": "FS",
    "\x1d": "GS",
    "\x1e": "RS",
    "\x85": "NEL",
    "\u2028": "U+2028",
    "\u2029": "U+2029",
}


def _split_ending(kept):
    """keepends=True で切った一行を (中身, 区切り) に分ける。最終行など区切りが無ければ ""。"""
    if kept.endswith("\r\n"):
        return kept[:-2], "\r\n"
    if kept and kept[-1] in SEPARATORS:
        return kept[:-1], kept[-1]
    return kept, ""


def _rebuild(part):
    """部品ひとつを元の形に戻す。"""
    if part["type"] == "見出し":
        return "#" * part["level"] + part["text"]
    return part["text"]


def _classify(run):
    if run.isspace():
        return "空白"
    return "記号など"


_BLOCK = 64  # 行の突き合わせで、まとめて比べる幅（文字数）


def _diff_line(original, rebuilt):
    """rebuilt が original の部分列なら、落ちた文字の並びを (桁, 文字列) で返す。

    部分列でなければ None（分解が中身を変えている）。
    突き合わせ方は、rebuilt の一文字ずつを original の「まだ使っていない所の、いちばん手前」
    に当てていくもの（元の書き方は tests/test_reconcile.py に仕様として残してある）。
    長い行では、同じ結果をまとまりごとに出す（#59）: rebuilt を _BLOCK 文字ずつに区切り、
    そのまとまりが original の今の位置にそのまま在れば、一文字ずつ当てても必ず隣に当たり
    続けるので、まとめて進める。そのまま無ければ、そのまとまりだけ元の書き方で当てる。
    _BLOCK 文字以下の短い行は、まとめる得が無いので、元の書き方のまま当てる（区切る手間を
    足すと、短い切れ目の多い行が何十万もある文書で、元より 1 割遅くなった。別席の計測）。
    """
    if rebuilt == original:
        return []  # 何も落としていない行（いちばん多い形）
    drops = []
    i = 0
    if len(rebuilt) <= _BLOCK:
        for ch in rebuilt:
            j = original.find(ch, i)
            if j < 0:
                return None
            if j > i:
                drops.append((i, original[i:j]))
            i = j + 1
        if i < len(original):
            drops.append((i, original[i:]))
        return drops
    for k in range(0, len(rebuilt), _BLOCK):
        block = rebuilt[k : k + _BLOCK]
        if original.startswith(block, i):
            i += len(block)
            continue
        for ch in block:
            j = original.find(ch, i)
            if j < 0:
                return None
            if j > i:
                drops.append((i, original[i:j]))
            i = j + 1
    if i < len(original):
        drops.append((i, original[i:]))
    return drops


@pipeline.part("reconcile")
def check(item):
    """parts から組み直して写しと照合し、dropped（落としたものの一覧）の札を足す。"""
    parts = item.get("parts")
    if parts is None:
        return item  # 分解されていない項目は素通し

    raw = Path(item["copy"]).read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")

    dropped = []
    over_count = 0
    over_chars = 0

    def _add(entry):
        # 空白だらけのファイル等で一覧自体が資源攻撃にならないよう、量は畳む（#26）
        nonlocal over_count, over_chars
        if len(dropped) < MAX_DROPPED:
            dropped.append(entry)
        else:
            over_count += 1
            over_chars += entry["chars"]

    if raw.startswith(b"\xef\xbb\xbf"):
        _add({"type": "BOM", "line": 1, "col": 1, "chars": 1, "text": "\ufeff"})

    # 行の切り方は unfold と同じ splitlines。区切りは捨てずに種類ごとに数える（#33）
    split = [_split_ending(kept) for kept in text.splitlines(keepends=True)]
    endings = {}
    for _, sep in split:
        if sep:
            endings[sep] = endings.get(sep, 0) + 1
    if endings:
        # LF と CRLF は 0 件でも書く（従来の表示のまま）。ほかは現れた種類だけ足す
        shown = ["\n", "\r\n"] + [sep for sep in SEPARATORS if sep in endings and sep not in ("\n", "\r\n")]
        _add(
            {
                "type": "改行",
                "line": 0,
                "col": 0,
                "chars": sum(len(sep) * n for sep, n in endings.items()),
                "text": " ".join(f"{SEPARATORS[sep]}×{endings.get(sep, 0)}" for sep in shown),
            }
        )

    by_line = {}
    for p in parts:
        by_line.setdefault(p["line"], []).append(p)

    mismatch = False
    kept_chars = 0  # 部品として残った文字数（組み直した形で数える）
    for lineno, (line, _) in enumerate(split, start=1):
        rebuilt = "".join(_rebuild(p) for p in by_line.pop(lineno, []))
        if not rebuilt:
            if not line:
                _add({"type": "空行", "line": lineno, "col": 1, "chars": 0, "text": ""})
            else:
                _add(
                    {"type": _classify(line), "line": lineno, "col": 1, "chars": len(line), "text": line}
                )
            continue
        drops = _diff_line(line, rebuilt)
        if drops is None:
            mismatch = True
            _add(
                {"type": "不一致", "line": lineno, "col": 1, "chars": len(line), "text": line}
            )
            continue
        kept_chars += len(rebuilt)
        for col0, run in drops:
            _add(
                {"type": _classify(run), "line": lineno, "col": col0 + 1, "chars": len(run), "text": run}
            )

    # 元に無い行を指す部品は、どの行とも突き合わされない。黙って通さない
    stray = bool(by_line)

    # 総量の検算: 部品に残った文字数＋落としたものの文字数＝元の文字数。
    # 行ごとの照合が見ない所（区切りなど）で文字が消えても、ここで合わなくなる（#33）。
    # 不一致の行は元の行まるごとを落としたものに載せているので、同じ式で数えられる
    original_chars = len(text) + (1 if raw.startswith(b"\xef\xbb\xbf") else 0)
    dropped_chars = sum(d["chars"] for d in dropped) + over_chars
    unaccounted = original_chars - kept_chars - dropped_chars

    if over_count:
        dropped.append(
            {"type": "省略", "line": 0, "col": 0, "chars": over_chars, "text": f"ほか {over_count} 件"}
        )

    out = {**item, "dropped": dropped, "reconciled": not (mismatch or stray or unaccounted)}
    if mismatch:
        out = pipeline.note(out, "照合不一致", "組み直しが元の行と合わない行がある")
    if stray:
        out = pipeline.note(out, "照合不一致", "元に無い行を指す部品がある")
    if unaccounted:
        out = pipeline.note(
            out, "照合不一致", f"文字数が合わない（行方の分からない文字: {unaccounted}）"
        )
    return out
