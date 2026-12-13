"""隠れた部位（#13）: ファイルの中に在るのに、ネイティブ表示には出ないものを観察にする。

「落としたものの一覧（黙って消さない）」と対になる決めごと「黙って隠させない」の係。
読むのは写しだけ。パターン照合だけで、実行も評価もしない。この道具は、混入や細工を見える
ようにして、使い手の注意を向けさせるためのもの。言わないものは使い手の判断に乗らないので、
言う側に倒す。

どの文書でも拾うもの:
- 見えない文字: 字形を持たない文字（表示順の制御、ゼロ幅、制御文字など）。連続は一件にまとめる
- 見えない文字の内訳: 上の注記が上限で畳まれたときだけ出す。文書全体を符号ごとに数え直し、
  個数と最初の数か所の行を言う（#66。同じ符号を並べて、後ろの別の符号の場所を埋もれさせない）
- 見えない行区切り: LF・CRLF 以外で行を切る文字（CR 単独、VT、FF、NEL、U+2028 など）。
  分解は行に切った後の中身しか見ないので、区切りそのものはここでしか拾えない

Markdown（.md）でだけ拾うもの。どれも、描画すると姿が変わるか消える書き方:
- コメント: HTML コメント。行をまたいでも一件。閉じていないコメントは、ブラウザと同じく
  文書の最後までを隠すものとして数える
- 文字参照: `&#8238;` `&#x6a;` `&zwj;` のような書き方。描画すると別の文字になる。見えない文字に
  なるものだけでなく全部拾う（`&#106;avascript:` のように、普通の字を参照で書いてパターン照合を
  すり抜ける使い方があるため）。抜粋は「書かれた形 → 描画したときの文字」。連続は一件にまとめる
- フロントマター: 文書の頭の `---`（または `+++`）で挟んだ部分。多くの表示系は本文に出さない
- 参照定義: `[名前]: 行き先` の行。描画すると消える（`[//]: # (…)` はコメント代わりの定番）
- 隠す指定: hidden 属性・style 属性・type=hidden を持つタグと、中身が画面に出ないタグ
  （details、template、style、title、head など）。style の中身は読まない: 白い文字、大きさ 0、
  画面の外へ追い出す、と隠し方は無数にあり、一覧で追うと必ず漏れる。style が在ることを言う
- タグの属性: それ以外の、属性を持つタグ。属性の値は画面に出ない文字の置き場になる

判定はしない（観察だけ）。絵文字の結合やペルシャ語の ZWNJ、`&amp;`、脚注のような正当な
使い方も数える。見逃すより数えすぎる側に倒す: コードブロックの中のコメントやタグは、
ネイティブでは文字として見えるが、それでも数える（ブロックの判定を入れると、判定のずれを
突いて隠せるため）。

拾わないと分かっている穴（docs/progress.md にも書く）:
- 閉じの `>` が無いまま文書が終わるタグ
- リンクの title（`[a](url "ここ")`）と画像の代替文（`![ここ](url)`）
- 隠すタグの「中身」の量（始まりのタグだけを言い、閉じまでは追わない）
- 紛らわしい空白、似た字形、UTF-8 として読めなかったバイト（別の部品で扱う）
"""

import collections
import functools
import html
import html.entities
import itertools
import re
import unicodedata
from pathlib import Path

from unfold import pipeline

# 字形を持たない文字の閉じた一覧。Unicode の分類（Cf など）で引かないのは、Cf にも字形の
# ある文字（アラビア数字の記号など）があり、Cf の外にも字形の無い文字（異体字セレクタ、
# ハングルの充填文字など）があるため。足すときはここに一行足す＝差分が見える
_INVISIBLE = re.compile(
    "["
    "\x00-\x08\x0e-\x1f\x7f-\x9f"  # 制御文字（タブと行区切りは除く。行区切りは別の種類で数える）
    "\u00ad"  # ソフトハイフン
    "\u034f"  # 結合文字の結合子
    "\u061c"  # アラビア文字マーク（表示順）
    "\u115f\u1160\u3164\uffa0"  # ハングルの充填文字
    "\u17b4\u17b5"  # クメールの見えない母音
    "\u180b-\u180f"  # モンゴルの字形選択子
    "\u200b-\u200f"  # ゼロ幅（空白・非接合・接合）と表示順マーク
    "\u202a-\u202e"  # 表示順の埋め込み・上書き
    "\u2060-\u206f"  # 語の結合子、見えない演算子、表示順の分離
    "\u2800"  # 点字の空白
    "\ufe00-\ufe0f"  # 異体字セレクタ
    "\ufeff"  # ゼロ幅の改行しない空白（頭以外の BOM）
    "\ufff9-\ufffb"  # 行間注記の制御
    "\U0001bca0-\U0001bca3"  # 速記の書式制御
    "\U0001d173-\U0001d17a"  # 楽譜の書式制御
    "\U000e0000-\U000e0fff"  # タグ文字と異体字セレクタ補助（文字を隠して運ぶのに使える）
    "]+"
)

# LF・CRLF 以外で str.splitlines() が行を切る文字。名前は端末に出すので ASCII のみ
_ODD_SEPARATORS = {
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

_SAME = re.compile(r"(.)\1*", re.DOTALL)  # 同じ文字の連続

HEAD_GROUPS = 4  # 見えない文字の抜粋は、頭の数種類まで。量は chars の札が持つ
HEAD_CHARS = 40  # コメントの抜粋は頭の数文字だけ
HEAD_REFS = 12  # 文字参照の抜粋は、連続の頭の数個まで
HEAD_LINES = 3  # 内訳の場所は、最初の数か所まで

# 見えない文字の内訳（#66）。見えない文字の注記が上限で畳まれたときだけ出す
BREAKDOWN = pipeline.BREAKDOWN_TYPES[0]
# 内訳は符号ごとに一件。ただし符号の多い範囲は、範囲で一件にまとめる: 符号ごとにすると、
# 内訳そのものが上限を超えて畳まれ、埋もれが一段深くなるだけになる（閉じた一覧の符号は
# 四千を超える）。まとめた後の件数が上限に収まることは試験が見張る。
# 制御文字は、分解の text の中でも可視化されて見える。タグ文字は、並びで文字を運ぶもの
_BLOCKS = (
    ("制御文字", ((0x00, 0x08), (0x0E, 0x1F), (0x7F, 0x9F))),
    ("タグ文字・異体字セレクタ補助", ((0xE0000, 0xE0FFF),)),
)

BASE_TYPES = ("見えない文字", "見えない行区切り", "コメント")  # _scan が数える種類
MD_TYPES = ("文字参照", "フロントマター", "参照定義", "隠す指定", "タグの属性")  # _scan_md が数える種類

_REPLACEMENT = chr(0xFFFD)

# 行を切る文字の全部（str.splitlines と同じ）。行の頭を、行に切らずに正規表現で見つけるのに使う
_ENDS = "".join(sorted({"\n", "\r"} | set(_ODD_SEPARATORS)))
_E = re.escape(_ENDS)
# 行の頭の `[名前]:` から行末まで。行の頭は「区切りの文字の次」として探す（当たりは区切りの
# 文字から始まる）。後ろ読みで行の頭を確かめる書き方は、全部の位置で後ろを見るので遅い。
# 文書の頭の一行だけは前に区切りが無いので、別に見る
_REFDEF_BODY = rf" {{0,3}}\[[^\]{_E}]+\]:[^{_E}]*"
_REFDEF = re.compile(rf"[{_E}]{_REFDEF_BODY}")
_REFDEF_FIRST = re.compile(_REFDEF_BODY)
_FRONT_OPEN = re.compile(rf"\A(---|\+\+\+)[ \t]*(?:\r\n|[{_E}])")
_FRONT_CLOSE = {
    "---": re.compile(rf"(?<=[{_E}])(?:---|\.\.\.)[ \t]*(?=[{_E}]|\Z)"),
    "+++": re.compile(rf"(?<=[{_E}])\+\+\+[ \t]*(?=[{_E}]|\Z)"),
}
_TAG = re.compile(r"<([A-Za-z][A-Za-z0-9-]*)(\s[^<>]*)?>")  # 始まりのタグ（名前, 属性の部分）
_HIDING_ATTR = re.compile(r"\s(?:hidden|style)(?=[\s=/]|$)|\stype\s*=\s*[\"']?hidden", re.IGNORECASE)
_BLANK_OR_SLASH = " \t\n\r\f\v/"
# 中身が画面に出ない（または畳まれて出る）タグの閉じた一覧。足すときはここに足す＝差分が見える
_UNSHOWN_TAGS = frozenset(
    ["details", "template", "style", "title", "head", "noscript", "datalist", "meta", "link", "base", "desc", "metadata", "defs"]
)


def _codes(run):
    """見えない文字の連続を「U+200B×3 U+202E」の形の抜粋にする（文字そのものは出さない）。"""
    out, end = [], 0
    for m in _SAME.finditer(run):
        if len(out) == HEAD_GROUPS:
            break
        n = m.end() - m.start()
        out.append("U+{:04X}".format(ord(m.group(1))) + (f"×{n}" if n > 1 else ""))
        end = m.end()
    return " ".join(out) + (" …" if end < len(run) else "")


def _comments(text):
    """HTML コメントの (位置, 終わり) を、位置の順に生む。

    終わりは `-->` か `--!>` の早い方。`<!-->` と `<!--->` は空のコメント。閉じが無ければ
    文書の最後まで（ブラウザはそこから先を全部隠す。当たりから外すと、いちばん大きく
    隠すものを落とす）。
    閉じの位置は覚えておき、まだ先に在るうちは探し直さない: 探し始めは前にしか進まない
    ので、同じ所を二度読まず、`<!--` を何万個並べられても二乗にならない（#40 と同じ罠）。
    """
    pos = 0
    closers = {"-->": -2, "--!>": -2}  # 次に在る位置。-2 = まだ探していない、-1 = もう無い
    while True:
        start = text.find("<!--", pos)
        if start < 0:
            return
        body = start + 4
        if text.startswith(">", body):
            end = body + 1
        elif text.startswith("->", body):
            end = body + 2
        else:
            end = len(text)
            for closer in closers:
                at = closers[closer]
                if at != -1 and at < body:
                    at = closers[closer] = text.find(closer, body)
                if at != -1:
                    end = min(end, at + len(closer))
        yield start, end
        if end >= len(text):
            return
        pos = end


def _split_ending(kept):
    """keepends=True で切った一行を (中身, 区切り) に分ける。"""
    if kept.endswith("\r\n"):
        return kept[:-2], "\r\n"
    if kept.endswith("\n"):
        return kept[:-1], "\n"
    if kept and kept[-1] in _ODD_SEPARATORS:
        return kept[:-1], kept[-1]
    return kept, ""


def _scan(text, is_md):
    """隠れた部位を数える。返すのは (記録の列, 上限を超えた分の数)。

    記録は (type, 抜粋, 行, 量) で、種類ごとに枠の上限まで。上限を超えた分は記録にせず、
    {type: [件数, 文字数]} に数だけ貯める: 何百万件もの当たりを一件ずつ注記の係に渡すと、
    それだけで時間切れになる（量の攻撃）。全量（記録＋超えた分）は必ず合う。
    行番号は分解（unfold）と同じ数え方（str.splitlines）。コメントは始まりの行に付ける。
    """
    cap = pipeline.MAX_NOTES_PER_TYPE
    records = []
    kept = dict.fromkeys(BASE_TYPES, 0)
    extra = {t: [0, 0] for t in BASE_TYPES}

    def add(type_, lineno, chars, head):
        if kept[type_] < cap:
            kept[type_] += 1
            records.append((type_, head(), lineno, chars))
        else:
            extra[type_][0] += 1
            extra[type_][1] += chars

    comments = _comments(text) if is_md else iter(())
    nxt = next(comments, None)
    offset = 0
    for lineno, line in enumerate(text.splitlines(keepends=True), start=1):
        body, sep = _split_ending(line)
        pos = 0
        if kept["見えない文字"] < cap:
            for m in _INVISIBLE.finditer(body):
                add("見えない文字", lineno, m.end() - m.start(), lambda: _codes(m.group()))
                pos = m.end()
                if kept["見えない文字"] >= cap:
                    break
            else:
                pos = len(body)
        if pos < len(body):
            # 枠を使い切った後は、残りを一度に数える（件数 = 連続の数、文字数 = 消えた長さ）
            rest = body[pos:]
            stripped, runs = _INVISIBLE.subn("", rest)
            extra["見えない文字"][0] += runs
            extra["見えない文字"][1] += len(rest) - len(stripped)
        if sep in _ODD_SEPARATORS:
            add("見えない行区切り", lineno, len(sep), lambda: _ODD_SEPARATORS[sep])
        offset += len(line)
        while nxt is not None and nxt[0] < offset:
            start, end = nxt
            add("コメント", lineno, end - start, lambda: text[start : min(end, start + HEAD_CHARS)])
            nxt = next(comments, None)
            if kept["コメント"] >= cap and nxt is not None:
                # 枠を使い切った後は行と突き合わせない（行番号は要らない）。残りを一気に数える
                count, chars = 1, nxt[1] - nxt[0]
                for start, end in comments:
                    count += 1
                    chars += end - start
                extra["コメント"][0] += count
                extra["コメント"][1] += chars
                nxt = None
    return records, extra


def _code(ch):
    return "U+{:04X}".format(ord(ch))


def _block_of(ch):
    """その文字が入る範囲（_BLOCKS）の番号。どれにも入らなければ None。"""
    code = ord(ch)
    for i, (_, spans) in enumerate(_BLOCKS):
        if any(a <= code <= b for a, b in spans):
            return i
    return None


def _breakdown(text):
    """見えない文字の内訳の記録の列: 符号ごとに一件（個数と、最初の数か所の行）。

    見えない文字の注記は連続ごとに一件で、種類の枠は一つ。同じ符号を上限まで並べると、
    その後ろに在る別の符号は、何の符号か・どこかが畳まれて数だけになる（#66）。畳まれた
    ときに、文書全体を符号ごとに数え直して出す。個数の合計は、見えない文字の全量
    （注記＋畳んだ分）と必ず合う。
    符号の多い範囲（_BLOCKS）は範囲で一件。中の符号は、少ない順に頭の数種類まで。
    """
    counts = collections.Counter("".join(_INVISIBLE.findall(text)))
    for ch in _ENDS:
        counts.pop(ch, None)  # 行を切る文字は「見えない行区切り」が数える
    groups = collections.defaultdict(list)  # 符号（単独）か範囲の番号 → [(文字, 個数)]
    for ch, n in counts.items():
        block = _block_of(ch)
        groups[ch if block is None else block].append((ch, n))

    found = []  # (位置, キー)。キーごとに最初の数か所
    for key, members in groups.items():
        total = sum(n for _, n in members)
        pattern = re.compile("[" + "".join(re.escape(ch) for ch, _ in members) + "]")
        for m in itertools.islice(pattern.finditer(text), min(total, HEAD_LINES)):
            found.append((m.start(), key))
    lines, where = _Lines(text), collections.defaultdict(list)
    for pos, key in sorted(found, key=lambda f: f[0]):
        where[key].append(lines.at(pos))

    records = []
    for key, members in groups.items():
        total = sum(n for _, n in members)
        at = ", ".join(f"L{x}" for x in where[key]) + (" ほか" if total > len(where[key]) else "")
        if isinstance(key, str):
            name = unicodedata.name(key, "")
            what = _code(key) + (f" {name}" if name else "")
        else:
            label, spans = _BLOCKS[key]
            span = "・".join(f"U+{a:04X}–U+{b:04X}" for a, b in spans)
            rare = sorted(members, key=lambda m: (m[1], m[0]))  # 少ない順（埋もれやすい方を先に）
            kinds = " ".join(_code(ch) + (f"×{n}" if n > 1 else "") for ch, n in rare[:HEAD_GROUPS])
            more = " …" if len(rare) > HEAD_GROUPS else ""
            what = f"{label}（{span}）{len(members)} 種類: {kinds}{more}"
        records.append((BREAKDOWN, f"{what} ×{total}（{at}）", where[key][0], total))
    return sorted(records, key=lambda r: (r[2], r[1]))


def _shown(decoded):
    """描画したときの文字を、見える形にする。

    字形の無い文字と空白の仲間は符号の名前で出す。置換文字（範囲外の数値の参照がなるもの）も、
    分解で出る置換文字と紛れないよう符号の名前で出す。
    """
    out, word = [], ""
    for ch in decoded[:HEAD_CHARS]:
        if ch.isprintable() and ch != _REPLACEMENT and not _INVISIBLE.fullmatch(ch):
            word += ch
            continue
        if word:
            out.append(word)
            word = ""
        out.append("U+{:04X}".format(ord(ch)))
    if word:
        out.append(word)
    return " ".join(out) + (" …" if len(decoded) > HEAD_CHARS else "")


def _name_pattern(names):
    """名前の一覧を、一文字ずつ枝分かれする正規表現（トライ木の形）にする。

    名前を `a|b|c…` と二千個並べると、正規表現は頭から順に全部を試す。枝分かれの形なら、
    一文字ごとに行き先が一つに決まる。在る名前のうち、いちばん長く合うものに合う
    （`&notin;` は `notin;`、`&notit;` は `not` まで）。
    """
    root = {}
    for name in names:
        node = root
        for ch in name:
            node = node.setdefault(ch, {})
        node[""] = True  # ここまでで一つの名前

    def build(node):
        branches = [re.escape(ch) + build(child) for ch, child in sorted(node.items()) if ch]
        if not branches:
            return ""
        return "(?:" + "|".join(branches) + ")" + ("?" if "" in node else "")

    return build(root)


@functools.cache
def _ref_patterns():
    """(文字参照一つ, 文字参照の連続) の正規表現。初めて .md を見るときに一度だけ組む。

    何が文字参照かは HTML の決まり（html.unescape と同じ）: 数値は必ず何かの文字になる
    （範囲外は置換文字）。名前は表に在るものだけ（`AT&T` の `&T` は参照ではない）。`;` が
    無くても通じる古い名前（`&copy`）は、後ろに字が続いていても頭の一致で通じる。
    表は html.entities.html5。html.unescape と同じ答えになることは試験で突き合わせる。
    一件ずつ Python で確かめないのは、`&a` を何百万個も並べられたときに時間切れになるため。
    """
    # 頭を `&` の一文字にしておくと、正規表現は `&` の在る所だけを試す（`&` の無い文書を素通りできる）。
    # 次の一文字を先に確かめるのは、`&&&…` で名前の枝を一つずつ試させないため
    one = r"&(?=[#A-Za-z])(?:#[0-9]+;?|#[xX][0-9a-fA-F]+;?|" + _name_pattern(html.entities.html5) + ")"
    return re.compile(one), re.compile(f"{one}(?:{one})*")


class _Lines:
    """文書の中の位置を行番号に直す。位置は前にしか進めない約束で、同じ所を二度読まない。

    行の数え方は分解（unfold）と同じ str.splitlines。行に切った一覧を持たないのは、何百万行の
    文書でそれだけで時間を食うため。
    """

    def __init__(self, text):
        self.text, self.pos, self.line = text, 0, 1

    def at(self, pos):
        seg = self.text[self.pos : pos]
        if seg:
            n = len(seg.splitlines())
            self.line += n if seg[-1] in _ENDS else n - 1  # 区切りで終わっていなければ、最後の行は途中
            self.pos = pos
        return self.line


def _ref_head(run):
    """文字参照の抜粋: 「書かれた形 → 描画したときの文字」。連続は頭の数個まで。"""
    one, _ = _ref_patterns()
    written = "".join(m.group() for m in itertools.islice(one.finditer(run), HEAD_REFS))
    more = "…" if len(written) < len(run) else ""
    # 文字にならない参照（`&#1;` など、決まりで捨てられる符号）も在る。空のまま出さない
    return f"{written}{more} → {_shown(html.unescape(written)) or '（文字にならない）'}"


def _count_rest(pattern, rest):
    """枠を使い切った後の残りを、一度に数える: (件数, 文字数)。"""
    stripped, count = pattern.subn("", rest)
    return count, len(rest) - len(stripped)


def _scan_md(text):
    """Markdown でだけ拾う隠れた部位を数える。返す形と上限の扱いは _scan と同じ。"""
    cap = pipeline.MAX_NOTES_PER_TYPE
    records = []
    kept = dict.fromkeys(MD_TYPES, 0)
    extra = {t: [0, 0] for t in MD_TYPES}

    def add(type_, lines, pos, chars, head):
        # pos は文書の中の位置。行番号に直すのは、記録にするものだけ
        if kept[type_] < cap:
            kept[type_] += 1
            records.append((type_, head(), lines.at(pos), chars))
        else:
            extra[type_][0] += 1
            extra[type_][1] += chars

    opened = _FRONT_OPEN.match(text)
    if opened:
        closed = _FRONT_CLOSE[opened.group(1)].search(text, opened.end() - 1)
        if closed:
            # 閉じが在るときだけ。無ければ表示系は本文として出す（隠れない）
            end = closed.end()
            add("フロントマター", _Lines(text), 0, end, lambda: text[: min(end, HEAD_CHARS)])

    lines = _Lines(text)
    first = _REFDEF_FIRST.match(text)
    if first:
        add("参照定義", lines, 0, first.end(), lambda: first.group()[:HEAD_CHARS])
    for m in _REFDEF.finditer(text):
        # 当たりは行の頭の一つ前（区切りの文字）から始まる。区切りは数えない
        add("参照定義", lines, m.start() + 1, m.end() - m.start() - 1, lambda: m.group()[1 : 1 + HEAD_CHARS])
        if kept["参照定義"] >= cap:
            # 残りは行末（区切りか文書の終わり）から始まるので、切り出しても行の頭の判定は変わらない
            count, chars = _count_rest(_REFDEF, text[m.end() :])
            extra["参照定義"][0] += count
            extra["参照定義"][1] += chars - count  # 当たりごとに区切りの 1 文字を引く
            break

    lines = _Lines(text)
    unshown, hiding = _UNSHOWN_TAGS, _HIDING_ATTR.search
    for m in _TAG.finditer(text):
        name, attrs = m.group(1, 2)
        if attrs is None:
            if name.lower() not in unshown:
                continue  # 属性の無い普通のタグ（<b> など）は、隠す場所を持たない
            type_ = "隠す指定"
        elif hiding(attrs) or name.lower() in unshown:
            type_ = "隠す指定"
        elif attrs.strip(_BLANK_OR_SLASH):
            type_ = "タグの属性"
        else:
            continue  # <br /> のように、空白と / だけ
        if kept[type_] < cap:
            add(type_, lines, m.start(), m.end() - m.start(), lambda: m.group()[:HEAD_CHARS])
        else:
            # 枠を使い切った後は数えるだけ。タグは種類の見分けが要るので、一度には数えられない
            tally = extra[type_]
            tally[0] += 1
            tally[1] += m.end() - m.start()

    lines = _Lines(text)
    _, runs = _ref_patterns()
    for m in runs.finditer(text):
        add("文字参照", lines, m.start(), m.end() - m.start(), lambda: _ref_head(m.group()))
        if kept["文字参照"] >= cap:
            count, chars = _count_rest(runs, text[m.end() :])
            extra["文字参照"][0] += count
            extra["文字参照"][1] += chars
            break

    return records, extra


@pipeline.part("hidden")
def observe(item):
    """写しを読み、隠れた部位を観察の注記にして返す。大きすぎる項目は読まない。"""
    if pipeline.has_note(item, "大きすぎる"):
        return item  # 写すだけで分解しない（v0.1 からの決めごと）

    raw = Path(item["copy"]).read_bytes()
    # 分解（unfold）と同じ読み方: 直せない所は置換文字、頭の BOM は外す（BOM は照合が数える）
    text = raw.decode("utf-8-sig", errors="replace")
    is_md = Path(item["source"]).suffix.lower() == ".md"
    records, extra = _scan(text, is_md)
    if is_md:
        more, extra_md = _scan_md(text)
        extra.update(extra_md)
        records = sorted(records + more, key=lambda r: r[2])  # 種類をまたいで行の順に並べる
    item = pipeline.note_many(item, records)
    for type_, (count, chars) in extra.items():
        item = pipeline.note_folded(item, type_, count, chars)
    if extra["見えない文字"][0]:
        # 畳まれた分の「何の符号が・どこに」を、符号ごとの内訳で残す（#66）。
        # 畳まれていなければ、全部の場所が注記に出ているので要らない
        item = pipeline.note_many(item, _breakdown(text))
    return item
