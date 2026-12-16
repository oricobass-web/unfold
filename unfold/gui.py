"""画面（GUI）。cli と同じ「呼ぶだけの係」で、処理は書かない（#70）。

Python 標準の tkinter の薄い前面。処理は cli と同じ道筋
（intake → worker の小部屋 → cli.format_manifest）をそのまま通し、
保存される出力（写し・manifest.txt・text・HTML）も CLI と同じになる。

守りも既存の出口を使い回す:
- 画面に出す入力由来の文字は、出す直前に親が可視化する（visible / defuse。#35 子の報告を信じない）
- 端末用の色装飾（ANSI）は使わない。tkinter は制御文字を「実行」しないが、素の文字のまま出す
- tkinter は main() の中でだけ読み込む。import gui だけでは画面の部品に触らず、
  画面の無い環境（CI）でも表示用の整形の試験が回る

見た目の材料（配色・文言・設定・空の仕様と描き手）は gui_theme、部品（まるいボタン・
ガラス板・設定の窓）は gui_parts。曇りガラスは「窓全体の透明度」と「青い膜の濃さ」を
別の物差しで持つ（gui_theme.FROST_PRESETS。K の指摘、2026-12-10）。
上の空の帯は、時刻と季節・作り物の天候で変わる（通信はしない）。

この一枚に入れないもの（要るなら次の issue）: --work / --max-bytes / --timeout の設定、
結果の検索・並べ替え、ドラッグ＆ドロップ（標準の tkinter に無い）、道具の出力そのものの翻訳。
"""

import queue
import random
import sys
import threading
import webbrowser
from pathlib import Path

from unfold import cli
from unfold import gui_frost
from unfold import gui_parts
from unfold import gui_theme as theme
from unfold import intake
from unfold import sandbox
from unfold import worker
from unfold.gui_theme import ACCENT, DIM, EDGE, FIELD, INK, NIGHT, PANEL, SELECT, STAR_COLORS, tr
from unfold.render import defuse, visible

POLL_MS = 100        # 別スレッドからの知らせを拾う間隔
SKY_MS = 600000      # 空を描き直す間隔（10 分。時間帯が変われば空が変わる）
SKY_H = 120          # 夜空の帯の高さ

_rng = random.Random(70)  # issue の番号。毎回同じ置き場所になる
STARS = [(_rng.random(), _rng.random(), _rng.choice((1, 1, 1, 2)), _rng.choice(STAR_COLORS)) for _ in range(130)]
SPARKS = [(_rng.random(), _rng.random(), _rng.choice((7, 9, 11)), _rng.choice(STAR_COLORS)) for _ in range(14)]
CONSTELLATION = [(0.06, 0.62), (0.11, 0.38), (0.17, 0.52), (0.23, 0.30), (0.28, 0.58)]  # 左の小さな星座
FLAKES = [(_rng.random(), _rng.random(), _rng.choice((1, 1, 2))) for _ in range(60)]    # 雪・雨の置き場所

COLUMNS = ("no", "kind", "bytes", "notes", "source")


def item_row(number, item):
    """一覧の一行ぶんの表示用の組(番号・種類・bytes・注記の要約・元のパス)。

    入力由来の文字は全部ここで可視化して返す。画面側はこの組をそのまま置くだけ。
    パスを / 区切りにする理由は cli.format_manifest と同じ（#25）。
    """
    notes = cli._notes_text(item)  # 一覧の要約は CLI と同じ文面(畳みの数え方も共用)
    return (
        f"{number:03d}",
        visible(item["kind"]),
        f"{item['bytes']:,}",
        visible(notes),
        visible(Path(item["source"]).as_posix()),
    )


def item_text(item, lang="ja"):
    """下の欄に出す、項目ひとつぶんの文字。分解結果が無ければその旨を言う。"""
    if "text" in item:
        return defuse(item["text"])  # 可視化を子任せにしない(#35)
    return tr(lang, "no_text")


def _frost(root, preset="medium"):
    """窓側の下ごしらえ: 高い透明度(文字のくっきりを守る)、ごく薄い墨の膜、丸い角、題字の帯の色。
    曇らせ方そのもの(和紙とガラス)は gui_frost が受け持つ。
    見た目だけの処理で、どの段で失敗しても黙って素の窓のまま。"""
    tint = gui_frost.PRESETS.get(preset, gui_frost.PRESETS["medium"])[1]
    try:
        root.attributes("-alpha", 0.99)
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
        # 4 = acrylic のぼかし(背面はぼけて、色と大きな輪郭だけが透ける)。膜の濃さは tint(AABBGGRR)
        accent = _Accent(4, 2, tint, 0)
        data = _Data(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
        for attribute, value in ((33, 2), (35, 0x002B0F0A)):
            # 33 = 窓の角を丸める(2 = 丸)、35 = 題字の帯の色(COLORREF は 00BBGGRR)
            try:
                v = ctypes.c_int(value)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(v), 4)
            except Exception:
                pass
    except Exception:
        pass


def main(argv=None):
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, ttk

    argv = sys.argv[1:] if argv is None else argv
    settings = theme.load_settings()
    MoonButton, Card, SettingsDialog = gui_parts.make_parts(tk, ttk, tkfont)

    root = tk.Tk()
    root.title("unfold ✧")
    root.geometry("1000x720")
    _night_style(root, ttk)
    _frost(root, settings["frost"])
    frost_layers = gui_frost.attach(root, settings["frost"])  # 和紙とガラス(Windows 以外は None)

    q = queue.Queue()
    state = {"manifest": [], "running": False, "sky": None, "spec": None}

    def lang():
        return settings["language"]

    def body_font():
        family = settings["font_family"]
        if not family:
            family = tkfont.nametofont("TkFixedFont").cget("family")
        return (family, settings["font_size"])

    # --- 空の帯(時刻と季節・作り物の天候で変わる。描きはピクセル単位でなめらかに) ---
    sky = tk.Canvas(root, height=SKY_H, bg=NIGHT, highlightthickness=0)
    sky.pack(fill="x")

    def rebuild_sky():
        override = None if settings["sky"] == "auto" else settings["sky"]
        spec = theme.sky_spec(season_override=override)
        w2 = max(root.winfo_screenwidth() // 2, 500)
        rows = theme.render_sky_rows(spec, w2, SKY_H // 2)
        img = tk.PhotoImage(width=w2, height=SKY_H // 2)
        img.put(" ".join("{" + " ".join(r) + "}" for r in rows))
        state["sky"] = img.zoom(2, 2)  # 参照を持ち続ける(手放すと消える)
        state["spec"] = spec
        paint_sky()

    def paint_sky(_e=None):
        spec = state["spec"]
        if spec is None:
            return
        w = max(sky.winfo_width(), 400)
        sky.delete("all")
        sky.create_image(w, 0, image=state["sky"], anchor="ne")  # 右寄せ: 月・太陽は右上に残る
        if spec["stars"]:
            for fx, fy, r, color in STARS:
                x, y = fx * w, fy * SKY_H * 0.92
                sky.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")
            for fx, fy, size, color in SPARKS:
                sky.create_text(fx * w, fy * SKY_H * 0.92, text="✧", fill=color, font=("TkDefaultFont", size))
            pts = [(fx * w, fy * SKY_H) for fx, fy in CONSTELLATION]
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                sky.create_line(x1, y1, x2, y2, fill="#2e3c77")
            for x, y in pts:
                sky.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#cfdcff", outline="")
        if spec["particles"] == "snow":
            for fx, fy, r in FLAKES:
                x, y = fx * w, fy * SKY_H
                sky.create_oval(x - r, y - r, x + r, y + r, fill="#f4f8ff", outline="")
        elif spec["particles"] == "rain":
            for fx, fy, r in FLAKES:
                x, y = fx * w, fy * SKY_H
                sky.create_line(x, y, x - 2 - r, y + 6 + 2 * r, fill="#8fa8d8")
        dark = spec["stars"] or spec["tod"] == "dusk"
        sky.create_text(16, SKY_H - 14, text="unfold ✧ " + tr(lang(), "tagline"),
                        fill=DIM if dark else "#3a4668", anchor="w", tags="tagline")

    sky.bind("<Configure>", paint_sky)

    def sky_tick():
        rebuild_sky()
        root.after(SKY_MS, sky_tick)

    # --- 入力の選択と実行 -----------------------------------------------------
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    picked = tk.StringVar(value="")
    shown_path = ttk.Label(top, text="", style="Status.TLabel")

    def pick_file():
        p = filedialog.askopenfilename()
        if p:
            set_picked(p)

    def pick_dir():
        p = filedialog.askdirectory()
        if p:
            set_picked(p)

    def set_picked(p):
        picked.set(p)
        shown_path.config(text=visible(Path(p).as_posix()))
        run_button.config(state="normal")

    file_button = MoonButton(top, "", command=pick_file)
    file_button.pack(side="left")
    dir_button = MoonButton(top, "", command=pick_dir)
    dir_button.pack(side="left", padx=(6, 10))
    run_button = MoonButton(top, "", state="disabled")
    run_button.pack(side="left")
    settings_button = MoonButton(top, "")
    settings_button.pack(side="right")
    shown_path.pack(side="left", padx=10)

    status = ttk.Label(root, text="", padding=(10, 0), style="Status.TLabel")
    status.pack(fill="x")

    # --- 中: 一覧 / 下: 分解結果(どちらもまるいガラス板の中) -----------------
    panes = ttk.PanedWindow(root, orient="vertical")
    panes.pack(fill="both", expand=True, padx=10, pady=10)

    tree_card = Card(panes)
    panes.add(tree_card, weight=1)
    tree = ttk.Treeview(tree_card.inner, columns=COLUMNS, show="headings", height=8)
    for name, width, anchor in (
        ("no", 50, "e"), ("kind", 60, "w"), ("bytes", 90, "e"), ("notes", 380, "w"), ("source", 320, "w"),
    ):
        tree.column(name, width=width, anchor=anchor, stretch=(name in ("notes", "source")))
    tree.pack(fill="both", expand=True)

    body_card = Card(panes)
    panes.add(body_card, weight=3)
    bar = tk.Frame(body_card.inner, bg=PANEL)
    bar.pack(fill="x")
    view_button = MoonButton(bar, "", state="disabled", bg=PANEL, height=28)
    view_button.pack(side="left", pady=(0, 6))
    body = tk.Text(body_card.inner, wrap="none", font=body_font(), state="disabled",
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

    # --- 文言(言語の設定に従う。道具の出力そのものは訳さない) -----------------
    def relabel():
        L = lang()
        file_button.config(text=tr(L, "pick_file"))
        dir_button.config(text=tr(L, "pick_dir"))
        run_button.config(text=tr(L, "run"))
        settings_button.config(text=tr(L, "settings"))
        view_button.config(text=tr(L, "open_view"))
        if not picked.get():
            shown_path.config(text=tr(L, "pick_hint"))
        for name in COLUMNS:
            tree.heading(name, text=tr(L, "col_" + name))
        paint_sky()

    # --- 設定 -----------------------------------------------------------------
    def apply_settings(new):
        settings.update(new)
        theme.save_settings(settings)
        body.config(font=body_font())
        _frost(root, settings["frost"])
        if frost_layers:
            frost_layers.set_strength(settings["frost"])
        relabel()
        rebuild_sky()

    settings_button.config(command=lambda: SettingsDialog(root, settings, apply_settings))

    # --- 処理(別スレッド)。画面には queue 経由でだけ知らせる -----------------
    def work(path):
        try:
            manifest, run_dir = intake.take(path, "work")
            box, box_note = sandbox.open_box(run_dir)  # CLI と同じ檻(作れない環境では「なし」と明記)
            total = len(manifest)
            done = []
            try:
                for i, item in enumerate(manifest, start=1):
                    allowed = worker.time_allowed(item)
                    q.put(("status", tr(lang(), "checking", i=i, n=total, b=item["bytes"], s=allowed)))
                    done.append(worker.run_apart(item, timeout=None, box=box))
            finally:
                if box is not None:
                    box.close()
            # 電力の行は子を起こし終えてから確定する（檻の行の流用はしない。#63）
            text = cli.format_manifest(done, run_dir, box_note, sandbox.power_note(box))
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
        status.config(text=tr(lang(), "working"))
        threading.Thread(target=work, args=(picked.get(),), daemon=True).start()

    run_button.config(command=start)

    def finish(manifest, run_dir, manifest_text):
        state["manifest"] = manifest
        for i, item in enumerate(manifest, start=1):
            tree.insert("", "end", iid=str(i - 1), values=item_row(i, item))
        # manifest の文面は親が visible() で組んだもの(CLI が標準出力に出すのと同じ)
        show_text(manifest_text)
        status.config(text=tr(lang(), "done", n=len(manifest), d=visible(Path(run_dir).as_posix())))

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
                    status.config(text=tr(lang(), "error", e=visible(rest[0])))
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
        show_text(item_text(item, lang()))
        view_button.config(state=("normal" if "view_file" in item else "disabled"))

    def open_view():
        item = selected_item()
        if item is not None and "view_file" in item:
            # ビューは道具が自前で組んだ不活性な HTML(#7)。場所は親が確定した書き出し先
            webbrowser.open(Path(str(item["view_file"])).resolve().as_uri())

    tree.bind("<<TreeviewSelect>>", on_select)
    view_button.config(command=open_view)

    relabel()
    sky_tick()

    if argv:
        set_picked(argv[0])
        start()  # パス付きで起動されたら、選ぶ手間を飛ばしてすぐほどく

    root.after(POLL_MS, poll)
    root.mainloop()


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
    style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=INK, arrowcolor=DIM)
    style.configure("TSpinbox", fieldbackground=PANEL, background=PANEL, foreground=INK, arrowcolor=DIM)
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=PANEL, troughcolor=NIGHT, borderwidth=0, arrowcolor=DIM)


if __name__ == "__main__":
    main()
