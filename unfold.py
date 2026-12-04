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

import pipeline

SENTENCE_ENDS = "。．！？!?"

# 活性のパターン。危険な順に並べ、先に当たった範囲と重なる後続の当たりは数えない
# （例: リンクの中の javascript: はスクリプト 1 件であって、リンクとの 2 件ではない）
ACTIVE_PATTERNS = [
    ("スクリプト", re.compile(r"<script\b[^>]*", re.IGNORECASE)),
    ("スクリプト", re.compile(r"javascript:[^\s)\"']*", re.IGNORECASE)),
    ("埋め込み", re.compile(r"<(?:iframe|object|embed)\b[^>]*", re.IGNORECASE)),
    ("外部参照", re.compile(r"!\[[^\]]*\]\([^)]*\)")),
    ("外部参照", re.compile(r"<img\b[^>]*", re.IGNORECASE)),
    ("リンク", re.compile(r"\[[^\]]*\]\([^)]*\)")),
    ("リンク", re.compile(r"<a\b[^>]*", re.IGNORECASE)),
    ("リンク", re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)),
]

HEAD_CHARS = 40  # 抜粋は頭の数文字だけ。量は chars の札が持つ


def _actives(line):
    """一行から活性の当たりを (type, 位置, 長さ, 抜粋) で返す。重なりは危険な側だけ数える。"""
    claimed = []
    out = []
    for type_, pattern in ACTIVE_PATTERNS:
        for m in pattern.finditer(line):
            s, e = m.span()
            if any(s < ce and cs < e for cs, ce in claimed):
                continue
            claimed.append((s, e))
            out.append((type_, s, e - s, m.group(0)[:HEAD_CHARS]))
    out.sort(key=lambda a: a[1])  # 表示は出現順
    return out


def _sentences(line):
    """一行を文に切る。終わり記号は文に含める。"""
    out, buf = [], ""
    for ch in line:
        buf += ch
        if ch in SENTENCE_ENDS:
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


@pipeline.part("unfold")
def parse(item):
    """写しを読んで部品（parts の札）に分解する。大きすぎる項目は分解しない。"""
    if pipeline.has_note(item, "大きすぎる"):
        return item  # 写すだけで分解しない（v0.1 からの決めごと）

    raw = Path(item["copy"]).read_bytes()
    # バイト列で開き、直せない所は置換文字。utf-8-sig で頭の BOM は外す（Windows の UTF-8 に多い）
    text = raw.decode("utf-8-sig", errors="replace")
    is_md = Path(item["source"]).suffix.lower() == ".md"

    parts = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for type_, _, length, head in _actives(line):
            item = pipeline.note(item, type_, head, line=lineno, chars=length)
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
