"""前段ビューア（view）の試験: 入力がどんな文字でも、出てくる HTML は不活性であること。"""

import base64
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from unfold import view

# view が出してよいタグと属性の全部。入力が何であっても、これ以外は一つも出てはいけない
ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "h1", "h2", "p", "div", "span"}
ALLOWED_ATTRS = {"lang", "charset", "http-equiv", "content", "class"}

NASTY = [
    "<script>alert(1)</script>",
    '<img src=x onerror="alert(1)">',
    "<a href=\"javascript:alert(1)\">押して</a>",
    "</style><script>alert(2)</script>",
    "</title></head><body onload=alert(3)>",
    "<iframe src=https://example.com></iframe>",
    "[t](javascript:alert(4)) ![図](https://example.com/t.png)",
    "\" onmouseover=\"alert(5)",
    "' onfocus='alert(6)",
    "&lt;script&gt; &amp; <!-- --> <![CDATA[ x ]]>",
    "<meta http-equiv=refresh content=0;url=https://example.com>",
    "<base href=https://example.com/>",
    "<svg/onload=alert(7)>",
]


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attrs = []
        self.classes = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for k, v in attrs:
            self.attrs.append(k)
            if k == "class":
                self.classes += v.split()

    def handle_data(self, data):
        self.text.append(data)


def _parse(doc):
    p = _Tags()
    p.feed(doc)
    p.close()
    return p


def _item(tmp_path, parts, name="a.md"):
    copy = tmp_path / "001.md"
    copy.write_text("dummy", encoding="utf-8")
    return {"source": str(tmp_path / name), "copy": str(copy), "kind": "文書", "notes": [], "parts": parts}


def _nasty_item(tmp_path):
    parts = [{"type": "文", "line": i, "text": s, "chars": len(s)} for i, s in enumerate(NASTY, start=1)]
    parts += [{"type": "見出し", "level": 2, "line": 90 + i, "text": s, "chars": len(s)} for i, s in enumerate(NASTY)]
    item = _item(tmp_path, parts, name="<script>alert(0)<.md")
    item["dropped"] = [{"type": "記号など", "line": 1, "col": 1, "chars": len(s), "text": s[:18]} for s in NASTY]
    item["reconciled"] = False
    item["notes"] = [{"type": "スクリプト", "text": s[:40], "line": 1, "chars": len(s)} for s in NASTY]
    return item


def test_部品が行番号つきで並び写しの隣に書き出される(tmp_path):
    item = _item(tmp_path, [
        {"type": "見出し", "level": 2, "line": 1, "text": "題", "chars": 1},
        {"type": "文", "line": 3, "text": "本文。", "chars": 3},
    ])

    out = view.to_html(item)

    saved = Path(out["view_file"])
    assert saved.name == "001.view.html"
    doc = saved.read_text(encoding="utf-8")
    assert doc == view.build(item)
    assert '<span class="ln">L1 見出し2</span><span class="tx">題</span>' in doc
    assert '<span class="ln">L3</span><span class="tx">本文。</span>' in doc
    assert "a.md の分解（2 部品）" in doc


def test_入力のタグは文字として出るだけでタグにならない(tmp_path):
    doc = view.build(_nasty_item(tmp_path))
    p = _parse(doc)

    assert set(p.tags) <= ALLOWED_TAGS
    assert set(p.attrs) <= ALLOWED_ATTRS
    assert p.tags.count("style") == 1 and p.tags.count("meta") == 2
    # 入力は消えたのではなく、文字として全部見えている
    shown = "".join(p.text)
    for s in NASTY:
        assert s.replace("\\", "\\\\") in shown


def test_クラス名も入力から作られない(tmp_path):
    p = _parse(view.build(_nasty_item(tmp_path)))
    assert set(p.classes) <= {"about", "row", "h", "ln", "tx", "list"} | {f"lv{i}" for i in range(1, 7)}


def test_CSPが入力より前にありstyleのハッシュが中身と合う(tmp_path):
    doc = view.build(_nasty_item(tmp_path))

    m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', doc)
    assert m
    csp = m.group(1)
    assert "default-src 'none'" in csp
    assert "script-src" not in csp and "unsafe" not in csp  # script は default-src 'none' のまま。緩めない
    assert m.start() < doc.index("alert")  # 入力由来の文字より前に効いている

    style = re.search(r"<style>(.*?)</style>", doc, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")
    assert f"style-src 'sha256-{digest}'" in csp


def test_制御文字と表示順の細工は可視化される(tmp_path):
    item = _item(tmp_path, [{"type": "文", "line": 1, "text": "a\x1b[31m\u202egnp.exe\u200b\x00", "chars": 16}])

    doc = view.build(item)

    for ch in ("\x1b", "\u202e", "\u200b", "\x00"):
        assert ch not in doc
    assert "\\u001b" in doc and "\\u202e" in doc and "\\u200b" in doc and "\\u0000" in doc


def test_深すぎる見出しは見た目だけ丸め元の深さは文字で出る(tmp_path):
    item = _item(tmp_path, [{"type": "見出し", "level": 50, "line": 1, "text": "深い", "chars": 2}])

    doc = view.build(item)

    assert 'class="row h lv6"' in doc
    assert "見出し50" in doc


def test_照合と動くはずだったものの欄がtextと同じ文面で出る(tmp_path):
    item = _item(tmp_path, [])
    item["dropped"] = [{"type": "空白", "line": 2, "col": 1, "chars": 3, "text": "   "}]
    item["reconciled"] = True
    item["notes"] = [{"type": "リンク", "text": "https://example.com/", "line": 5, "chars": 20}]

    shown = "".join(_parse(view.build(item)).text)

    assert "照合: 一致。落としたもの 1 件・3 文字:" in shown
    assert "この文書をネイティブで開いたら動いたはずのもの: 1 件・20 文字" in shown
    assert "L   5 リンク: https://example.com/（20 文字）" in shown


def test_動くはずだったものが無くても欄は出る(tmp_path):
    assert "動いたはずのもの: なし（パターン照合の範囲で）" in view.build(_item(tmp_path, []))


def test_既にあるビューは上書きしない(tmp_path):
    item = _item(tmp_path, [])
    (tmp_path / "001.view.html").write_text("先にある中身", encoding="utf-8")

    with pytest.raises(FileExistsError):
        view.to_html(item)

    assert (tmp_path / "001.view.html").read_text(encoding="utf-8") == "先にある中身"


def test_分解されていない項目は素通し(tmp_path):
    item = {"source": "a.bin", "copy": str(tmp_path / "001"), "kind": "不明", "notes": []}
    assert view.to_html(item) == item
