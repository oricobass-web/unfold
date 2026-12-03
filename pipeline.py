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
