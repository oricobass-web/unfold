"""隠れた部位（#13）: ファイルの中に在るのに、ネイティブ表示には出ないものを観察にする。

「落としたものの一覧（黙って消さない）」と対になる決めごと「黙って隠させない」の係。
読むのは写しだけ。パターン照合だけで、実行も評価もしない。拾うのは三つ:

- 見えない文字: 字形を持たない文字（表示順の制御、ゼロ幅、制御文字など）。連続は一件にまとめる
- 見えない行区切り: LF・CRLF 以外で行を切る文字（CR 単独、VT、FF、NEL、U+2028 など）。
  分解は行に切った後の中身しか見ないので、区切りそのものはここでしか拾えない
- コメント: Markdown の中の HTML コメント（.md のみ）。行をまたいでも一件。
  閉じていないコメントは、ブラウザと同じく文書の最後までを隠すものとして数える

判定はしない（観察だけ）。絵文字の結合やペルシャ語の ZWNJ のような正当な使い方も数える。
見逃すより数えすぎる側に倒す: コードブロックの中のコメントは、ネイティブでは文字として
見えるが、それでも数える（ブロックの判定を入れると、判定のずれを突いて隠せるため）。

拾わないと分かっている穴（docs/progress.md にも書く）:
- 文字参照（&#8238; など）: 描画したときにだけ見えない文字になる
- 紛らわしい空白（NBSP など）と、似た字形の文字
- 参照定義、front matter、hidden 属性や display:none
- UTF-8 として読めず置換文字になったバイト
"""

import re
from pathlib import Path

import pipeline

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
    kept = dict.fromkeys(pipeline.HIDDEN_TYPES, 0)
    extra = {t: [0, 0] for t in pipeline.HIDDEN_TYPES}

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
    item = pipeline.note_many(item, records)
    for type_, (count, chars) in extra.items():
        item = pipeline.note_folded(item, type_, count, chars)
    return item
