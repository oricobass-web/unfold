"""画面（GUI）。cli と同じ「呼ぶだけの係」で、処理は書かない（#70）。

Python 標準の tkinter の薄い前面。処理は cli と同じ道筋
（intake → worker の小部屋 → cli.format_manifest）をそのまま通し、
保存される出力（写し・manifest.txt・text・HTML）も CLI と同じになる。

守りも既存の出口を使い回す:
- 画面に出す入力由来の文字は、出す直前に親が可視化する（visible / defuse。#35 子の報告を信じない）
- 端末用の色装飾（ANSI）は使わない。tkinter は制御文字を「実行」しないが、素の文字のまま出す
- tkinter は main() の中でだけ読み込む。import gui だけでは画面の部品に触らず、
  画面の無い環境（CI）でも表示用の整形の試験が回る

この一枚に入れないもの（要るなら次の issue）: --work / --max-bytes / --timeout の設定、
結果の検索・並べ替え、ドラッグ＆ドロップ（標準の tkinter に無い）。
"""

import queue
import threading
import webbrowser
from pathlib import Path

import cli
import intake
import worker
from render import defuse, visible

POLL_MS = 100  # 別スレッドからの知らせを拾う間隔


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


def main():
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("unfold")
    root.geometry("980x680")

    q = queue.Queue()
    state = {"manifest": [], "running": False}

    # --- 上: 入力の選択と実行 -------------------------------------------------
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    picked = tk.StringVar(value="")
    shown_path = ttk.Label(top, text="（ファイルかフォルダを選ぶ）")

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
    run_button = ttk.Button(top, text="ほどく", state="disabled")
    run_button.pack(side="left")
    shown_path.pack(side="left", padx=8)

    status = ttk.Label(root, text="", padding=(8, 0))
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
    view_button = ttk.Button(bar, text="ビューをブラウザで開く", state="disabled")
    view_button.pack(side="left", pady=(0, 4))
    body = tk.Text(bottom, wrap="none", font="TkFixedFont", state="disabled")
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

    root.after(POLL_MS, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
