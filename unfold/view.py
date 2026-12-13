"""前段ビューア: 部品から自前で不活性な HTML を組み直し、写しの隣に書き出す（#7 段階 2）。

原理は一つ: 入力のバイト列は表示エンジンに渡さない。ブラウザに渡るのは unfold が
分解した部品（札つき）を材料に、ここで書いた枠へ文字として流し込んだものだけ。

守りは三枚:
- 入力由来の文字は全部、可視化（render.visible）してから HTML としてエスケープする。
  入力に書かれたタグは文字として見えるだけで、タグにならない
- CSP で default-src 'none'。script も外部取得も、ブラウザの側で構造的に止まる。
  許すのはこのファイルに固定で書いた見た目（<style>）ひとつだけで、中身のハッシュで指す
- リンクも画像も作らない。出すタグと属性はこのファイルに書いた固定のものだけで、
  入力から属性の値を作らない

忠実度の上限は「レイアウトは諦め、構造と文字は全部見える」。
"""

import base64
import hashlib
import html
from pathlib import Path

from unfold import pipeline
from unfold.render import active_lines, dropped_lines, hidden_lines, unclear_lines, visible  # 文面と可視化を借りる

MAX_LEVEL = 6  # 見出しの深さの見た目はここまで。元の深さは文字（見出し N）で必ず出す

_CSS = """
:root { color-scheme: light dark; }
body { font-family: system-ui, sans-serif; line-height: 1.6; margin: 0 auto; padding: 16px; max-width: 60rem; }
h1 { font-size: 1.3rem; }
h2 { font-size: 1.05rem; margin-top: 2rem; border-top: 1px solid GrayText; padding-top: .6rem; }
.about { color: GrayText; font-size: .9rem; }
.row { display: flex; gap: .75rem; align-items: baseline; }
.ln { flex: none; width: 4.5rem; text-align: right; color: GrayText; font: .8rem ui-monospace, monospace; }
.tx { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
.h .tx { font-weight: 700; }
.lv1 .tx { font-size: 1.5rem; } .lv2 .tx { font-size: 1.3rem; } .lv3 .tx { font-size: 1.15rem; }
.list { font: .85rem ui-monospace, monospace; }
.list div { padding: .1rem 0; white-space: pre-wrap; overflow-wrap: anywhere; }
"""

_CSP = (
    "default-src 'none'; style-src 'sha256-{}'; base-uri 'none'; form-action 'none'"
).format(base64.b64encode(hashlib.sha256(_CSS.encode("utf-8")).digest()).decode("ascii"))

_ABOUT = (
    "unfold が部品から組み直した表示。元のファイルの中身は文字としてだけ載っている。"
    "リンク・画像・スクリプトは作っていないので、動くものは無い。レイアウトは元と違う。"
)


def _t(s):
    """入力由来の文字を HTML に置ける形にする: 可視化してからエスケープ。"""
    return html.escape(visible(s), quote=True)


def _row(part):
    """部品ひとつを一行に描く。行番号と種類はこちらが書き、中身は文字として流し込む。"""
    line = int(part["line"])
    if part["type"] == "見出し":
        level = int(part["level"])
        shown = max(1, min(level, MAX_LEVEL))
        return (
            f'<div class="row h lv{shown}"><span class="ln">L{line} 見出し{level}</span>'
            f'<span class="tx">{_t(part["text"])}</span></div>'
        )
    return f'<div class="row"><span class="ln">L{line}</span><span class="tx">{_t(part["text"])}</span></div>'


def _section(lines):
    """render の欄（見出し行＋一件一行。可視化済み）を、見出しと一覧に描く。"""
    if not lines:
        return []
    out = [f"<h2>{html.escape(lines[0], quote=True)}</h2>"]
    if len(lines) > 1:
        out.append('<div class="list">')
        out += [f"<div>{html.escape(x, quote=True)}</div>" for x in lines[1:]]
        out.append("</div>")
    return out


def build(item):
    """項目（parts の札つき）から HTML の全文を組む。書き出しはしない。"""
    parts = item["parts"]
    name = _t(Path(item["source"]).name)
    doc = [
        "<!DOCTYPE html>",
        '<html lang="ja">',
        "<head>",
        '<meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',  # 入力由来の文字より必ず前
        f"<title>unfold: {name}</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        f"<h1>{name} の分解（{len(parts)} 部品）</h1>",
        f'<p class="about">{_ABOUT}</p>',
    ]
    doc += [_row(p) for p in parts]
    doc += _section(dropped_lines(item))
    doc += _section(active_lines(item))
    doc += _section(hidden_lines(item))
    doc += _section(unclear_lines(item))
    doc += ["</body>", "</html>"]
    return "\n".join(doc) + "\n"


@pipeline.part("view")
def to_html(item):
    """parts から不活性な HTML を組み、写しの隣（<連番>.view.html）に書き出す。"""
    if item.get("parts") is None:
        return item  # 分解されていない項目は素通し

    copy = Path(item["copy"])
    out_path = copy.parent / f"{copy.stem}.view.html"
    with open(out_path, "x", encoding="utf-8", newline="\n") as f:  # 排他的に新規作成。上書きしない
        f.write(build(item))

    return {**item, "view_file": str(out_path)}
