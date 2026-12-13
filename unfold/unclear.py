"""見分けられないもの（#13）: 見えてはいるが、見た目からは何者か分からないものを観察にする。

hidden（ネイティブ表示では見えないもの）の隣の係。読むのは写しだけで、実行も評価もしない。
「似ている」「怪しい」の判定はしない。事実だけを出し、どう受け取るかは使い手に任せる
（2026-12-06、K の決め）。言わないものは使い手の判断に乗らないので、言う側に倒す。拾うのは四つ:

- 読めないバイト: UTF-8 として読めなかったバイト列。分解ではどれも同じ置換文字（U+FFFD）に
  なり、元の値が見えなくなる。ここで元のバイトを 16 進で出す。連続は一件。量は、分解に出る
  置換文字の数
- 紛らわしい空白: 普通の空白（U+0020）に見える別の文字。全角空白（U+3000）も含めて全部。
  符号ごとに一件で、個数と最初の数か所の行を出す。一つずつを一件にしないのは埋もれを防ぐため:
  全角空白が何千個あっても、一個だけの NBSP が畳まれて消えない
- 文字種: 文書に出てくる字と数字を、文字種（ラテン、キリル、漢字…）ごとに数えた個数。
  少ない順に並べる。似た字形の表は持たない: 表に在る字だけを言うと、表に無い字は黙って通る。
  「この文書にキリル文字が 3 個ある」という事実なら、漏れが無い
- 文字種の混在: 一続きの字の中で、文字種が切り替わっている所（`pаypal` の а だけキリル、など）。
  漢字・かな・ハングルは、他の文字種と隣り合うのが普通なので、ここでは字の続きを切るものとして
  扱う（`Tシャツ` や `PRを` は数えない）

文字種は Unicode の文字の名前の頭の語で決める（`CYRILLIC SMALL LETTER A` → キリル）。
正当な使い方も数える（単位の `μm`、全角の英数、数式の文字）。

拾わないと分かっている穴（docs/progress.md にも書く）:
- 一語が丸ごと別の文字種で書かれた偽の語は、「文字種の混在」には出ない（「文字種」の個数と
  最初の行には出る。ただしその文字種が文書に多いと、最初の行しか分からない）
- 同じ文字種の中の似た字（l と I、O と 0、rn と m）
- 結合文字で見た目を変える書き方
"""

import collections
import re
import unicodedata
from pathlib import Path

from unfold import pipeline

REPLACEMENT = chr(0xFFFD)

# 普通の空白に見える別の文字の閉じた一覧（Unicode の空白の区分 Zs から U+0020 を除いた全部）。
# 幅の無い空白（U+200B など）は hidden の「見えない文字」が数える
SPACES = [chr(0xA0), chr(0x1680)] + [chr(c) for c in range(0x2000, 0x200B)] + [chr(0x202F), chr(0x205F), chr(0x3000)]

# 読めなかったバイトは、surrogateescape で読むと一バイトずつこの範囲の符号になる
_BAD = re.compile("[" + chr(0xDC80) + "-" + chr(0xDCFF) + "]+")

_ENDS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85" + chr(0x2028) + chr(0x2029))  # str.splitlines が行を切る文字

# 文字の名前の頭の語 → 欄に出す呼び名。表に無い語は、そのまま出す（黙って捨てない）
LABELS = {
    "LATIN": "ラテン",
    "CYRILLIC": "キリル",
    "GREEK": "ギリシャ",
    "ARMENIAN": "アルメニア",
    "HEBREW": "ヘブライ",
    "ARABIC": "アラビア",
    "CJK": "漢字",
    "HIRAGANA": "ひらがな",
    "KATAKANA": "カタカナ",
    "KATAKANA-HIRAGANA": "カタカナ",
    "HANGUL": "ハングル",
    "FULLWIDTH": "全角英数",
    "HALFWIDTH": "半角カナ",
    "MATHEMATICAL": "数学用英数",
    "DIGIT": "数字",
}
# 他の文字種と隣り合うのが普通の文字種。「文字種の混在」では、字の続きを切るものとして扱う
EAST_ASIAN = frozenset(["漢字", "ひらがな", "カタカナ", "ハングル", "半角カナ", "IDEOGRAPHIC", "BOPOMOFO", "KANGXI", "YI"])

# 「文字種の混在」を探すときの、文字種の記号（_mixed を参照）。空白より後ろの符号を順に使う
_SYMBOL_BASE = 0x100
_S = "[^ ]"  # 記号（空白以外）
# 語の頭（前が記号でない所）から: 同じ記号の続き、その次に別の記号、あとは語の終わりまで。
# 語の頭に限るのは、切り替わりの無い長い語の途中から何度も探し直させないため
_SWITCH = re.compile(rf"(?<!{_S})({_S})\1*(?!\1){_S}+")

RARE = 1000# この個数までの文字種は、最初に出てくる行を調べる
HEAD_BYTES = 16
HEAD_CODES = 4
HEAD_LINES = 3
HEAD_WORD = 40


def _label(ch):
    """字か数字なら文字種の呼び名、それ以外は None。"""
    if unicodedata.category(ch)[0] not in "LN":
        return None
    word = unicodedata.name(ch, "名前の無い文字").split(" ", 1)[0]
    return LABELS.get(word, word)


def _code(ch):
    return "U+{:04X}".format(ord(ch))


class _Lines:
    """文書の中の位置を行番号に直す。位置は前にしか進めない約束で、同じ所を二度読まない。"""

    def __init__(self, text):
        self.text, self.pos, self.line = text, 0, 1

    def at(self, pos):
        seg = self.text[self.pos : pos]
        if seg:
            n = len(seg.splitlines())
            self.line += n if seg[-1] in _ENDS else n - 1  # 区切りで終わっていなければ、最後の行は途中
            self.pos = pos
        return self.line


def _bad_bytes(raw, text):
    """読めないバイトの (記録の列, 畳む件数, 畳む文字数)。記録は (type, 抜粋, 行, 量)。"""
    if REPLACEMENT not in text:
        return [], 0, 0  # 読めない所があれば、必ず置換文字になっている
    escaped = raw.decode("utf-8", errors="surrogateescape")
    total = text.count(REPLACEMENT) - escaped.count(REPLACEMENT)  # 元から書いてあった置換文字は引く
    cap = pipeline.MAX_NOTES_PER_TYPE
    records, lines, kept_chars, rest = [], _Lines(escaped), 0, 0
    for m in _BAD.finditer(escaped):
        data = m.group().encode("utf-8", errors="surrogateescape")
        chars = len(data.decode("utf-8", errors="replace"))  # 分解に出る置換文字の数
        head = " ".join(f"{b:02X}" for b in data[:HEAD_BYTES]) + (" …" if len(data) > HEAD_BYTES else "")
        records.append(("読めないバイト", f"{head}（{len(data)} バイト）", lines.at(m.start()), chars))
        kept_chars += chars
        if len(records) >= cap:
            rest = _BAD.subn("", escaped[m.end() :])[1]
            break
    return records, rest, (total - kept_chars if rest else 0)


def _spaces(text, counts):
    """紛らわしい空白の記録の列。符号ごとに一件（個数と、最初の数か所の行）。"""
    found = []  # (位置, 文字)
    for ch in SPACES:
        pos = -1
        for _ in range(min(counts.get(ch, 0), HEAD_LINES)):
            pos = text.find(ch, pos + 1)
            found.append((pos, ch))
    lines, where = _Lines(text), collections.defaultdict(list)
    for pos, ch in sorted(found):
        where[ch].append(lines.at(pos))
    records = []
    for ch in SPACES:
        if ch in where:
            n = counts[ch]
            at = ", ".join(f"L{x}" for x in where[ch]) + (" ほか" if n > len(where[ch]) else "")
            records.append(("紛らわしい空白", f"{_code(ch)} {unicodedata.name(ch, '')} ×{n}（{at}）", where[ch][0], n))
    return sorted(records, key=lambda r: r[2])


def _scripts(text, counts):
    """(文字種の記録の列, {文字種: その字の集まり})。記録は少ない順。"""
    total, kinds = collections.Counter(), collections.defaultdict(list)
    for ch, n in counts.items():
        label = _label(ch)
        if label is not None:
            total[label] += n
            kinds[label].append(ch)

    # 少ない文字種は、最初に出てくる行を調べる（一度の走査で全部）
    rare = {ch: label for label, chars in kinds.items() if total[label] <= RARE for ch in chars}
    first = {}
    if rare:
        lines, wanted = _Lines(text), len({*rare.values()})
        for m in re.finditer("[" + "".join(map(re.escape, rare)) + "]", text):
            label = rare[m.group()]
            if label not in first:
                first[label] = lines.at(m.start())
                if len(first) == wanted:
                    break

    records = []
    for label in sorted(total, key=lambda k: (total[k], k)):
        chars = sorted(kinds[label], key=lambda c: (-counts[c], c))
        codes = " ".join(_code(c) for c in chars[:HEAD_CODES]) + (" …" if len(chars) > HEAD_CODES else "")
        where = f"、最初は L{first[label]}" if label in first else ""
        # 文書全体の話なので、場所の札（line）は付けない。最初の行は文面に書く
        records.append(("文字種", f"{label}: {len(chars)} 種（{codes}）{where}", None, total[label]))
    return records, kinds


def _mixed_head(word, labels):
    """文字種の混在の抜粋: 語と、その中の文字種ごとの個数。いちばん多い文字種の他は符号も出す。"""
    seen = collections.defaultdict(list)
    for ch in word:
        seen[labels[ch]].append(ch)
    order = sorted(seen, key=lambda k: -len(seen[k]))
    parts = [f"{order[0]} {len(seen[order[0]])}"]
    for label in order[1:]:
        codes = " ".join(_code(c) for c in seen[label][:HEAD_CODES]) + (" …" if len(seen[label]) > HEAD_CODES else "")
        parts.append(f"{label} {len(seen[label])}: {codes}")
    more = "…" if len(word) > HEAD_WORD else ""
    return f"{word[:HEAD_WORD]}{more}（{'・'.join(parts)}）"


def _mixed(text, counts, kinds):
    """文字種の混在の (記録の列, 畳む件数, 畳む文字数)。"""
    # 字（数字は除く）のうち、漢字・かな・ハングル以外。これが二種類以上無ければ、混在は起きない
    labels = {}
    for label, chars in kinds.items():
        if label not in EAST_ASIAN:
            labels.update((c, label) for c in chars if unicodedata.category(c)[0] == "L")
    order = sorted(set(labels.values()))
    if len(order) < 2:
        return [], 0, 0
    # 文書を「文字種の記号の列」に写す: 字は文字種ごとに一つの記号、それ以外は全部空白。位置は
    # 元の文書と一対一。文字種ごとの字の集まりを正規表現に並べて探すと、文字種が百を超える文書で
    # 枝を一つずつ試すことになり、何分もかかる（量の攻撃の口になる）。記号にしておけば、
    # 「同じ記号の続きの次に、別の記号が来る」を一つの形で探せる
    symbol = {label: chr(_SYMBOL_BASE + i) for i, label in enumerate(order)}
    table = {ord(c): symbol[labels[c]] if c in labels else " " for c in counts}
    shape = text.translate(table)

    cap = pipeline.MAX_NOTES_PER_TYPE
    records, lines = [], _Lines(text)
    for m in _SWITCH.finditer(shape):
        word = text[m.start() : m.end()]
        records.append(("文字種の混在", _mixed_head(word, labels), lines.at(m.start()), len(word)))
        if len(records) >= cap:
            rest = shape[m.end() :]
            stripped, count = _SWITCH.subn("", rest)
            return records, count, len(rest) - len(stripped)
    return records, 0, 0


def scan(raw):
    """写しのバイト列から、見分けられないものを数える。返すのは (記録の列, {type: (件数, 文字数)})。

    記録は種類ごとに枠の上限まで。上限を超えた分は記録にせず、数だけを返す。
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]  # 頭の BOM は外す（分解と同じ読み方。BOM は照合が数える）
    text = raw.decode("utf-8", errors="replace")
    counts = collections.Counter(text)

    bad, bad_count, bad_chars = _bad_bytes(raw, text)
    scripts, kinds = _scripts(text, counts)
    mixed, mixed_count, mixed_chars = _mixed(text, counts, kinds)
    records = bad + _spaces(text, counts) + mixed
    records.sort(key=lambda r: r[2])  # 場所の在るものは行の順
    records += scripts  # 文字種は文書全体の話。少ない順のまま後ろに置く
    return records, {"読めないバイト": (bad_count, bad_chars), "文字種の混在": (mixed_count, mixed_chars)}


@pipeline.part("unclear")
def observe(item):
    """写しを読み、見分けられないものを観察の注記にして返す。大きすぎる項目は読まない。"""
    if pipeline.has_note(item, "大きすぎる"):
        return item  # 写すだけで分解しない（v0.1 からの決めごと）
    records, extra = scan(Path(item["copy"]).read_bytes())
    item = pipeline.note_many(item, records)
    for type_, (count, chars) in extra.items():
        item = pipeline.note_folded(item, type_, count, chars)
    return item
