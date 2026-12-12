"""曇りガラスの係（#70）。tkinter は import せず、attach で受け取る。

重ね順（手前 → 奥）: ガラス → unfold の画面 → 和紙 → 背面（K の決め、2026-12-12）。
- 和紙: 月明かりの藍の紙（繊維のむら・粒・月光のにじみ）。ピクセルごとのアルファを持つ
  層状ウィンドウ(UpdateLayeredWindow)で本窓のすぐ裏に敷く。背面は和紙越しに、うっすらだけ見える
- ガラス: ほぼ透明の層を本窓の手前に重ね、斜めのつや・しずく・月光のきらめきだけ薄く描く。
  クリックは素通し(WS_EX_TRANSPARENT)で、操作は邪魔しない
- DWM の acrylic のぼかしはこの機械の Windows では効かなかった(素通しになる)ので、
  曇らせ方は和紙が受け持つ。本窓側の膜(accent)はごく薄い墨だけ

Windows でないか、どこかで失敗したら、黙って素の窓のまま(見た目だけの処理)。
絵はバイト列を作る純粋な関数(washi_bytes / glass_bytes)と、窓に貼る係(FrostLayers)に
分けてあり、純粋な側は画面の無い環境でも試験できる。
"""

import math
import random
import sys

SCALE = 4  # 1/4 の大きさで描いて 4 倍に伸ばす(紙の目の粗さも兼ねる)

# 透け具合: 和紙(暗い紙)のアルファの土台と、本窓の膜(AABBGGRR)の組
PRESETS = {
    "light": (104, 0x18342218),
    "medium": (128, 0x28342218),
    "heavy": (156, 0x40342218),
}

PAPER = (0x22, 0x2A, 0x4E)  # 紙の色(月明かりの藍)
LIGHT = (0xC8, 0xD4, 0xF0)  # 月光の色
SHINE = (0xE6, 0xEF, 0xF8)  # ガラスのつやの色


def washi_bytes(w4, h4, paper_alpha=128, scale=SCALE, seed=70):
    """和紙の ARGB(前乗算・BGRA)バイト列。暗い紙 + 繊維のむら + 粒 + 左上の月光のにじみ。"""
    rng = random.Random(seed)
    gw, gh = 40, 30
    grid = [[rng.uniform(-1, 1) for _ in range(gw)] for _ in range(gh)]

    def noise(x, y):
        fx, fy = (x / max(w4, 1)) * (gw - 1), (y / max(h4, 1)) * (gh - 1)
        x0, y0 = int(fx), int(fy)
        tx, ty = fx - x0, fy - y0
        a = grid[y0][x0] * (1 - tx) + grid[y0][min(x0 + 1, gw - 1)] * tx
        b = grid[min(y0 + 1, gh - 1)][x0] * (1 - tx) + grid[min(y0 + 1, gh - 1)][min(x0 + 1, gw - 1)] * tx
        return a * (1 - ty) + b * ty

    flecks = {(rng.randrange(w4), rng.randrange(h4)): rng.randint(22, 50) for _ in range(max(w4 * h4 // 110, 1))}
    pr, pg, pb = PAPER
    lr, lg, lb = LIGHT
    rows = []
    for y in range(h4):
        row = bytearray()
        for x in range(w4):
            n = noise(x, y)
            fiber = 0.5 * math.sin(x * 0.55 + n * 4.0) + 0.5 * math.sin(y * 0.8 + n * 3.0)
            # 大きくゆらぐ斜めの波(氷ガラスの参照から。うねりは noise で曲げる)
            wave = math.sin(x * 0.14 + y * 0.26 + n * 2.4)
            ap = paper_alpha + 20 * n + 7 * fiber
            d2 = ((x - w4 * 0.2) / (h4 * 0.8)) ** 2 + ((y - h4 * 0.18) / (h4 * 0.8)) ** 2
            al = 54 * math.exp(-d2 * 1.8) + flecks.get((x, y), 0) + 16 * (wave + 1) / 2
            ap = max(70, min(int(ap), 200))
            al = min(int(al), 110)
            a = min(ap + al, 235)
            row += bytes(((pb * ap + lb * al) // 255, (pg * ap + lg * al) // 255,
                          (pr * ap + lr * al) // 255, a))
        px = bytes(row)
        wide = b"".join(px[i * 4:i * 4 + 4] * scale for i in range(w4))
        rows.append(wide)
    return b"".join(r * scale for r in rows)


def glass_bytes(w4, h4, scale=SCALE, seed=71):
    """手前のガラスの ARGB(前乗算・BGRA)。ほぼ透明で、斜めのつや・結露の垂れ筋・しずく・きらめきだけ。"""
    rng = random.Random(seed)
    drops = {}
    for _ in range(max(w4 * h4 // 160, 1)):
        x, y = rng.randrange(w4), rng.randrange(1, h4)
        drops[(x, y)] = rng.randint(26, 58)
        drops.setdefault((x, y - 1), 14)
    trails = [(rng.uniform(0, w4), rng.uniform(5, 10)) for _ in range(5)]
    sr, sg, sb = SHINE
    rows = []
    for y in range(h4):
        row = bytearray()
        for x in range(w4):
            band = (x * 0.6 - y) / max(w4, 1) - 0.04
            a = 9 * math.exp(-(band * 6) ** 2)
            a += 6 * (math.sin(x * 0.11 + y * 0.21) + 1) / 2  # 波の曇りをごく薄く手前にも
            d2 = ((x - w4 * 0.2) / (h4 * 0.6)) ** 2 + ((y - h4 * 0.15) / (h4 * 0.6)) ** 2
            a += 26 * math.exp(-d2 * 2.2)
            for kx, wav in trails:
                dx = x - (kx + 1.1 * math.sin(y / wav))
                if -1.0 < dx < 1.0:
                    a += 10 * math.exp(-(dx * 2.5) ** 2)
            a += drops.get((x, y), 0)
            a = min(int(a), 70)
            row += bytes((sb * a // 255, sg * a // 255, sr * a // 255, a))
        px = bytes(row)
        wide = b"".join(px[i * 4:i * 4 + 4] * scale for i in range(w4))
        rows.append(wide)
    return b"".join(r * scale for r in rows)


class FrostLayers:
    """和紙とガラスの窓を本窓に重ね、動きに付いていかせる。Windows 以外では作らない。"""

    def __init__(self, root, strength="medium"):
        import ctypes
        import tkinter as tk
        self._ctypes = ctypes
        self._user32 = ctypes.windll.user32
        self._gdi32 = ctypes.windll.gdi32
        self._root = root
        self._strength = strength if strength in PRESETS else "medium"
        self._size = (0, 0)
        self._veil = tk.Toplevel(root)
        self._glass = tk.Toplevel(root)
        for w in (self._veil, self._glass):
            w.overrideredirect(True)
        self._job = None
        root.bind("<Configure>", self._on_move, add="+")
        root.bind("<Map>", self._on_map, add="+")
        root.bind("<Unmap>", self._on_unmap, add="+")
        self._regen()

    # --- 外から使う口 ---
    def set_strength(self, strength):
        if strength in PRESETS:
            self._strength = strength
            self._size = (0, 0)  # 作り直させる
            self._regen()

    # --- 中 ---
    def _hwnd(self, w):
        h = self._user32.GetParent(w.winfo_id())
        return h or w.winfo_id()

    def _on_map(self, e=None):
        if e is not None and getattr(e, "widget", None) is not self._root:
            return
        for w in (self._veil, self._glass):
            w.deiconify()
        # map の瞬間に tk が層の窓の大きさを戻すので、表示のあと一度は必ず塗り直す
        self._size = (0, 0)
        if self._job:
            self._root.after_cancel(self._job)
        self._job = self._root.after(60, self._regen)

    def _on_unmap(self, e=None):
        if e is not None and getattr(e, "widget", None) is not self._root:
            return
        for w in (self._veil, self._glass):
            w.withdraw()

    def _on_move(self, e=None):
        # root の窓そのものの動きだけを見る。子の部品や層の窓の Configure は無視する
        # (層の置き直しが Configure を呼び、それがまた置き直しを呼ぶ、という回り続けを防ぐ)
        if e is not None and getattr(e, "widget", None) is not self._root:
            return
        self._place()  # 置き直しは安い(貼り直しはしない)
        w4 = self._root.winfo_width() // SCALE
        h4 = self._root.winfo_height() // SCALE
        if (w4, h4) != self._size:
            if self._job:
                self._root.after_cancel(self._job)
            self._job = self._root.after(400, self._regen)

    def _regen(self):
        self._job = None
        if not self._root.winfo_viewable():
            return  # 表示前に塗っても map で消える。塗るのは表示されてから
        w4 = self._root.winfo_width() // SCALE
        h4 = self._root.winfo_height() // SCALE
        if w4 < 20 or h4 < 20:
            return
        if (w4, h4) == self._size:
            self._place()  # 大きさが同じなら絵はそのまま(作り直しは高い)
            return
        self._size = (w4, h4)
        paper, _tint = PRESETS[self._strength]
        self._paint(self._veil, washi_bytes(w4, h4, paper_alpha=paper), w4 * SCALE, h4 * SCALE)
        self._paint(self._glass, glass_bytes(w4, h4), w4 * SCALE, h4 * SCALE)
        self._place()

    def _paint(self, win, argb, w, h):
        ct = self._ctypes
        hwnd = self._hwnd(win)
        ex = self._user32.GetWindowLongW(hwnd, -20)
        self._user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x08000000)  # LAYERED|TRANSPARENT|NOACTIVATE

        class BMI(ct.Structure):
            _fields_ = [("size", ct.c_uint32), ("width", ct.c_int32), ("height", ct.c_int32),
                        ("planes", ct.c_uint16), ("bits", ct.c_uint16), ("comp", ct.c_uint32),
                        ("imagesize", ct.c_uint32), ("xppm", ct.c_int32), ("yppm", ct.c_int32),
                        ("used", ct.c_uint32), ("important", ct.c_uint32)]

        class Point(ct.Structure):
            _fields_ = [("x", ct.c_long), ("y", ct.c_long)]

        class Size(ct.Structure):
            _fields_ = [("cx", ct.c_long), ("cy", ct.c_long)]

        class Blend(ct.Structure):
            _fields_ = [("op", ct.c_byte), ("flags", ct.c_byte),
                        ("alpha", ct.c_ubyte), ("format", ct.c_byte)]

        x, y = self._root.winfo_rootx(), self._root.winfo_rooty()
        sdc = self._user32.GetDC(0)
        mdc = self._gdi32.CreateCompatibleDC(sdc)
        bmi = BMI(40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ct.c_void_p()
        bmp = self._gdi32.CreateDIBSection(mdc, ct.byref(bmi), 0, ct.byref(bits), None, 0)
        ct.memmove(bits, argb, len(argb))
        self._gdi32.SelectObject(mdc, bmp)
        blend = Blend(0, 0, 255, 1)  # AC_SRC_OVER, 全体 255, AC_SRC_ALPHA
        self._user32.UpdateLayeredWindow(hwnd, sdc, ct.byref(Point(x, y)), ct.byref(Size(w, h)),
                                         mdc, ct.byref(Point(0, 0)), 0, ct.byref(blend), 2)
        self._gdi32.DeleteObject(bmp)
        self._gdi32.DeleteDC(mdc)
        self._user32.ReleaseDC(0, sdc)

    def _place(self):
        x, y = self._root.winfo_rootx(), self._root.winfo_rooty()
        w, h = self._size[0] * SCALE, self._size[1] * SCALE
        if w <= 0:
            return
        hm = self._hwnd(self._root)
        hg, hv = self._hwnd(self._glass), self._hwnd(self._veil)
        self._user32.SetWindowPos(hg, 0, x, y, w, h, 0x10)   # ガラスは手前(所有窓として浮く)
        self._user32.SetWindowPos(hv, hm, x, y, w, h, 0x10)  # 和紙は本窓のすぐ下


def attach(root, strength="medium"):
    """本窓に和紙とガラスを重ねる。Windows 以外・失敗時は None(素の窓のまま)。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()  # 層の位置合わせのため(拡大率 100% 前提)
        return FrostLayers(root, strength)
    except Exception:
        return None
