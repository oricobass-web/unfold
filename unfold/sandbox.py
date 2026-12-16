"""檻: 読み係の子プロセスを、OS の砂箱の中で動かす（issue #6 の一枚目）。

目的は、細工されたファイルが読み処理の穴を突いて何かが走っても、被害を箱の外に
波及させないこと。箱は「読み係のスクリプトを実行するための環境」で、親が許すのは
三か所だけ——python の場所（読むだけ）・unfold のソース（読むだけ）・その実行の
保存先 work/<時刻>/（ここだけ書ける。写しもここに在る）。通信の権限は与えない。

いま作れるのは Windows の AppContainer（OS 組み込み。追加インストール・管理者権限なし）。
他の OS はまだ無い: open_box は (None, 理由) を返し、呼び手（cli・gui）が
「砂箱: なし」を一覧に明記する（黙って守りを落とさない）。疑似的な隔離は #6 の二枚目。

決めごと（issue #6 のコメント参照、2026-12-13 に K と合意）:
- ACL（ファイルの許可）は毎回足して、終わったら消す。足すのは箱専用の SID への
  読み取りだけ（保存先だけ変更）。環境に痕を残さない
- venv の python.exe は本体を起こし直す仕掛けで、箱の中では使えない。本体の python を
  直接 -I で起こす（unfold は外部ライブラリ無しなので venv は要らない）
- 親子の受け渡しは、継がせたハンドル経由の JSON だけ（ファイルの許可とは別枠）。
  worker はこの係を知らず、「箱」を渡されたら run_worker を呼ぶだけ
- 時間切れは subprocess.TimeoutExpired で言う（worker の既存の受けに合わせる）
- 同じ親プロセスの檻は一つ。プロファイル名に親の pid を入れ、他のプロセスと混ざらない
"""

import ctypes as ct
import os
import subprocess
import sys
import threading
from pathlib import Path

from ctypes import wintypes as wt  # Linux でも import できる（使うのは win32 のときだけ）

if sys.platform == "win32":
    import msvcrt
else:
    msvcrt = None  # この係は Windows 以外では open_box が None を返すだけ。import は通るようにする

_HERE = Path(__file__).resolve().parent

_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_NO_WINDOW = 0x08000000
_ATTR_SECURITY_CAPABILITIES = 0x00020009
_STARTF_USESTDHANDLES = 0x00000100
_HANDLE_FLAG_INHERIT = 0x00000001
_WAIT_TIMEOUT = 0x00000102
_STILL_ACTIVE = 259
_ALREADY_EXISTS_HR = 0x800700B7

# 電力の絞りの解除（#63、設計図 issue-63-worker-power 版 1）
_PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS の ProcessPowerThrottling
_POWER_THROTTLING_CURRENT_VERSION = 1
_POWER_THROTTLING_EXECUTION_SPEED = 0x1


class _POWER_THROTTLING_STATE(ct.Structure):
    _fields_ = [("Version", wt.ULONG), ("ControlMask", wt.ULONG), ("StateMask", wt.ULONG)]


class _SECURITY_ATTRIBUTES(ct.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ct.c_void_p),
                ("bInheritHandle", wt.BOOL)]


class _SECURITY_CAPABILITIES(ct.Structure):
    _fields_ = [("AppContainerSid", ct.c_void_p), ("Capabilities", ct.c_void_p),
                ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]


class _STARTUPINFOW(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
                ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ct.c_void_p), ("hStdInput", wt.HANDLE),
                ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]


class _STARTUPINFOEXW(ct.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ct.c_void_p)]


class _PROCESS_INFORMATION(ct.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


def _base_python():
    """venv の迂回を外した、本体の python.exe の場所。"""
    base = getattr(sys, "_base_executable", None) or sys.executable
    return Path(base)


def _release_throttle(kernel, hprocess):
    """子プロセスひとつを、Windows の電力の絞りから外すよう OS に頼む。成否を返す。

    裏で動く読み係は、重い計算を数秒続けると省電力コアへ移されて約 4 分の 1 の
    速さになり、時間切れに近づく（#63 の実測）。親が、作った子のハンドルに対して
    「この子の実行速度は絞らないで」とだけ頼む。変えるのはそれだけ——親自身・
    他のプロセス・システムの電源設定・優先度・コアの固定は触らない。

    成功は「設定できた」の意味で、実際の速さや消費電力の保証ではない。失敗
    （API が無い古い Windows・OS の拒否）でも読み取りは檻のまま続ける。
    想定内の失敗だけを False にし、それ以外の例外は隠さず上へ。
    """
    try:
        fn = kernel.SetProcessInformation
    except AttributeError:
        return False  # API 未提供。OS 任せのまま続ける
    fn.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
    fn.restype = wt.BOOL
    state = _POWER_THROTTLING_STATE(
        _POWER_THROTTLING_CURRENT_VERSION, _POWER_THROTTLING_EXECUTION_SPEED, 0)
    try:
        return bool(fn(hprocess, _PROCESS_POWER_THROTTLING,
                       ct.pointer(state), ct.sizeof(state)))
    except OSError:
        return False  # OS が呼び出しを拒んだ。読み取りは続ける


def power_note(box):
    """読み係の電力制御の結果を、一覧のメタ情報に書く一行にする。

    集計は親が数えた box.power_results だけ（子の申告は使わない）。表示の契約:
    全部成功・全部失敗・混在・未試行・対象外が区別できること（設計図 #63 版 1）。
    """
    if box is None:
        return "対象外（檻の無い実行では従来どおり）"
    results = box.power_results
    if not results:
        return "未試行（檻の中の読み係を起動していない）"
    ok = sum(1 for r in results if r)
    ng = len(results) - ok
    if ng == 0:
        return f"解除を設定した（{ok} 件。実際の速さの保証ではない）"
    if ok == 0:
        return f"解除を設定できず、OS 任せで動かした（{ng} 件）"
    return f"解除の設定が混在: 成功 {ok} 件・失敗 {ng} 件"


class Box:
    """AppContainer の檻ひとつ。open_box で作り、close で畳む（ACL も消す）。"""

    def __init__(self, run_dir):
        self._kernel = ct.WinDLL("kernel32", use_last_error=True)
        self._userenv = ct.WinDLL("userenv", use_last_error=True)
        self._advapi = ct.WinDLL("advapi32", use_last_error=True)
        self._name = f"unfold.box.{os.getpid()}"
        self._sid = None
        self._sid_str = None
        self._granted = []  # icacls で足した場所（close で消す）
        self._folder_granted = []  # フォルダ一枚だけ足した場所（close で ACE を抜く）
        self._python = _base_python()
        self.power_results = []  # 子ごとの電力の絞りの解除の成否（親が数える。#63）
        self._setup(Path(run_dir))

    # --- 檻の組み立てと片付け ---

    def _setup(self, run_dir):
        sid = ct.c_void_p()
        hr = self._userenv.CreateAppContainerProfile(
            self._name, "unfold box", "unfold の読み係の檻", None, 0, ct.byref(sid))
        if hr != 0:
            if (hr & 0xFFFFFFFF) != _ALREADY_EXISTS_HR:
                raise OSError(f"プロファイルが作れない（hr={hr & 0xFFFFFFFF:#010x}）")
            hr = self._userenv.DeriveAppContainerSidFromAppContainerName(
                self._name, ct.byref(sid))
            if hr != 0:
                raise OSError(f"SID が取れない（hr={hr & 0xFFFFFFFF:#010x}）")
        self._sid = sid
        p = ct.c_wchar_p()
        if not self._advapi.ConvertSidToStringSidW(sid, ct.byref(p)):
            raise OSError("SID が文字にできない")
        self._sid_str = p.value
        self._kernel.LocalFree(p)

        prefix = self._python.parent
        try:
            # 読むだけ: python の場所（本体・DLL・標準ライブラリ）と unfold のソース。
            # 場所ごとの指定にして、要らない木へ継承を撒き散らさない。unfold は外部
            # ライブラリ無しなので site-packages は許さない。フォルダ一枚だけの付与は
            # _grant_folder_only（icacls だと conda の根で片道 10 秒歩くため）
            self._grant_folder_only(str(prefix))
            self._grant(str(self._python), "(RX)")
            self._grant(str(prefix / "*.dll"), "(RX)")
            lib = prefix / "Lib"
            if lib.is_dir():
                self._grant_folder_only(str(lib))
                self._grant(str(lib / "*.py"), "(RX)")
                for d in sorted(lib.iterdir()):
                    if d.is_dir() and d.name != "site-packages":
                        self._grant(str(d), "(OI)(CI)(RX)")
            dlls = prefix / "DLLs"
            if dlls.is_dir():
                self._grant(str(dlls), "(OI)(CI)(RX)")
            # unfold パッケージと、その親（リポジトリの根か site-packages）。親は
            # 子の import が unfold パッケージを見つけるための一覧だけ（歩き直さない付与）
            self._grant_folder_only(str(_HERE.parent))
            self._grant(str(_HERE), "(RX)")
            self._grant(str(_HERE / "*.py"), "(RX)")
            # 書けるのはこの実行の保存先だけ（写しを読むのも、text と HTML を書くのもここ）
            self._grant(str(run_dir), "(OI)(CI)(M)")
        except OSError:
            self.close()
            raise

    def _grant(self, path, perm):
        r = subprocess.run(["icacls", path, "/grant", f"*{self._sid_str}:{perm}"],
                           capture_output=True)
        if r.returncode != 0:
            raise OSError(f"許可が足せない: {path}")
        self._granted.append(path)

    # --- フォルダ一枚だけの付与（継承の歩き直しをしない） -------------------
    # icacls（SetNamedSecurityInfo）は DACL を変えるたびに配下全部を歩いて継承を
    # 計算し直す。conda の根だと一回 10 秒。フォルダ一枚に非継承の ACE を足すだけなら
    # 古い SetFileSecurityW が歩かないので、そちらで自前に行う。

    _DACL_INFORMATION = 0x00000004
    _ACL_REVISION = 2
    _READ_EXECUTE = 0x001200A9  # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE

    def _read_dacl(self, path):
        """path の素の DACL のバイト列（セキュリティ記述子ごと）を返す。"""
        needed = wt.DWORD(0)
        self._advapi.GetFileSecurityW(path, self._DACL_INFORMATION, None, 0, ct.byref(needed))
        buf = ct.create_string_buffer(needed.value)
        if not self._advapi.GetFileSecurityW(path, self._DACL_INFORMATION, buf,
                                             needed, ct.byref(needed)):
            raise OSError(f"DACL が読めない: {path}")
        return buf

    def _rewrite_dacl(self, path, keep_sid, add_sid):
        """path の DACL を書き直す。keep_sid が None なら自分の SID の ACE を除き、
        add_sid があれば非継承の読み取り ACE を足す。歩き直しはしない。"""
        sd = self._read_dacl(path)
        present, defaulted = wt.BOOL(), wt.BOOL()
        dacl = ct.c_void_p()
        if not self._advapi.GetSecurityDescriptorDacl(sd, ct.byref(present),
                                                      ct.byref(dacl), ct.byref(defaulted)):
            raise OSError(f"DACL が取り出せない: {path}")
        count = ct.cast(dacl, ct.POINTER(wt.WORD * 4)).contents[2] if dacl else 0  # ACL.AceCount
        size = 1024
        for i in range(count):
            pace = ct.c_void_p()
            if self._advapi.GetAce(dacl, i, ct.byref(pace)):
                size += ct.cast(pace, ct.POINTER(wt.WORD * 2)).contents[1]  # AceSize
        if add_sid is not None:
            size += 16 + self._advapi.GetLengthSid(add_sid)
        new_acl = ct.create_string_buffer(size)
        if not self._advapi.InitializeAcl(new_acl, size, self._ACL_REVISION):
            raise OSError(f"ACL が作れない: {path}")
        for i in range(count):
            pace = ct.c_void_p()
            if not self._advapi.GetAce(dacl, i, ct.byref(pace)):
                continue
            ace_sid = ct.c_void_p(pace.value + 8)  # ACCESS_ALLOWED_ACE.SidStart の場所
            if keep_sid is None and self._advapi.EqualSid(ace_sid, self._sid):
                continue  # 自分が足した ACE を除く
            ace_size = ct.cast(pace, ct.POINTER(wt.WORD * 2)).contents[1]
            if not self._advapi.AddAce(new_acl, self._ACL_REVISION, 0xFFFFFFFF, pace, ace_size):
                raise OSError(f"ACE が写せない: {path}")
        if add_sid is not None:
            if not self._advapi.AddAccessAllowedAce(new_acl, self._ACL_REVISION,
                                                    self._READ_EXECUTE, add_sid):
                raise OSError(f"ACE が足せない: {path}")
        new_sd = ct.create_string_buffer(40)  # SECURITY_DESCRIPTOR_MIN_LENGTH 以上
        if not (self._advapi.InitializeSecurityDescriptor(new_sd, 1)
                and self._advapi.SetSecurityDescriptorDacl(new_sd, True, new_acl, False)
                and self._advapi.SetFileSecurityW(path, self._DACL_INFORMATION, new_sd)):
            raise OSError(f"DACL が書けない: {path}")

    def _grant_folder_only(self, path):
        self._rewrite_dacl(path, keep_sid=True, add_sid=self._sid)
        self._folder_granted.append(path)

    def close(self):
        """足した ACL を消し、プロファイルを畳む。二度呼ばれても平気。"""
        for path in self._granted:
            subprocess.run(["icacls", path, "/remove", f"*{self._sid_str}"],
                           capture_output=True)
        self._granted = []
        for path in self._folder_granted:
            try:
                self._rewrite_dacl(path, keep_sid=None, add_sid=None)  # 自分の ACE を抜く
            except OSError:
                pass  # 消せなくても止まらない（読み取りだけの ACE が残るのみ）
        self._folder_granted = []
        if self._sid is not None:
            self._userenv.DeleteAppContainerProfile(self._name)
            self._advapi.FreeSid(self._sid)
            self._sid = None

    # --- 子の起動 ---

    def _pipe(self, parent_keeps_read):
        sa = _SECURITY_ATTRIBUTES(ct.sizeof(_SECURITY_ATTRIBUTES), None, True)
        r, w = wt.HANDLE(), wt.HANDLE()
        if not self._kernel.CreatePipe(ct.byref(r), ct.byref(w), ct.byref(sa), 0):
            raise OSError("パイプが作れない")
        keep = r if parent_keeps_read else w
        self._kernel.SetHandleInformation(keep, _HANDLE_FLAG_INHERIT, 0)
        return r, w

    def run_worker(self, input_text, timeout):
        """worker.py を檻の中で起こし、(exit code, stdout の文字) を返す。

        時間切れは subprocess.TimeoutExpired。起こせなかったときは exit -1 扱い。
        stdout は UTF-8 として読み、読めないバイトは置換文字（親の従来の受けと同じ）。
        """
        argv = f'"{self._python}" -I "{_HERE / "worker.py"}"'
        in_r, in_w = self._pipe(parent_keeps_read=False)
        out_r, out_w = self._pipe(parent_keeps_read=True)
        err_r, err_w = self._pipe(parent_keeps_read=True)

        sc = _SECURITY_CAPABILITIES(self._sid, None, 0, 0)
        size = ct.c_size_t(0)
        self._kernel.InitializeProcThreadAttributeList(None, 1, 0, ct.byref(size))
        attrs = ct.create_string_buffer(size.value)
        if not self._kernel.InitializeProcThreadAttributeList(attrs, 1, 0, ct.byref(size)):
            raise OSError("属性リストが作れない")
        try:
            if not self._kernel.UpdateProcThreadAttribute(
                    attrs, 0, ct.c_size_t(_ATTR_SECURITY_CAPABILITIES),
                    ct.byref(sc), ct.c_size_t(ct.sizeof(sc)), None, None):
                raise OSError("檻の属性が付けられない")
            six = _STARTUPINFOEXW()
            six.StartupInfo.cb = ct.sizeof(_STARTUPINFOEXW)
            six.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            six.StartupInfo.hStdInput = in_r
            six.StartupInfo.hStdOutput = out_w
            six.StartupInfo.hStdError = err_w
            six.lpAttributeList = ct.cast(attrs, ct.c_void_p)
            pi = _PROCESS_INFORMATION()
            ok = self._kernel.CreateProcessW(
                None, argv, None, None, True,
                _EXTENDED_STARTUPINFO_PRESENT | _CREATE_NO_WINDOW,
                None, str(_HERE), ct.byref(six.StartupInfo), ct.byref(pi))
            # 子側のハンドルは親ではもう用無し。閉じないと子の終わりが EOF にならない
            for h in (in_r, out_w, err_w):
                self._kernel.CloseHandle(h)
            if not ok:
                for h in (in_w, out_r, err_r):
                    self._kernel.CloseHandle(h)
                return -1, ""

            # 作れた子をすぐ電力の絞りから外す（#63）。入力を渡すより前・一回だけ。
            # 失敗しても読み取りは檻のまま続け、成否は一覧のメタ情報の集計に出す
            self.power_results.append(_release_throttle(self._kernel, pi.hProcess))

            # 受け渡しは別糸で: stdin を書き切るのと、stderr を読み捨てるのが詰まらないように
            def feed():
                try:
                    fd = msvcrt.open_osfhandle(in_w.value, 0)
                    with os.fdopen(fd, "wb") as f:
                        f.write(input_text.encode("utf-8"))
                except OSError:
                    pass

            drained = {}

            def drain(handle, key):
                try:
                    fd = msvcrt.open_osfhandle(handle.value, os.O_RDONLY)
                    with os.fdopen(fd, "rb") as f:
                        drained[key] = f.read()
                except OSError:
                    drained[key] = b""

            threads = [threading.Thread(target=feed, daemon=True),
                       threading.Thread(target=drain, args=(out_r, "out"), daemon=True),
                       threading.Thread(target=drain, args=(err_r, "err"), daemon=True)]
            for t in threads:
                t.start()

            wait = self._kernel.WaitForSingleObject(pi.hProcess, int(timeout * 1000))
            timed_out = wait == _WAIT_TIMEOUT
            if timed_out:
                self._kernel.TerminateProcess(pi.hProcess, 1)
                self._kernel.WaitForSingleObject(pi.hProcess, 10_000)
            code = wt.DWORD()
            self._kernel.GetExitCodeProcess(pi.hProcess, ct.byref(code))
            self._kernel.CloseHandle(pi.hProcess)
            self._kernel.CloseHandle(pi.hThread)
            for t in threads:
                t.join(timeout=10)
            if timed_out:
                raise subprocess.TimeoutExpired("unfold-box", timeout)
            return code.value, drained.get("out", b"").decode("utf-8", errors="replace")
        finally:
            self._kernel.DeleteProcThreadAttributeList(attrs)


def open_box(run_dir):
    """檻を用意する。(Box か None, 一覧に明記する言葉) を返す。

    作れない環境でも道具は従来どおり動く。その代わり「砂箱: なし」が一覧に出る。
    """
    if sys.platform != "win32":
        return None, "なし（この OS ではまだ作れない。従来どおり子プロセスのみ）"
    if not _base_python().is_file():
        return None, "なし（本体の python が見つからない。従来どおり子プロセスのみ）"
    try:
        box = Box(run_dir)
    except OSError as e:
        return None, f"なし（作れなかった: {e}。従来どおり子プロセスのみ）"
    return box, "AppContainer（通信は遮断。読み書きは許した場所だけ）"
