"""表示: 分解結果を素の text に整え、写しの隣に書き出す。形は落として文字だけ。

出力も信じない（DESIGN.md「簡易な隔離」）: 入力由来の文字を出すときは、
表示できない文字（制御文字など）を必ず可視化してから出す。
"""

import os
import re
from pathlib import Path

from unfold import pipeline

# 端末の装飾（#7 段階 1）に使うエスケープはこの表にあるものだけ。入力からは作らない
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_RED = "\x1b[31m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"
_MAGENTA = "\x1b[35m"
_BOLD_RED = "\x1b[1;31m"
_RESET = "\x1b[0m"

_LABEL_STYLES = {"スクリプト": _RED, "埋め込み": _RED, "外部参照": _YELLOW, "リンク": _CYAN}
_LABEL_STYLES.update({t: _MAGENTA for t in pipeline.HIDDEN_TYPES + pipeline.BREAKDOWN_TYPES})  # 隠れた部位（#13）は紫
_LABEL_STYLES.update({t: _YELLOW for t in pipeline.UNCLEAR_TYPES})  # 見分けられないもの（#13）は黄

# render が書く一件一行の形: 場所（L 行 [C 桁]／全体）、種類、中身
_ROW = re.compile(r"(L *\d+(?: C *\d+)?|全体) ([^:\s]+):(.*)", re.DOTALL)


def visible(s):
    """表示できない文字（制御文字など）を \\uXXXX の形に可視化する。

    エスケープに使う記号 \\ 自体も \\\\ にする。こうしないと、最初から文字として
    「\\u001b」と書かれた偽装が、本物の制御文字を無害化した表示と見分けられない（#25）。
    """
    if s.isprintable() and "\\" not in s:
        # 変える所が無い文字列はそのまま返す。判定は組み込みが一気にやるので、一文字ずつ
        # 回すより桁違いに軽い（9.6MB の一行で 0.8 秒 → 0.01 秒）
        return s
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch.isprintable():
            out.append(ch)
        else:
            out.append("\\u{:04x}".format(ord(ch)))
    return "".join(out)


def defuse(text):
    """組み上がった text を、画面に出す直前に親の手で無害にする（#35）。行の切れ目（LF）だけ通す。

    text は子プロセスが組んだもので、可視化も子がしている。子の報告は信じないので、出口で
    もう一度見る: 表示できない文字が残っていたら \\uXXXX にする。普通は変える所が無い。
    visible() と違い、記号 \\ は触らない（子が可視化した結果を二重に変えないため）。
    """
    if text.replace("\n", "").isprintable():
        return text
    return "".join(ch if ch == "\n" or ch.isprintable() else "\\u{:04x}".format(ord(ch)) for ch in text)


def _paint(style, s):
    return f"{style}{s}{_RESET}" if s else s


def decorate(text):
    """to_text の素の text を、端末向けに装飾して返す（#7 段階 1）。画面に出すとき専用。

    見出しを太字、行番号を薄く、動いたはずのものを種類ごとの色で描く。文字は足しも
    引きもしない: 装飾を取り除けば元の text に戻る。
    エスケープはここで生成する固定のものだけ。受け取った text に表示できない文字が
    残っていたら（子の報告も信じない）、色を付ける前に \\uXXXX にして潰すので、
    端末に届くエスケープは必ずこちらが書いたものになる。
    どの行が何者かは行頭の書き出し（render が書く固定の形）だけで決める。入力由来の
    文字は行の途中にしか現れないので、中身が見出しや欄のふりをしても装飾は奪えない。
    """
    out = []
    in_parts = True  # 部品の並びの中か（照合の欄から先は False）
    for line in text.split("\n"):
        if not line.isprintable():  # 普通は可視化済みで、変える所が無い（その判定は組み込みが一気にやる）
            line = "".join(ch if ch.isprintable() else "\\u{:04x}".format(ord(ch)) for ch in line)
        m = _ROW.fullmatch(line)
        if m:
            place, label, body = m.groups()
            if in_parts and label.startswith("見出し"):
                body = _paint(_BOLD, body)
            elif not in_parts and label in _LABEL_STYLES:
                label = _paint(_LABEL_STYLES[label], label)
            elif not in_parts and label == "不一致":
                label = _paint(_RED, label)
            out.append(f"{_paint(_DIM, place)} {label}:{body}")
        elif line.startswith("## "):
            out.append(_paint(_BOLD, line))
        elif line.startswith(("照合: ", "この文書をネイティブで開いたら", "ネイティブ表示では見えないもの: ")):
            in_parts = False
            out.append(_paint(_BOLD_RED if line.startswith("照合: 不一致あり") else _BOLD, line))
        else:
            out.append(line)
    return "\n".join(out)


def wants_color(mode, stream):
    """装飾して出すか。always／never はそのまま。auto は端末に出すときだけで、NO_COLOR があれば出さない。"""
    if mode == "always":
        return True
    if mode == "never":
        return False
    return stream.isatty() and "NO_COLOR" not in os.environ


def dropped_lines(item):
    """照合の欄を、可視化済みの行の列（見出し行＋一件一行）で返す。照合していなければ空。"""
    dropped = item.get("dropped")
    if dropped is None:
        return []
    verdict = "一致" if item.get("reconciled") else "不一致あり"
    total = sum(d["chars"] for d in dropped)
    lines = [f"照合: {verdict}。落としたもの {len(dropped)} 件・{total} 文字:"]
    for d in dropped:
        place = "全体" if d["line"] == 0 else f"L{d['line']:>4} C{d['col']:>3}"
        text_ = d["text"] if len(d["text"]) <= 20 else d["text"][:20] + "…"  # 画面は頭だけ。量は chars が持つ
        shown = f" {visible(text_)}" if text_ else ""
        lines.append(f"{place} {d['type']}:{shown}（{d['chars']} 文字）")
    return lines


def active_lines(item):
    """動くはずだったもの（#12）の欄を、可視化済みの行の列（見出し行＋一件一行）で返す。

    活性系の観察注記を集める。無くても欄は出す（黙って消さない）。
    """
    acts = [n for n in item.get("notes", []) if n["type"] in pipeline.ACTIVE_TYPES]
    folded = pipeline.folded(item, pipeline.ACTIVE_TYPES)  # この欄の種類のぶんだけ。他の観察の畳みは数えない
    if not (acts or folded):
        return ["この文書をネイティブで開いたら動いたはずのもの: なし（パターン照合の範囲で）"]
    total = sum(n.get("chars", len(n["text"])) for n in acts)
    lines = [f"この文書をネイティブで開いたら動いたはずのもの: {len(acts)} 件・{total} 文字"]
    for n in acts:
        chars_ = n.get("chars", len(n["text"]))
        head = visible(n["text"]) + ("…" if chars_ > len(n["text"]) else "")  # 画面は頭だけ。量は chars が持つ
        lines.append(f"L{n.get('line', 0):>4} {n['type']}: {head}（{chars_} 文字）")
    if folded:
        lines.append(f"ほか {folded['count']} 件（計 {folded['chars']} 文字）")
    return lines


_HEAD_ONLY = ("コメント", "フロントマター", "参照定義", "隠す指定", "タグの属性")


def hidden_lines(item):
    """ネイティブ表示では見えないもの（#13）の欄を、可視化済みの行の列（見出し行＋一件一行）で返す。

    隠れた部位の観察注記を集める。無くても欄は出す（黙って消さない）。
    件数と文字数は、畳まれた分も合わせた全量を見出しに出す。
    """
    hids = [n for n in item.get("notes", []) if n["type"] in pipeline.HIDDEN_TYPES]
    folded = pipeline.folded(item, pipeline.HIDDEN_TYPES)
    if not (hids or folded):
        return ["ネイティブ表示では見えないもの: なし（パターン照合の範囲で）"]
    count = len(hids) + (folded["count"] if folded else 0)
    total = sum(n.get("chars", len(n["text"])) for n in hids) + (folded["chars"] if folded else 0)
    lines = [f"ネイティブ表示では見えないもの: {count} 件・{total} 文字"]
    for n in hids:
        chars_ = n.get("chars", len(n["text"]))
        # 写しの文字をそのまま抜粋する種類は頭だけ（量は chars が持つ）。見えない文字・行区切り・
        # 文字参照の抜粋は hidden が組み立てた形で、それ自体が全部
        more = "…" if n["type"] in _HEAD_ONLY and chars_ > len(n["text"]) else ""
        lines.append(f"L{n.get('line', 0):>4} {n['type']}: {visible(n['text'])}{more}（{chars_} 文字）")
    for type_ in pipeline.HIDDEN_TYPES:
        f = pipeline.folded(item, (type_,))
        if f:
            lines.append(f"ほか {type_} {f['count']} 件（計 {f['chars']} 文字）")
    # 内訳（#66）: 畳んだ分も含めた文書全体を、符号ごとの個数と最初の数か所の行で言い直す。
    # 上と同じ文字の数え直しなので、見出しの件数・文字数には足していない
    for n in item.get("notes", []):
        if n["type"] in pipeline.BREAKDOWN_TYPES:
            lines.append(f"L{n.get('line', 0):>4} {n['type']}: {visible(n['text'])}")
    return lines


def unclear_lines(item):
    """見た目では見分けられないもの（#13）の欄を、可視化済みの行の列（見出し行＋一件一行）で返す。

    読めないバイト・紛らわしい空白・文字種の観察注記を集める。無くても欄は出す（黙って消さない）。
    量の単位が種類で違う（置換文字の数、空白の個数、語の長さ、字の個数）ので、見出しは件数だけ。
    場所を持たない注記（文書全体の文字種）は「全体」と出す。
    """
    found = [n for n in item.get("notes", []) if n["type"] in pipeline.UNCLEAR_TYPES]
    folded = pipeline.folded(item, pipeline.UNCLEAR_TYPES)
    if not (found or folded):
        return ["見た目では見分けられないもの: なし（パターン照合の範囲で）"]
    lines = [f"見た目では見分けられないもの: {len(found) + (folded['count'] if folded else 0)} 件"]
    for n in found:
        place = f"L{n['line']:>4}" if "line" in n else "全体"
        lines.append(f"{place} {n['type']}: {visible(n['text'])}（{n.get('chars', len(n['text']))} 文字）")
    for type_ in pipeline.UNCLEAR_TYPES:
        f = pipeline.folded(item, (type_,))
        if f:
            lines.append(f"ほか {type_} {f['count']} 件（計 {f['chars']} 文字）")
    return lines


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
    lines += dropped_lines(item)
    lines += active_lines(item)
    lines += hidden_lines(item)
    lines += unclear_lines(item)

    text ="\n".join(lines) + "\n"

    copy = Path(item["copy"])
    out_path = copy.parent / f"{copy.stem}.text.txt"
    with open(out_path, "x", encoding="utf-8") as f:  # 排他的に新規作成。上書きしない
        f.write(text)

    return {**item, "text": text, "text_file": str(out_path)}
