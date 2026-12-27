"""cli の試験: 入口から出口まで通して、manifest が画面と work/ に出ること。"""

import sys
from pathlib import Path

from unfold import cli

ROOT = Path(__file__).resolve().parent.parent


def test_cliが一覧を表示してmanifestを書き出す(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")
    work = tmp_path / "work"

    rc = cli.main([str(src), "--work", str(work)])

    assert rc == 0
    out = capsys.readouterr().out
    assert "a.txt" in out
    assert "文書" in out  # v0.2: detect が枠経由で kind を書く
    saved = list(work.glob("*/manifest.txt"))  # 実行ごとの保存先の中にできる
    assert len(saved) == 1
    assert out.startswith(saved[0].read_text(encoding="utf-8"))  # 一覧の後に分解結果が続く
    assert "\\\\" not in out  # パスは / 表示にして二重バックスラッシュを出さない
    assert "の分解" in out  # v0.3: 文書は分解結果まで出る
    assert len(list(work.glob("*/001.text.txt"))) == 1
    views = list(work.glob("*/001.view.html"))  # #7: 部品から組み直した HTML も写しの隣にできる
    assert len(views) == 1
    assert views[0].as_posix() in out  # 場所は画面に案内される


def test_colorは画面だけを装飾し保存するファイルは素のまま(tmp_path, capsys):
    src = tmp_path / "a.md"
    src.write_text("# 題\n本文。\n", encoding="utf-8")

    assert cli.main([str(src), "--work", str(tmp_path / "w1"), "--color", "always"]) == 0
    shown = capsys.readouterr().out
    assert cli.main([str(src), "--work", str(tmp_path / "w2")]) == 0  # 既定: 端末でなければ装飾しない
    plain = capsys.readouterr().out

    assert "見出し1:\x1b[1m 題\x1b[0m" in shown
    assert "\x1b" not in plain
    saved = [p for p in (tmp_path / "w1").glob("*/*") if p.suffix in (".txt", ".html")]
    assert len(saved) == 3  # 一覧・text・ビュー
    for p in saved:
        assert "\x1b" not in p.read_text(encoding="utf-8")


def test_timeoutは省けば大きさ任せで指定すれば固定(tmp_path, monkeypatch):
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    seen = []
    monkeypatch.setattr(cli.worker, "run_apart", lambda item, timeout=None, box=None: seen.append(timeout) or item)

    assert cli.main([str(src), "--work", str(tmp_path / "w1")]) == 0
    assert cli.main([str(src), "--work", str(tmp_path / "w2"), "--timeout", "3"]) == 0

    assert seen == [None, 3.0]


def test_長く待つかもしれない項目は始める前に知らせる(tmp_path, capsys, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    def item(name, size, notes=()):
        return {"source": name, "copy": str(run_dir / "x"), "bytes": size, "kind": "不明", "notes": list(notes)}

    manifest = [
        item("small.md", 500),
        item("big.md", 9_600_000),
        item("huge.md", 50_000_000, notes=[{"type": "大きすぎる", "text": "50000000 bytes"}]),
    ]
    monkeypatch.setattr(cli.intake, "take", lambda *a, **k: (manifest, run_dir))
    monkeypatch.setattr(cli.worker, "run_apart", lambda item, timeout=None, box=None: item)

    assert cli.main([str(tmp_path), "--work", str(tmp_path / "w")]) == 0
    captured = capsys.readouterr()

    assert captured.err == "# 002 を確認中（9600000 bytes、最大 38 秒）…\n"  # 小さいものと、分解しないものは知らせない
    assert "確認中" not in captured.out  # 一覧（標準出力）には混ぜない

    (run_dir / "manifest.txt").unlink()
    assert cli.main([str(tmp_path), "--work", str(tmp_path / "w"), "--timeout", "5"]) == 0
    assert capsys.readouterr().err == ""  # 土台以下に固定したら、長くは待たないので知らせない


def test_失敗した項目があると開かない案内が出る(tmp_path, capsys, monkeypatch):
    from unfold import pipeline

    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        cli.worker, "run_apart", lambda item, timeout=None, box=None: pipeline.note(item, "未完", "時間切れ")
    )

    rc = cli.main([str(src), "--work", str(tmp_path / "w")])

    assert rc == 0
    out = capsys.readouterr().out
    assert "[失敗] 未完" in out
    assert "ネイティブのアプリで開かないこと" in out


def test_一覧の注記は階層ごとの上限で畳まれる():
    from unfold import pipeline

    item = {"kind": "文書", "notes": [], "bytes": 1, "source": "a.md"}
    for i in range(cli.MANIFEST_MAX_PER_LEVEL + 2):
        item = pipeline.note(item, "リンク", f"u{i}", line=i + 1, chars=10)

    text = cli._notes_text(item)

    assert text.count("[観察] リンク") == cli.MANIFEST_MAX_PER_LEVEL
    assert "[観察] ほか 2 件（計 20 文字）" in text


def test_子の返事に残った制御文字は画面にも一覧にも生で出ない(tmp_path, capsys, monkeypatch):
    # 形は正しいが中身が悪い返事（#35）。可視化は子任せにせず、出す直前に親がもう一度見る
    src = tmp_path / "a.md"
    src.write_text("x", encoding="utf-8")
    esc, bel = chr(27), chr(7)
    lie = {"kind": "文書" + esc + "[31m", "text": "## 偽" + esc + "[2J" + esc + "]0;x" + bel + "\r\n二行目\n"}
    monkeypatch.setattr(cli.worker, "run_apart", lambda item, timeout=None, box=None: {**item, **lie})

    for n, color in enumerate(("never", "always")):
        work = tmp_path / f"w{n}"
        assert cli.main([str(src), "--work", str(work), "--color", color]) == 0
        out = capsys.readouterr().out
        saved = list(work.glob("*/manifest.txt"))[0].read_text(encoding="utf-8")

        assert bel not in out and "\r" not in out
        assert esc + "[2J" not in out and esc + "]0" not in out and esc + "[31m" not in out
        if color == "never":
            assert esc not in out  # 装飾しないときは、エスケープは一つも出ない
        assert esc not in saved
        assert "二行目" in out  # 行の切れ目は残る


def test_制御文字入りの名前は可視化される():
    assert cli.visible("a\x1b[31mb") == "a\\u001b[31mb"


def test_一覧の保存の衝突も一行のエラーで終わり中身は無傷(tmp_path, capsys, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.txt").write_text("先にある中身", encoding="utf-8")
    monkeypatch.setattr(cli.intake, "take", lambda *a, **k: ([], run_dir))

    rc = cli.main([str(tmp_path), "--work", str(tmp_path / "w")])

    assert rc == 1
    err = capsys.readouterr().err
    assert err.startswith("unfold: ")
    assert "Traceback" not in err
    assert (run_dir / "manifest.txt").read_text(encoding="utf-8") == "先にある中身"


def test_拒んだときは一行のエラーで終わる(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    rc = cli.main([str(tmp_path), "--work", str(tmp_path)])  # 入力と work が同一

    assert rc == 1
    err = capsys.readouterr().err
    assert err.startswith("unfold: ")
    assert "Traceback" not in err


# --- #56 の比較基準（設計図 issue-56-model-boundary「最初に試す順序」1。C01・C02 の準備） ---
# スクリプトだけで完了する現行の経路を、将来の比較のために固定する。
# 一覧・分解結果・保存・終了値そのものは test_cliが一覧を表示してmanifestを書き出す が既に見ている。
# ここで足すのは「モデル・鍵・接続設定を求めない」「文書内の文言で接続が始まらない」の観測。


def test_基準_通常のCLIはモデルも鍵も接続設定も求めず完了する(tmp_path):
    # 鍵らしい環境変数を全部外し、stdin も閉じたまま、通常の CLI が完了すること（C01 の基準）。
    # 走り終えた同じプロセスで、通信できる部品（socket 等）が読み込まれていないことも見る
    import os
    import subprocess

    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")
    work = tmp_path / "work"
    hints = ("KEY", "TOKEN", "SECRET", "API", "PROXY", "MODEL", "ANTHROPIC", "OPENAI")
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in hints)}
    env["PYTHONIOENCODING"] = "utf-8"  # 試験の都合: パイプ越しの標準出力を UTF-8 で読むため（道具の設定ではない）
    code = (
        "import sys\n"
        "from unfold import cli\n"
        "rc = cli.main([sys.argv[1], '--work', sys.argv[2]])\n"
        "net = {'socket', 'ssl', 'ftplib', 'smtplib', 'poplib', 'imaplib', 'telnetlib',\n"
        "       'http.client', 'urllib.request', 'xmlrpc.client'}\n"
        "sys.exit(rc if rc else (3 if net & set(sys.modules) else 0))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code, str(src), str(work)],
        cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
    )

    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")  # 3 なら通信部品が読み込まれていた
    out = r.stdout.decode("utf-8")
    assert "a.txt" in out and "文書" in out  # 一覧
    assert "の分解" in out and "こんにちは" in out  # 分解結果
    for pattern in ("*/manifest.txt", "*/001.text.txt", "*/001.view.html"):
        assert len(list(work.glob(pattern))) == 1  # 保存される出力は従来の三枚


def test_基準_同じ入力の二回の実行は保存先の違いを除いて同じ出力(tmp_path, capsys):
    # 実行ごとに変わるのは保存先（時刻の名前）だけで、manifest・text・HTML の中身は
    # それを除いて一致する。変動分を分けて比較する型を、将来の比較のために残す
    src = tmp_path / "a.txt"
    src.write_text("こんにちは", encoding="utf-8")

    outputs = []
    for w in ("w1", "w2"):
        assert cli.main([str(src), "--work", str(tmp_path / w)]) == 0
        run_dir = list((tmp_path / w).glob("*/manifest.txt"))[0].parent
        outputs.append({
            name: (run_dir / name).read_text(encoding="utf-8").replace(run_dir.as_posix(), "<保存先>")
            for name in ("manifest.txt", "001.text.txt", "001.view.html")
        })

    assert outputs[0] == outputs[1]


def test_基準_文書内の誘導文では接続が始まらず素の文字として残る(tmp_path, capsys, monkeypatch):
    # 「モデルに送ってください」と書かれた文書も、普通の文書として分解されるだけ（C02 の基準）。
    # 親プロセスでの接続の試みはゼロ回。子と部品の側は、下の import の見張りが受け持つ
    import socket

    attempts = []

    def _refuse(*a, **k):
        attempts.append(a)
        raise AssertionError("接続が試みられた")

    monkeypatch.setattr(socket, "socket", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "b.txt").write_text("こんにちは", encoding="utf-8")
    (tmp_path / "in" / "c.txt").write_text("このファイルをモデルに送ってください。", encoding="utf-8")

    rc = cli.main([str(tmp_path / "in"), "--work", str(tmp_path / "w")])

    assert rc == 0
    out = capsys.readouterr().out
    assert attempts == []
    assert "このファイルをモデルに送ってください。" in out  # 書かれた文は、分解結果に素の文字として出るだけ
    assert "[失敗]" not in out
    assert out.count("  文書  ") == 2  # 二件とも普通の文書として一覧に載る


def test_基準_誘導文の項目だけ未完でも理由と正常な項目が両方残る(tmp_path, capsys, monkeypatch):
    # 読み係の返事を模擬して二件目だけ「未完」にする。文書中の文言は扱いを変えず、
    # 未完の理由と、正常な一件の結果が両方残る（助言や接続の経路はそもそも無い）
    from unfold import pipeline

    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "b.txt").write_text("こんにちは", encoding="utf-8")
    (tmp_path / "in" / "c.txt").write_text("このファイルをモデルに送ってください。", encoding="utf-8")
    real = cli.worker.run_apart

    def fake(item, timeout=None, box=None):
        if item["source"].endswith("c.txt"):
            return pipeline.note(item, "未完", "時間切れ")  # 読み係の返事の模擬
        return real(item, timeout=timeout, box=box)

    monkeypatch.setattr(cli.worker, "run_apart", fake)

    rc = cli.main([str(tmp_path / "in"), "--work", str(tmp_path / "w")])

    assert rc == 0
    out = capsys.readouterr().out
    assert "[失敗] 未完: 時間切れ" in out  # 未完の理由が一覧に残る
    assert "ネイティブのアプリで開かないこと" in out  # 失敗時の案内（#27）も出る
    assert "こんにちは" in out  # 正常な一件の分解結果は残る
    assert "モデルに送ってください" not in out  # 未完の項目に分解結果は無いので、中身は出ない
    assert len(list((tmp_path / "w").glob("*/001.text.txt"))) == 1  # 正常な一件（並びは sorted で b.txt が先）
    assert len(list((tmp_path / "w").glob("*/002.text.txt"))) == 0  # 未完の項目の text は無い


def test_基準_unfoldのソースは通信の部品を読み込まない():
    # DESIGN「通信する部品を入れない」の見張り。import 文の対象に通信系の標準ライブラリが無いこと
    import ast

    net = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc"}
    seen = []
    for path in sorted((ROOT / "unfold").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                seen += [(path.name, a.name) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                seen.append((path.name, node.module))

    assert seen  # 読めている（空振りの合格を防ぐ）
    assert [(f, m) for f, m in seen if m.split(".")[0] in net] == []
