"""照合: 部品から元の形に組み直し、元の写しと比べ、落としたものの一覧を出す。

分解は捨てる作業ではなく、全部に札を付けて並べ直す作業（DESIGN.md「分解の決めごと」）。
意図して落とした物（見出しの記号、空白、空行、BOM、改行）も黙って消さず、
「落とした: 種類、場所（行と桁）、量（文字数）」として一覧に載せる。

やり方: 行ごとに、部品から組み直した文字列が元の行の「部分列」として現れるかを歩いて確かめ、
飛ばした文字を位置つきで回収する。回収できれば「組み直し＋落としたもの＝元の行」が成り立つ。
部分列として現れなければ、分解が中身を変えたということなので「不一致」として報告する。
"""

from pathlib import Path

import pipeline

MAX_DROPPED = 1000  # 1 項目あたりの一覧の上限。超えた分は件数と文字数に畳む（#26）


def _rebuild(part):
    """部品ひとつを元の形に戻す。"""
    if part["type"] == "見出し":
        return "#" * part["level"] + part["text"]
    return part["text"]


def _classify(run):
    if run.isspace():
        return "空白"
    return "記号など"


def _diff_line(original, rebuilt):
    """rebuilt が original の部分列なら、落ちた文字の並びを (桁, 文字列) で返す。

    部分列でなければ None（分解が中身を変えている）。
    """
    drops = []
    i = 0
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
        _add({"type": "BOM", "line": 1, "col": 1, "chars": 1, "text": "﻿"})

    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    if lf or crlf:
        _add(
            {"type": "改行", "line": 0, "col": 0, "chars": lf + 2 * crlf, "text": f"LF×{lf} CRLF×{crlf}"}
        )

    by_line = {}
    for p in parts:
        by_line.setdefault(p["line"], []).append(p)

    mismatch = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        rebuilt = "".join(_rebuild(p) for p in by_line.get(lineno, []))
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
        for col0, run in drops:
            _add(
                {"type": _classify(run), "line": lineno, "col": col0 + 1, "chars": len(run), "text": run}
            )

    if over_count:
        dropped.append(
            {"type": "省略", "line": 0, "col": 0, "chars": over_chars, "text": f"ほか {over_count} 件"}
        )

    out = {**item, "dropped": dropped, "reconciled": not mismatch}
    if mismatch:
        out = pipeline.note(out, "照合不一致", "組み直しが元の行と合わない行がある")
    return out
