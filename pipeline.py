"""枠: 部品の登録と、種類に応じた連携（ROUTES）だけを受け持つ。処理は書かない。

部品の約束:
- 部品 = 関数。項目（dict）を受け取り、札を足した項目を返す。
- 部品は他の部品を知らない・呼ばない。呼ぶのは枠だけ。
- 登録は @part("名前")。部品が自分から名乗り出る。自動発見はしない（import は明示）。
- どの部品を・どの順で通すかは ROUTES 表が一手に持つ。組み替え＝表の書き換え。

項目（item）は dict。枠が見る札は「kind」（種類。detect が書く。無ければ「不明」）だけ。
それ以外の札の形は、各部品の版で決める。
"""

REGISTRY = {}

NOTE_LEVELS = ("失敗", "警告", "観察")

NOTE_TYPES = {
    # 注記の閉じた語彙: type → 階層。部品が付けてよい注記はこの表にある語彙だけ。
    # 勝手な新語を増やさない（増やすときはこの表に一行足す＝差分が見える）
    "未完": "失敗",
    "照合不一致": "失敗",
    "食い違い": "警告",
    "大きすぎる": "警告",
}

MAX_NOTES_PER_LEVEL = 100  # 1 項目・1 階層あたりの注記の上限。超えた分は件数と文字数だけ数える


def note(item, type_, text=""):
    """項目に注記を足して返す。語彙に無い type は拒む。上限を超えた分は畳んで数える。"""
    if type_ not in NOTE_TYPES:
        raise ValueError(f"注記の語彙に無い: {type_}")
    level = NOTE_TYPES[type_]
    notes = list(item.get("notes", []))
    kept = sum(1 for n in notes if NOTE_TYPES.get(n["type"], "警告") == level)
    if kept >= MAX_NOTES_PER_LEVEL:
        overflow = dict(item.get("notes_overflow", {}))
        o = dict(overflow.get(level, {"count": 0, "chars": 0}))
        o["count"] += 1
        o["chars"] += len(text)
        overflow[level] = o
        return {**item, "notes_overflow": overflow}
    notes.append({"type": type_, "text": text})
    return {**item, "notes": notes}


def has_note(item, type_):
    """項目がその種類の注記を持っているか。"""
    return any(n["type"] == type_ for n in item.get("notes", []))


def sorted_notes(item):
    """注記を重い順（失敗 → 警告 → 観察）に並べて返す。"""
    order = {lv: i for i, lv in enumerate(NOTE_LEVELS)}
    return sorted(
        item.get("notes", []),
        key=lambda n: order.get(NOTE_TYPES.get(n["type"], "警告"), 1),
    )

ROUTES = {
    # 種類（kind の値） → 通す部品の名前の列。部品が増えたらここに足す
    # 取り込み直後はすべて「不明」なので、detect は不明の列に居る。
    # detect が「文書」と書き換えたら、run() がその場で文書の列に乗り換える
    "文書": ["unfold", "reconcile", "render"],
    "コード": [],
    "不明": ["detect"],
    "未対応": [],
}


def part(name):
    """部品を枠に登録する飾り。名前の重複は拒む。"""

    def _register(fn):
        if name in REGISTRY:
            raise ValueError(f"部品の名前が重複している: {name}")
        REGISTRY[name] = fn
        return fn

    return _register


def run(item, routes=None, registry=None):
    """項目一つを、種類に応じた部品の列に順に通して返す。

    部品が kind の札を書き換えたら、その場で新しい kind の列に乗り換える
    （中身に応じた連携の組み替え）。一度通った kind には戻らないので、
    部品同士が kind を書き合ってもループしない。

    routes / registry は試験用の差し替え口。普段は省略してモジュールの表を使う。
    """
    routes = ROUTES if routes is None else routes
    registry = REGISTRY if registry is None else registry

    seen = set()
    kind = item.get("kind", "不明")
    while kind not in seen:
        seen.add(kind)
        for name in routes.get(kind, []):
            item = registry[name](item)
            new_kind = item.get("kind", "不明")
            if new_kind != kind:
                break  # 列を乗り換える
        else:
            break  # 列を最後まで通り、kind も変わらなかった
        kind = new_kind
    return item
