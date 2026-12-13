"""窓の範囲だけを写すスクショ道具（Windows 専用、外部ライブラリ無し）。

席（モデル）が GUI の見た目を自分の目で確かめるための開発用の道具。
画面全体は撮らない: 名前で窓を一つに特定し、その矩形だけを写す。
画面は K の私物で、作業の対象はアプリの窓だけ、という床の裏付け
（docs/roles.md、docs/korobicho.md 2026-12-12 の転び）。

使い方:
    python tools/snap_window.py <窓の題名の一部> [-o 出力.png]

- 題名の一部が複数の窓に当たったら、当たった題名を並べて止まる（間違った
  窓を写さないため。候補は当たった分しか出さない）
- 写す前に窓を前面に出す（他の窓が重なったまま写るのを防ぐ）
- PNG は zlib と struct で自前に書く（Pillow 不要）
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import zlib
from pathlib import Path

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as wt

_SRCCOPY = 0x00CC0020
_CAPTUREBLT = 0x40000000  # 層になった窓（UpdateLayeredWindow の層）も写す
_SW_RESTORE = 9
_DWMWA_EXTENDED_FRAME_BOUNDS = 9


def _find_windows(name: str) -> list[tuple[int, str]]:
    """表示中の窓から、題名に name を含むものを (hwnd, 題名) で返す。"""
    user32 = ctypes.windll.user32
    hits: list[tuple[int, str]] = []
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if name.casefold() in title.casefold():
            hits.append((hwnd, title))
        return True

    user32.EnumWindows(proc(_cb), 0)
    return hits


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """窓の見た目の矩形 (left, top, right, bottom)。影は含めない。"""
    rect = wt.RECT()
    try:
        res = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd),
            wt.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0:
            return rect.left, rect.top, rect.right, rect.bottom
    except OSError:
        pass
    ctypes.windll.user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _grab(left: int, top: int, width: int, height: int) -> bytes:
    """画面のその矩形だけを BGRA（上から下、幅×4 バイト刻み）で読む。"""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, width, height)
    try:
        gdi32.SelectObject(mem, bmp)
        ok = gdi32.BitBlt(
            mem, 0, 0, width, height, screen, left, top, _SRCCOPY | _CAPTUREBLT
        )
        if not ok:
            raise OSError("BitBlt に失敗した")

        class _BIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD),
                ("biWidth", wt.LONG),
                ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD),
            ]

        bih = _BIH()
        bih.biSize = ctypes.sizeof(_BIH)
        bih.biWidth = width
        bih.biHeight = -height  # 負にすると上から下の並びで受け取れる
        bih.biPlanes = 1
        bih.biBitCount = 32
        bih.biCompression = 0  # BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        got = gdi32.GetDIBits(mem, bmp, 0, height, buf, ctypes.byref(bih), 0)
        if got != height:
            raise OSError(f"GetDIBits が {got}/{height} 行しか返さなかった")
        return buf.raw
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)


def _write_png(path: Path, width: int, height: int, bgra: bytes) -> None:
    """BGRA を RGB の PNG として書く（zlib と struct だけで）。"""
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # 行のフィルタ: なし
        row = bgra[y * stride : (y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        raw += rgb

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="題名で窓を一つ特定し、その矩形だけを PNG に写す"
    )
    parser.add_argument("name", help="窓の題名の一部（複数に当たると止まる）")
    parser.add_argument(
        "-o", "--out", default="snap.png", help="出力先 PNG（既定: snap.png）"
    )
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("この道具は Windows 専用", file=sys.stderr)
        return 2

    # 物理ピクセルの座標で扱う（拡大率の設定で矩形がずれないように）
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (OSError, AttributeError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (OSError, AttributeError):
            pass

    hits = _find_windows(args.name)
    if not hits:
        print(f"題名に「{args.name}」を含む表示中の窓が無い", file=sys.stderr)
        return 1
    # 題名が完全に同じ窓の群は、同じアプリの層（和紙・ガラスなど）とみなして
    # 矩形の合併を一枚に写す。題名が複数種あるなら別アプリの可能性なので止まる
    titles = {t for _hwnd, t in hits}
    if len(titles) > 1:
        print(f"「{args.name}」は {len(titles)} 種の窓に当たる。絞って:", file=sys.stderr)
        for t in sorted(titles):
            print(f"  - {t}", file=sys.stderr)
        return 1

    title = hits[0][1]
    rects = [_window_rect(hwnd) for hwnd, _t in hits]
    user32 = ctypes.windll.user32
    # 一番大きい窓（本体のはず）を前面に出す
    main_hwnd = max(
        hits, key=lambda h: (lambda r: (r[2] - r[0]) * (r[3] - r[1]))(_window_rect(h[0]))
    )[0]
    if user32.IsIconic(main_hwnd):
        user32.ShowWindow(main_hwnd, _SW_RESTORE)
    user32.SetForegroundWindow(main_hwnd)  # 断られても続ける（最善努力）
    time.sleep(0.4)

    rects = [_window_rect(hwnd) for hwnd, _t in hits]  # 前面に出した後で取り直す
    left = min(r[0] for r in rects)
    top = min(r[1] for r in rects)
    right = max(r[2] for r in rects)
    bottom = max(r[3] for r in rects)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        print(f"窓の矩形がおかしい: {(left, top, right, bottom)}", file=sys.stderr)
        return 1

    out = Path(args.out)
    _write_png(out, width, height, _grab(left, top, width, height))
    print(f"{out.resolve()}（{width}x{height}、窓「{title}」の矩形だけ）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
