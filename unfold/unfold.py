"""文書の分解: .md / .txt を節（見出し）と文に切り、元の行番号つきの部品にする。

detect が「文書」と言った項目だけが枠経由でここに来る。読むのは写しだけ。
分解は捨てる作業ではなく、全部に札を付けて並べ直す作業（DESIGN.md「分解の決めごと」）。

部品の札:
- type:  見出し／文
- level: 見出しの深さ（見出しのみ）
- line:  元の行番号（1 始まり）
- text:  素の文字
- chars: 文字数

あわせて、ネイティブで開いたら動いたはずの仕組み（script、埋め込み、外部参照、リンク）を
パターン照合だけで拾い、観察の注記にする（#12。実行も評価もしない）。
"""

import re
from pathlib import Path

from unfold import pipeline

SENTENCE_ENDS = "。．！？!?"


def _by_regex(pattern):
    """正規表現ひとつを、当たりの (位置, 終わり) を開始位置順に生む探し手にする。"""

    def find(line):
        for m in pattern.finditer(line):
            yield m.span()

    return find


def _md_link(opener):
    r"""Markdown のリンク／画像の探し手。opener は書き出し（リンクは `[`、画像は `![`）。

    正規表現 `\[[^\]]*\]\([^)]*\)` と同じ当たりを、同じ順で返す。正規表現のままだと、
    閉じ括弧の無い長い一行で「行末まで読んで、無いと知って戻る」を `[` の数だけ
    繰り返して二乗になる（#40）。ここでは同じ所を二度読まない:
    - 書き出しの後の最初の `]` を探す。無ければ、その先のどの書き出しにも無いので終わる
    - `]` の直後が `(` でなければ、その `]` より手前の書き出しは全部同じ `]` に当たって
      外れるので、`]` の先まで飛ばす
    - `(` の後の最初の `)` を探す。無ければ、その先にも無いので終わる
    長さの上限は付けない: `![図](data:...)` のような長い埋め込みを黙って落とさないため。
    """

    def find(line):
        pos = 0
        while True:
            start = line.find(opener, pos)
            if start < 0:
                return
            text_end = line.find("]", start + len(opener))
            if text_end < 0:
                return
            if not line.startswith("(", text_end + 1):
                pos = text_end + 1
                continue
            close = line.find(")", text_end + 2)
            if close < 0:
                return
            yield start, close + 1
            pos = close + 1

    return find


# 活性のパターン。危険な順に並べ、先に当たった範囲と重なる後続の当たりは数えない
# （例: リンクの中の javascript: はスクリプト 1 件であって、リンクとの 2 件ではない）
#
# 二つ目の欄は「目印」: その探し手が当たるなら必ず行の中に在る文字（大文字小文字の別が無い
# 記号だけ）。目印の無い行では探し手を呼ばない。当たりは一つも変わらず、行が何百万もある
# 文書で、行ごとに 8 本ぜんぶを走らせる手間だけが消える（#59。140 万行で 6.2 秒 → 1 秒未満）
ACTIVE_PATTERNS = [
    ("スクリプト", "<", _by_regex(re.compile(r"<script\b[^>]*", re.IGNORECASE))),
    ("スクリプト", ":", _by_regex(re.compile(r"javascript:[^\s)\"']*", re.IGNORECASE))),
    ("埋め込み", "<", _by_regex(re.compile(r"<(?:iframe|object|embed)\b[^>]*", re.IGNORECASE))),
    ("外部参照", "![", _md_link("![")),
    ("外部参照", "<", _by_regex(re.compile(r"<img\b[^>]*", re.IGNORECASE))),
    ("リンク", "[", _md_link("[")),
    ("リンク", "<", _by_regex(re.compile(r"<a\b[^>]*", re.IGNORECASE))),
    ("リンク", "://", _by_regex(re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE))),
]

HEAD_CHARS = 40  # 抜粋は頭の数文字だけ。量は chars の札が持つ


def _actives(line, patterns=ACTIVE_PATTERNS):
    """一行から活性の当たりを (type, 位置, 長さ, 抜粋) で返す。重なりは危険な側だけ数える。

    選ばれた区間は互いに素で開始位置順に保ち、各パターンの当たり（finditer も開始位置順）
    とは同じ向きに歩いて突き合わせる。当たりごとに全区間を見直す形（二乗）にはしない:
    リンクを何万個も並べた一行で時間切れになる（レビュー指摘 F1）。
    patterns は ACTIVE_PATTERNS か、その順を保った一部（文書のどこにも目印が無いものを
    先に外した列）。
    """
    selected = []  # (位置, 終わり, type, 抜粋)。開始位置順・互いに素
    for type_, mark, find in patterns:
        if mark not in line:
            continue
        picked = []
        i = 0
        for s, e in find(line):
            while i < len(selected) and selected[i][1] <= s:
                i += 1
            if i < len(selected) and selected[i][0] < e:
                continue  # 先に選ばれた（より危険な）当たりと重なる
            picked.append((s, e, type_, line[s : min(e, s + HEAD_CHARS)]))
        if picked:
            selected = sorted(selected + picked)
    return [(type_, s, e - s, head) for s, e, type_, head in selected]


def _active_records(text):
    """全行の活性を (type, 抜粋, 行, 量) の順に生む。note_many に渡す生成器。"""
    live = [p for p in ACTIVE_PATTERNS if p[1] in text]  # 文書のどこにも目印が無い探し手は、最初に外す
    if not live:
        return
    for lineno, line in enumerate(text.splitlines(), start=1):
        for type_, _, length, head in _actives(line, live):
            yield (type_, head, lineno, length)


# 文ひとつ: 終わり記号までの一続き（記号を含む）。または、終わり記号の無い行末の残り
_SENTENCE = re.compile("[^{0}]*[{0}]|[^{0}]+".format(re.escape(SENTENCE_ENDS)))


def _sentences(line):
    """一行を文に切る。終わり記号は文に含める。

    一文字ずつ足していく元の書き方（tests/test_unfold.py に仕様として残してある）と同じ
    結果を、正規表現ひとつで出す（#59。切れ目の無い 960 万文字の一行で 3.9 秒 → 0.1 秒未満）。
    終わり記号で終わる一続きは前後の空白を落として必ず文になり、行末の残りは空白だけなら
    文にしない。
    """
    return [s for s in (m.strip() for m in _SENTENCE.findall(line)) if s]


@pipeline.part("unfold")
def parse(item):
    """写しを読んで部品（parts の札）に分解する。大きすぎる項目は分解しない。"""
    if pipeline.has_note(item, "大きすぎる"):
        return item  # 写すだけで分解しない（v0.1 からの決めごと）

    raw = Path(item["copy"]).read_bytes()
    # バイト列で開き、直せない所は置換文字。utf-8-sig で頭の BOM は外す（Windows の UTF-8 に多い）
    text = raw.decode("utf-8-sig", errors="replace")
    is_md = Path(item["source"]).suffix.lower() == ".md"

    item = pipeline.note_many(item, _active_records(text))

    parts = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if is_md and stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            heading = stripped[level:].strip()
            parts.append(
                {"type": "見出し", "level": level, "line": lineno, "text": heading, "chars": len(heading)}
            )
            continue
        for sentence in _sentences(stripped):
            parts.append({"type": "文", "line": lineno, "text": sentence, "chars": len(sentence)})

    return {**item, "parts": parts}
