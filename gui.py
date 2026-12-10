"""画面（GUI）。cli と同じ「呼ぶだけの係」で、処理は書かない（#70）。

Python 標準の tkinter の薄い前面。処理は cli と同じ道筋
（intake → worker の小部屋 → cli.format_manifest）をそのまま通し、
保存される出力（写し・manifest.txt・text・HTML）も CLI と同じになる。

守りも既存の出口を使い回す:
- 画面に出す入力由来の文字は、出す直前に親が可視化する（visible / defuse。#35 子の報告を信じない）
- 端末用の色装飾（ANSI）は使わない。tkinter は制御文字を「実行」しないが、素の文字のまま出す
- tkinter は main() の中でだけ読み込む。import gui だけでは画面の部品に触らず、
  画面の無い環境（CI）でも表示用の整形の試験が回る

見た目は青い月の夜空（K の希望、2026-12-10: 青い月・天体・すりガラス・まるい枠・幻想的に）。
- 曇りガラス: Windows の合成（DWM）の acrylic を ctypes で頼み、効かない環境では窓の半透明だけに落とす
- まるい枠: 窓の角は DWM に丸めてもらい、ボタンと欄は Canvas に描いた丸いガラス板の内側に中身を置く
どれも見た目だけの処理で、落ちても道具の動きに触らない。

この一枚に入れないもの（要るなら次の issue）: --work / --max-bytes / --timeout の設定、
結果の検索・並べ替え、ドラッグ＆ドロップ（標準の tkinter に無い）。
"""

import queue
import random
import sys
import threading
import webbrowser
from pathlib import Path

import cli
import intake
import worker
from render import defuse, visible

POLL_MS = 100  # 別スレッドからの知らせを拾う間隔

# 夜空の配色（青い月の幻想素材の趣: 藍から菫へのグラデーション、月明かりの青、ガラスの縁）
NIGHT = "#0a0f2b"      # 空の底・窓の下地
SKY_TOP = "#1d2456"    # 空の上端（菫がかった藍）
PANEL = "#151d44"      # ガラス板（欄の下地）
FIELD = "#101735"      # 文字の下地
INK = "#e3ebff"        # 文字
DIM = "#93a4d8"        # 控えめな文字
ACCENT = "#a9c8ff"     # 月明かりの青（ボタン・きらめき）
MOON = "#d9e9ff"       # 青い月
MOON_GLOW = "#5b82e8"  # 月のまわりの光
SELECT = "#2c3a76"     # 選択
EDGE = "#36468c"       # ガラスの縁取り
MUTE = "#55608a"       # 使えないボタンの文字
STAR_COLORS = ("#ffffff", "#cfdcff", "#9fb6ff", ACCENT)

SKY_H = 120  # 夜空の帯の高さ

_rng = random.Random(70)  # issue の番号。毎回同じ夜空になる
STARS = [(_rng.random(), _rng.random(), _rng.choice((1, 1, 1, 2)), _rng.choice(STAR_COLORS)) for _ in range(130)]
SPARKS = [(_rng.random(), _rng.random(), _rng.choice((7, 9, 11)), _rng.choice(STAR_COLORS)) for _ in range(14)]
CONSTELLATION = [(0.06, 0.62), (0.11, 0.38), (0.17, 0.52), (0.23, 0.30), (0.28, 0.58)]  # 左の小さな星座


def _blend(a, b, t):
    """二つの色 #rrggbb を t（0..1）で混ぜる。空のグラデーションと月の光に使う。"""
    ar, ag, ab = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    br, bg, bb = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return "#{:02x}{:02x}{:02x}".format(
        round(ar + (br - ar) * t), round(ag + (bg - ag) * t), round(ab + (bb - ab) * t)
    )


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """角のまるい長方形を Canvas に描く（smooth な多角形で近似）。"""
    pts = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
    return canvas.create_polygon(pts, smooth=True, **kw)


def item_row(number, item):
    """一覧の一行ぶんの表示用の組（番号・種類・bytes・注記の要約・元のパス）。

    入力由来の文字は全部ここで可視化して返す。画面側はこの組をそのまま置くだけ。
    パスを / 区切りにする理由は cli.format_manifest と同じ（#25）。
    """
    notes = cli._notes_text(item)  # 一覧の要約は CLI と同じ文面（畳みの数え方も共用）
    return (
        f"{number:03d}",
        visible(item["kind"]),
        f"{item['bytes']:,}",
        visible(notes),
        visible(Path(item["source"]).as_posix()),
    )


def item_text(item):
    """下の欄に出す、項目ひとつぶんの文字。分解結果が無ければその旨を言う。"""
    if "text" in item:
        return defuse(item["text"])  # 可視化を子任せにしない（#35）
    return "（この項目に分解結果は無い。種類と注記は一覧のとおり）\n"


def _frost(root):
    """曇りガラスとまるい窓。Windows なら DWM に acrylic のぼかしと角の丸めを頼み、
    だめなら半透明だけ。見た目だけの処理で、どの段で失敗しても黙って素の窓のまま。"""
    try:
        root.attributes("-alpha", 0.94)
    except Exception:
        pass
    if sys.platform != "win32":
        return
    try:
        import ctypes

        class _Accent(ctypes.Structure):
            _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int),
                        ("color", ctypes.c_uint), ("anim", ctypes.c_int)]

        class _Data(ctypes.Structure):
            _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p),
                        ("size", ctypes.c_size_t)]

        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        # 4 = acrylic のぼかし。色は AABBGGRR で、夜空の藍に薄い墨を混ぜたもの
        accent = _Accent(4, 2, 0xCC2B0F0A, 0)
        data = _Data(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
        for attribute, value in ((33, 2), (35, 0x002B0F0A)):
            # 33 = 窓の角を丸める（2 = 丸）、35 = 題字の帯の色（COLORREF は 00BBGGRR）
            try:
                v = ctypes.c_int(value)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(v), 4)
            except Exception:
                pass
    except Exception:
        pass


def _paint_sky(canvas):
    """上の帯に夜空を描く: 藍のグラデーション、星、きらめき、小さな星座、光をまとう青い満月。
    置き場所は決め打ちの種で、毎回同じ空になる。"""
    canvas.delete("all")
    w = max(canvas.winfo_width(), 400)
    h = SKY_H
    # 空: 上の菫から下の藍へ、帯で塗るグラデーション（下端は窓の下地と同じ色でつながる）
    steps = 40
    band = h / steps
    for i in range(steps):
        canvas.create_rectangle(0, i * band, w, (i + 1) * band + 1,
                                fill=_blend(SKY_TOP, NIGHT, i / (steps - 1)), outline="")
    # 星: 点のものと、✧ のきらめき
    for fx, fy, r, color in STARS:
        x, y = fx * w, fy * h * 0.92
        canvas.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")
    for fx, fy, size, color in SPARKS:
        canvas.create_text(fx * w, fy * h * 0.92, text="✧", fill=color, font=("TkDefaultFont", size))
    # 左に小さな星座: 細い線で結び、結び目を少し明るい星にする
    pts = [(fx * w, fy * h) for fx, fy in CONSTELLATION]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        canvas.create_line(x1, y1, x2, y2, fill="#2e3c77")
    for x, y in pts:
        canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#cfdcff", outline="")
    # 青い満月: 外から内へ光の輪を重ね、芯は淡い青の円
    mx, my, mr = w - 110, h * 0.46, 30
    for i in range(16, 0, -1):
        rr = mr + i * 3.2
        glow = _blend(_blend(SKY_TOP, NIGHT, my / h), MOON_GLOW, (1 - i / 16) * 0.55)
        canvas.create_oval(mx - rr, my - rr, mx + rr, my + rr, fill=glow, outline="")
    canvas.create_oval(mx - mr, my - mr, mx + mr, my + mr, fill=MOON, outline="")
    canvas.create_oval(mx - mr * 0.45, my - mr * 0.6, mx + mr * 0.15, my - mr * 0.1,
                       fill=_blend(MOON, MOON_GLOW, 0.25), outline="")  # 海のような淡い影
    canvas.create_text(16, h - 14, text="unfold ✧ 開く前に、ほどいて読む", fill=DIM, anchor="w")


def _night_style(root, ttk):
    """ttk の部品を夜空の配色にそろえる。"""
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=NIGHT)
    style.configure(".", background=NIGHT, foreground=INK)
    style.configure("TFrame", background=NIGHT)
    style.configure("TLabel", background=NIGHT, foreground=INK)
    style.configure("Status.TLabel", background=NIGHT, foreground=DIM)
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK,
                    rowheight=24, borderwidth=0)
    style.configure("Treeview.Heading", background="#101738", foreground=DIM, borderwidth=0)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", "#ffffff")])
    style.configure("TPanedwindow", background=NIGHT)
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=PANEL, troughcolor=NIGHT, borderwidth=0, arrowcolor=DIM)


def main(argv=None):
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, ttk

    argv = sys.argv[1:] if argv is None else argv

    root = tk.Tk()
    root.title("unfold ✧")
    root.geometry("1000x720")
    _night_style(root, ttk)
    _frost(root)

    q = queue.Queue()
    state = {"manifest": [], "running": False}

    class MoonButton(tk.Canvas):
        """まるい縁のボタン。ttk のボタンは角が四角いままなので、丸い枠を自前で描く（見た目だけ）。
        呼び口（config の state / command）は ttk.Button に合わせてある。"""

        def __init__(self, master, text, command=None, state="normal", bg=NIGHT, height=32):
            self._ready = False
            super().__init__(master, height=height, bg=bg, highlightthickness=0)
            f = tkfont.nametofont("TkDefaultFont")
            self._w_ = f.measure(text) + 30
            self._h_ = height
            self._text, self._cmd, self._state, self._hover = text, command, state, False
            self._ready = True
            super().configure(width=self._w_)
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
            self.bind("<Button-1>", self._click)
            self._draw()

        def _set_hover(self, on):
            self._hover = on
            self._draw()

        def _click(self, _e):
            if self._state == "normal" and self._cmd:
                self._cmd()

        def _draw(self):
            self.delete("all")
            usable = self._state == "normal"
            fill = SELECT if (self._hover and usable) else PANEL
            _round_rect(self, 2, 2, self._w_ - 2, self._h_ - 2, self._h_ // 2 - 2,
                        fill=fill, outline=EDGE if usable else "#232c55")
            self.create_text(self._w_ / 2, self._h_ / 2, text=self._text,
                             fill=ACCENT if usable else MUTE)

        def config(self, **kw):
            if not self._ready:
                return super().configure(**kw)
            if "state" in kw:
                self._state = kw.pop("state")
            if "command" in kw:
                self._cmd = kw.pop("command")
            if kw:
                super().configure(**kw)
            self._draw()

        configure = config

    class Card(tk.Frame):
        """まるいガラス板。丸さは Canvas に描いた形で出し、中身（inner）はその内側に置く。"""

        def __init__(self, master, pad=8, radius=16):
            super().__init__(master, bg=NIGHT)
            self._c = tk.Canvas(self, bg=NIGHT, highlightthickness=0)
            self._c.pack(fill="both", expand=True)
            self.inner = tk.Frame(self._c, bg=PANEL)
            self._pad, self._radius = pad, radius
            self._win = self._c.create_window(pad, pad, window=self.inner, anchor="nw")
            self._c.bind("<Configure>", self._redraw)

        def _redraw(self, _e=None):
            w, h = self._c.winfo_width(), self._c.winfo_height()
            self._c.delete("card")
            _round_rect(self._c, 1, 1, w - 1, h - 1, self._radius, fill=PANEL, outline=EDGE, tags="card")
            self._c.tag_lower("card")
            self._c.coords(self._win, self._pad, self._pad)
            self._c.itemconfigure(self._win, width=max(w - 2 * self._pad, 10), height=max(h - 2 * self._pad, 10))

    # --- 夜空の帯 -------------------------------------------------------------
    sky = tk.Canvas(root, height=SKY_H, bg=NIGHT, highlightthickness=0)
    sky.pack(fill="x")
    sky.bind("<Configure>", lambda _e: _paint_sky(sky))

    # --- 入力の選択と実行 -----------------------------------------------------
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    picked = tk.StringVar(value="")
    shown_path = ttk.Label(top, text="（ファイルかフォルダを選ぶ）", style="Status.TLabel")

    def pick_file():
        p = filedialog.askopenfilename(title="ほどくファイルを選ぶ")
        if p:
            set_picked(p)

    def pick_dir():
        p = filedialog.askdirectory(title="ほどくフォルダを選ぶ")
        if p:
            set_picked(p)

    def set_picked(p):
        picked.set(p)
        shown_path.config(text=visible(Path(p).as_posix()))
        run_button.config(state="normal")

    MoonButton(top, "ファイルを選ぶ", command=pick_file).pack(side="left")
    MoonButton(top, "フォルダを選ぶ", command=pick_dir).pack(side="left", padx=(6, 10))
    run_button = MoonButton(top, "✧ ほどく", state="disabled")
    run_button.pack(side="left")
    shown_path.pack(side="left", padx=10)

    status = ttk.Label(root, text="", padding=(10, 0), style="Status.TLabel")
    status.pack(fill="x")

    # --- 中: 一覧 / 下: 分解結果（どちらもまるいガラス板の中） -----------------
    panes = ttk.PanedWindow(root, orient="vertical")
    panes.pack(fill="both", expand=True, padx=10, pady=10)

    tree_card = Card(panes)
    panes.add(tree_card, weight=1)
    columns = ("番号", "種類", "bytes", "注記", "元のパス")
    tree = ttk.Treeview(tree_card.inner, columns=columns, show="headings", height=8)
    for name, width, anchor in (
        ("番号", 50, "e"), ("種類", 60, "w"), ("bytes", 90, "e"), ("注記", 380, "w"), ("元のパス", 320, "w"),
    ):
        tree.heading(name, text=name)
        tree.column(name, width=width, anchor=anchor, stretch=(name in ("注記", "元のパス")))
    tree.pack(fill="both", expand=True)

    body_card = Card(panes)
    panes.add(body_card, weight=3)
    bar = tk.Frame(body_card.inner, bg=PANEL)
    bar.pack(fill="x")
    view_button = MoonButton(bar, "☾ ビューをブラウザで開く", state="disabled", bg=PANEL, height=28)
    view_button.pack(side="left", pady=(0, 6))
    body = tk.Text(body_card.inner, wrap="none", font="TkFixedFont", state="disabled",
                   bg=FIELD, fg=INK, insertbackground=ACCENT, selectbackground=SELECT,
                   highlightthickness=0, borderwidth=0, padx=8, pady=6)
    ys = ttk.Scrollbar(body_card.inner, orient="vertical", command=body.yview)
    xs = ttk.Scrollbar(body_card.inner, orient="horizontal", command=body.xview)
    body.config(yscrollcommand=ys.set, xscrollcommand=xs.set)
    ys.pack(side="right", fill="y")
    xs.pack(side="bottom", fill="x")
    body.pack(fill="both", expand=True)

    def show_text(text):
        body.config(state="normal")
        body.delete("1.0", "end")
        body.insert("1.0", text)
        body.config(state="disabled")

    # --- 処理（別スレッド）。画面には queue 経由でだけ知らせる -----------------
    def work(path):
        try:
            manifest, run_dir = intake.take(path, "work")
            total = len(manifest)
            done = []
            for i, item in enumerate(manifest, start=1):
                allowed = worker.time_allowed(item)
                q.put(("status", f"{i:03d} / {total:03d} を確認中（{item['bytes']} bytes、最大 {allowed:g} 秒）…"))
                done.append(worker.run_apart(item, timeout=None))
            text = cli.format_manifest(done, run_dir)
            with open(run_dir / "manifest.txt", "x", encoding="utf-8") as f:  # CLI と同じく排他的に新規作成
                f.write(text)
            q.put(("done", done, run_dir, text))
        except (FileNotFoundError, ValueError, FileExistsError) as e:
            q.put(("error", str(e)))

    def start():
        if state["running"]:
            return
        state["running"] = True
        run_button.config(state="disabled")
        view_button.config(state="disabled")
        tree.delete(*tree.get_children())
        show_text("")
        status.config(text="確認中…")
        threading.Thread(target=work, args=(picked.get(),), daemon=True).start()

    run_button.config(command=start)

    def finish(manifest, run_dir, manifest_text):
        state["manifest"] = manifest
        for i, item in enumerate(manifest, start=1):
            tree.insert("", "end", iid=str(i - 1), values=item_row(i, item))
        # manifest の文面は親が visible() で組んだもの（CLI が標準出力に出すのと同じ）
        show_text(manifest_text)
        status.config(text=f"終わった（{len(manifest)} 件）。写し先: {visible(Path(run_dir).as_posix())}")

    def poll():
        try:
            while True:
                kind, *rest = q.get_nowait()
                if kind == "status":
                    status.config(text=rest[0])
                elif kind == "done":
                    state["running"] = False
                    run_button.config(state="normal")
                    finish(*rest)
                elif kind == "error":
                    state["running"] = False
                    run_button.config(state="normal")
                    status.config(text=f"unfold: {visible(rest[0])}")
        except queue.Empty:
            pass
        root.after(POLL_MS, poll)

    def selected_item():
        picked_rows = tree.selection()
        if not picked_rows:
            return None
        return state["manifest"][int(picked_rows[0])]

    def on_select(_event):
        item = selected_item()
        if item is None:
            return
        show_text(item_text(item))
        view_button.config(state=("normal" if "view_file" in item else "disabled"))

    def open_view():
        item = selected_item()
        if item is not None and "view_file" in item:
            # ビューは道具が自前で組んだ不活性な HTML（#7）。場所は親が確定した書き出し先
            webbrowser.open(Path(str(item["view_file"])).resolve().as_uri())

    tree.bind("<<TreeviewSelect>>", on_select)
    view_button.config(command=open_view)

    if argv:
        set_picked(argv[0])
        start()  # パス付きで起動されたら、選ぶ手間を飛ばしてすぐほどく

    root.after(POLL_MS, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
