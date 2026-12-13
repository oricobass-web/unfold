"""画面の部品係（#70）: まるいボタン・まるいガラス板・設定の窓。

tkinter は import せず、作る側（gui.main）から受け取る。import しただけでは
画面の部品に触らないので、画面の無い環境（CI）でも読み込める。
"""

from unfold import gui_theme as theme
from unfold.gui_theme import ACCENT, DIM, EDGE, INK, MUTE, NIGHT, PANEL, SELECT, tr


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """角のまるい長方形を Canvas に描く（smooth な多角形で近似）。"""
    pts = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
    return canvas.create_polygon(pts, smooth=True, **kw)


def make_parts(tk, ttk, tkfont):
    """tkinter を受け取って、部品の類を返す。"""

    class MoonButton(tk.Canvas):
        """まるい縁のボタン。ttk のボタンは角が四角いままなので、丸い枠を自前で描く（見た目だけ）。
        呼び口（config の state / command / text）は ttk.Button に合わせてある。"""

        def __init__(self, master, text, command=None, state="normal", bg=NIGHT, height=32):
            self._ready = False
            super().__init__(master, height=height, bg=bg, highlightthickness=0)
            self._h_ = height
            self._text, self._cmd, self._state, self._hover = text, command, state, False
            self._ready = True
            self._fit()
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
            self.bind("<Button-1>", self._click)
            self._draw()

        def _fit(self):
            f = tkfont.nametofont("TkDefaultFont")
            self._w_ = f.measure(self._text) + 30
            super().configure(width=self._w_)

        def _set_hover(self, on):
            self._hover = on
            self._draw()

        def _click(self, _e):
            if self._state == "normal" and self._cmd:
                self._cmd()

        def _draw(self):
            self.delete("all")
            usable = self._state == "normal"
            chip = theme.CHIP
            base = chip["base_hover"] if (self._hover and usable) else chip["base"]
            gloss = chip["gloss_hover"] if (self._hover and usable) else chip["gloss"]
            w, h = self._w_, self._h_
            r = h // 2 - 2
            # ガラス片の浮き彫り: 地 → 上半分のほのかな光 → 上の縁のハイライト線
            round_rect(self, 2, 2, w - 2, h - 2, r,
                       fill=base, outline=chip["edge"] if usable else "#232c55")
            if usable:
                round_rect(self, 4, 4, w - 4, int(h * 0.55), max(r - 3, 3), fill=gloss, outline="")
                self.create_line(r + 3, 4, w - r - 3, 4, fill=chip["shine"])
            self.create_text(w / 2, h / 2, text=self._text,
                             fill=ACCENT if usable else MUTE)

        def config(self, **kw):
            if not self._ready:
                return super().configure(**kw)
            if "state" in kw:
                self._state = kw.pop("state")
            if "command" in kw:
                self._cmd = kw.pop("command")
            if "text" in kw:
                self._text = kw.pop("text")
                self._fit()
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
            r = self._radius
            self._c.delete("card")
            round_rect(self._c, 1, 1, w - 1, h - 1, r, fill=PANEL, outline=EDGE, tags="card")
            # 上の縁のハイライト線(ガラス片の浮き彫り)
            self._c.create_line(r + 2, 3, w - r - 2, 3, fill=theme.CHIP["shine"], tags="card")
            self._c.tag_lower("card")
            self._c.coords(self._win, self._pad, self._pad)
            self._c.itemconfigure(self._win, width=max(w - 2 * self._pad, 10), height=max(h - 2 * self._pad, 10))

    class SettingsDialog(tk.Toplevel):
        """設定の窓。選んで「保存」で on_save(新しい設定) を呼ぶ。検証は gui_theme.load_settings と同じ側に倒す
        （おかしな値は既定へ）。"""

        def __init__(self, master, settings, on_save):
            super().__init__(master, bg=NIGHT)
            lang = settings["language"]
            self.title(tr(lang, "set_title"))
            self.resizable(False, False)
            self._on_save = on_save
            body = tk.Frame(self, bg=NIGHT, padx=14, pady=12)
            body.pack(fill="both", expand=True)

            def label(row, key):
                lb = tk.Label(body, text=tr(lang, key), bg=NIGHT, fg=INK, anchor="w")
                lb.grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))

            # 言語
            label(0, "set_lang")
            self._langs = [("ja", "日本語"), ("en", "English")]
            self._lang = ttk.Combobox(body, state="readonly", width=24,
                                      values=[name for _code, name in self._langs])
            self._lang.current([c for c, _n in self._langs].index(lang))
            self._lang.grid(row=0, column=1, sticky="we", pady=4)

            # フォントと大きさ
            label(1, "set_font")
            families = sorted(set(tkfont.families()))
            self._font = ttk.Combobox(body, width=24, values=[tr(lang, "font_default")] + families)
            self._font.set(settings["font_family"] or tr(lang, "font_default"))
            self._font.grid(row=1, column=1, sticky="we", pady=4)
            label(2, "set_size")
            self._size = ttk.Spinbox(body, from_=6, to=32, width=6)
            self._size.set(settings["font_size"])
            self._size.grid(row=2, column=1, sticky="w", pady=4)

            # 透け具合
            label(3, "set_frost")
            self._frosts = [(k, tr(lang, "frost_" + k)) for k in theme.FROST_PRESETS]
            self._frost = ttk.Combobox(body, state="readonly", width=24,
                                       values=[name for _k, name in self._frosts])
            self._frost.current([k for k, _n in self._frosts].index(settings["frost"]))
            self._frost.grid(row=3, column=1, sticky="we", pady=4)

            # 空
            label(4, "set_sky")
            self._skies = [("auto", tr(lang, "sky_auto"))] + [(s, tr(lang, "season_" + s)) for s in theme.SEASONS]
            self._sky = ttk.Combobox(body, state="readonly", width=24,
                                     values=[name for _k, name in self._skies])
            self._sky.current([k for k, _n in self._skies].index(settings["sky"]))
            self._sky.grid(row=4, column=1, sticky="we", pady=4)

            note = tk.Label(body, text=tr(lang, "set_note"), bg=NIGHT, fg=DIM, anchor="w")
            note.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 2))
            save = MoonButton(body, tr(lang, "set_save"), command=self._save, bg=NIGHT, height=30)
            save.grid(row=6, column=1, sticky="e", pady=(6, 0))
            self._settings = settings
            self._lang_default_font_label = tr(lang, "font_default")

        def _save(self):
            s = dict(self._settings)
            s["language"] = self._langs[self._lang.current()][0]
            family = self._font.get().strip()
            s["font_family"] = "" if family in ("", self._lang_default_font_label) else family
            try:
                size = int(self._size.get())
                if 6 <= size <= 32:
                    s["font_size"] = size
            except ValueError:
                pass
            s["frost"] = self._frosts[self._frost.current()][0]
            s["sky"] = self._skies[self._sky.current()][0]
            self._on_save(s)
            self.destroy()

    return MoonButton, Card, SettingsDialog
