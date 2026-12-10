"""画面（GUI）。cli と同じ「呼ぶだけの係」で、処理は書かない（#70）。

Python 標準の tkinter の薄い前面。処理は cli と同じ道筋
（intake → worker の小部屋 → cli.format_manifest）をそのまま通し、
保存される出力（写し・manifest.txt・text・HTML）も CLI と同じになる。

守りも既存の出口を使い回す:
- 画面に出す入力由来の文字は、出す直前に親が可視化する（visible / defuse。#35 子の報告を信じない）
- 端末用の色装飾（ANSI）は使わない。tkinter は制御文字を「実行」しないが、素の文字のまま出す
- tkinter は main() の中でだけ読み込む。import gui だけでは画面の部品に触らず、
  画面の無い環境（CI）でも表示用の整形の試験が回る

見た目は夜空（K の希望、2026-12-10）: 半透明の曇りガラスと天体モチーフ。
曇りガラスは Windows の合成（DWM）の acrylic を ctypes で頼み、効かない環境では
窓の半透明だけに落とす。どちらも見た目だけの処理で、落ちても道具の動きに触らない。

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

# 夜空の配色
NIGHT = "#0b1026"   # 空
PANEL = "#141b3d"   # 窓ガラス（欄の下地）
FIELD = "#0e1534"   # 文字の下地
INK = "#dfe6ff"     # 文字
DIM = "#8fa0d0"     # 控えめな文字
GOLD = "#f5d998"    # 星明かり（ボタン・月）
SELECT = "#2a3568"  # 選択
STAR_COLORS = ("#ffffff", "#cfd9ff", "#9fb6ff", GOLD)

_rng = random.Random(70)  # issue の番号。毎回同じ夜空になる
STARS = [(_rng.random(), _rng.random(), _rng.choice((1, 1, 1, 2)), _rng.choice(STAR_COLORS)) for _ in range(110)]
SPARKS = [(_rng.random(), _rng.random(), _rng.choice(STAR_COLORS)) for _ in range(8)]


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
    """曇りガラス。Windows なら DWM に acrylic のぼかしを頼み、だめなら半透明だけ。

    見た目だけの処理。どの段で失敗しても黙って素の窓のままにする（道具の動きに触らない）。
    """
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
        # 4 = acrylic のぼかし。色は AABBGGRR で、夜空の紺に薄い墨を混ぜたもの
        accent = _Accent(4, 2, 0xCC26100B, 0)
        data = _Data(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    except Exception:
        pass


def _paint_sky(canvas):
    """上の帯に夜空を描く: 星と三日月。星の置き場所は決め打ちの種で、毎回同じ空になる。"""
    canvas.delete("all")
    w = max(canvas.winfo_width(), 400)
    h = int(canvas["height"])
    for fx, fy, r, color in STARS:
        x, y = fx * w, fy * h
        canvas.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")
    for fx, fy, color in SPARKS:
        canvas.create_text(fx * w, fy * h, text="✦", fill=color, font=("TkDefaultFont", 7))
    # 三日月: 明るい円に、空の色の円を重ねて欠けを作る
    mx, my, mr = w - 70, h / 2, 22
    canvas.create_oval(mx - mr, my - mr, mx + mr, my + mr, fill="#f4edd8", outline="")
    canvas.create_oval(mx - mr + 12, my - mr - 6, mx + mr + 12, my + mr - 6, fill=NIGHT, outline="")
    canvas.create_text(16, h - 14, text="unfold ✦ 開く前に、ほどいて読む", fill=DIM, anchor="w")


def _night_style(root, ttk):
    """ttk の部品を夜空の配色にそろえる。"""
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=NIGHT)
    style.configure(".", background=NIGHT, foreground=INK)
    style.configure("TFrame", background=NIGHT)
    style.configure("TLabel", background=NIGHT, foreground=INK)
    style.configure("Status.TLabel", background=NIGHT, foreground=DIM)
    style.configure("TButton", background=PANEL, foreground=GOLD, borderwidth=1, focusthickness=1)
    style.map("TButton",
              background=[("active", SELECT), ("disabled", NIGHT)],
              foreground=[("disabled", "#55608a")])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK,
                    rowheight=24, borderwidth=0)
    style.configure("Treeview.Heading", background="#0e1430", foreground=DIM, borderwidth=0)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", "#ffffff")])
    style.configure("TPanedwindow", background=NIGHT)
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=PANEL, troughcolor=NIGHT, borderwidth=0, arrowcolor=DIM)


def main(argv=None):
    import tkinter as tk
    from tkinter import filedialog, ttk

    argv = sys.argv[1:] if argv is None else argv

    root = tk.Tk()
    root.title("unfold ✦")
    root.geometry("1000x700")
    _night_style(root, ttk)
    _frost(root)

    q = queue.Queue()
    state = {"manifest": [], "running": False}

    # --- 夜空の帯 -------------------------------------------------------------
    sky = tk.Canvas(root, height=84, bg=NIGHT, highlightthickness=0)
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

    ttk.Button(top, text="ファイルを選ぶ", command=pick_file).pack(side="left")
    ttk.Button(top, text="フォルダを選ぶ", command=pick_dir).pack(side="left", padx=(4, 8))
    run_button = ttk.Button(top, text="✦ ほどく", state="disabled")
    run_button.pack(side="left")
    shown_path.pack(side="left", padx=8)

    status = ttk.Label(root, text="", padding=(8, 0), style="Status.TLabel")
    status.pack(fill="x")

    # --- 中: 一覧 / 下: 分解結果 ----------------------------------------------
    panes = ttk.PanedWindow(root, orient="vertical")
    panes.pack(fill="both", expand=True, padx=8, pady=8)

    columns = ("番号", "種類", "bytes", "注記", "元のパス")
    tree = ttk.Treeview(panes, columns=columns, show="headings", height=8)
    for name, width, anchor in (
        ("番号", 50, "e"), ("種類", 60, "w"), ("bytes", 90, "e"), ("注記", 380, "w"), ("元のパス", 320, "w"),
    ):
        tree.heading(name, text=name)
        tree.column(name, width=width, anchor=anchor, stretch=(name in ("注記", "元のパス")))
    panes.add(tree, weight=1)

    bottom = ttk.Frame(panes)
    panes.add(bottom, weight=3)
    bar = ttk.Frame(bottom)
    bar.pack(fill="x")
    view_button = ttk.Button(bar, text="☾ ビューをブラウザで開く", state="disabled")
    view_button.pack(side="left", pady=(0, 4))
    body = tk.Text(bottom, wrap="none", font="TkFixedFont", state="disabled",
                   bg=FIELD, fg=INK, insertbackground=GOLD, selectbackground=SELECT,
                   highlightthickness=0, borderwidth=0, padx=8, pady=6)
    ys = ttk.Scrollbar(bottom, orient="vertical", command=body.yview)
    xs = ttk.Scrollbar(bottom, orient="horizontal", command=body.xview)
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
