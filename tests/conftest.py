"""試験の土台: 試験を回すプロセスを、Windows の「電力の絞り」から外す。

速いコアと省電力コアが混ざった CPU の Windows では、裏で動くプロセス（画面を持たない端末や
自動の席から起動したもの）が重い計算を 3 秒ほど続けると、OS が省電力コアへ移して周波数も
下げる。速さは約 4 分の 1 になる（2026-12-06 に実測。0.5 秒あたりの仕事量が 17,900 → 4,650）。

そうなると、時間を測る試験（tests/test_unclear.py の「量の攻撃でも時間がかからない」）が、
全体で回したときだけ落ちる。単独なら 3 秒に届く前に終わるので通る。測りたいのはコードの
速さで、OS の機嫌ではないので、試験のプロセスだけ絞りから外す。

- 外すのは試験を回しているこのプロセスだけ。道具（cli・worker）の動きは変えない
- Windows 以外や、この仕組みの無い古い Windows では何もしない。失敗しても試験は続ける
"""

import sys


def _opt_out_of_power_throttling():
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class PowerThrottlingState(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS の ProcessPowerThrottling
    EXECUTION_SPEED = 0x1  # 速さの絞りを自分で決める、の印。StateMask を 0 にすると「絞らない」
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetProcessInformation.restype = wintypes.BOOL
        state = PowerThrottlingState(1, EXECUTION_SPEED, 0)
        return bool(
            kernel32.SetProcessInformation(
                kernel32.GetCurrentProcess(), PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)
            )
        )
    except (OSError, AttributeError):
        return False


POWER_THROTTLING_OFF = _opt_out_of_power_throttling()
