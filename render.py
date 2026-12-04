"""表示: 分解結果を素の text に整え、写しの隣に書き出す。形は落として文字だけ。

出力も信じない（DESIGN.md「簡易な隔離」）: 入力由来の文字を出すときは、
表示できない文字（制御文字など）を必ず可視化してから出す。
"""

from pathlib import Path

import pipeline


def visible(s):
    """表示できない文字（制御文字など）を \\uXXXX の形に可視化する。

    エスケープに使う記号 \\ 自体も \\\\ にする。こうしないと、最初から文字として
    「\\u001b」と書かれた偽装が、本物の制御文字を無害化した表示と見分けられない（#25）。
    """
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch.isprintable():
            out.append(ch)
        else:
            out.append("\\u{:04x}".format(ord(ch)))
    return "".join(out)


@pipeline.part("render")
def to_text(item):
    """parts を行番号つきの素の text に整え、写しの隣（<連番>.text.txt）に書き出す。"""
    parts = item.get("parts")
    if parts is None:
        return item  # 分解されていない項目は素通し

    name = visible(Path(item["source"]).name)
    lines = [f"## {name} の分解（{len(parts)} 部品）"]
    for p in parts:
        label = f"見出し{p['level']}" if p["type"] == "見出し" else p["type"]
        lines.append(f"L{p['line']:>4} {label}: {visible(p['text'])}")

    dropped = item.get("dropped")
    if dropped is not None:
        verdict = "一致" if item.get("reconciled") else "不一致あり"
        total = sum(d["chars"] for d in dropped)
        lines.append(f"照合: {verdict}。落としたもの {len(dropped)} 件・{total} 文字:")
        for d in dropped:
            place = "全体" if d["line"] == 0 else f"L{d['line']:>4} C{d['col']:>3}"
            text_ = d["text"] if len(d["text"]) <= 20 else d["text"][:20] + "…"  # 画面は頭だけ。量は chars が持つ
            shown = f" {visible(text_)}" if text_ else ""
            lines.append(f"{place} {d['type']}:{shown}（{d['chars']} 文字）")

    text = "\n".join(lines) + "\n"

    copy = Path(item["copy"])
    out_path = copy.parent / f"{copy.stem}.text.txt"
    with open(out_path, "x", encoding="utf-8") as f:  # 排他的に新規作成。上書きしない
        f.write(text)

    return {**item, "text": text, "text_file": str(out_path)}
