"""测量 import 某个服务模块后的进程工作集内存（Windows）。

用法: python measure_rss.py agents.network_search.server

每个目标在独立进程里测，避免跨模块污染。基线 = 解释器 + stdlib + 本脚本自身开销。
"""
import sys
import time
import ctypes
from ctypes import wintypes


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
    wintypes.DWORD,
]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def _pmc():
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    _psapi.GetProcessMemoryInfo(_kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc


def main():
    module = sys.argv[1]
    base = _pmc().WorkingSetSize
    __import__(module)
    time.sleep(1.0)  # 等 import 后的后台线程/懒初始化稳定
    pmc = _pmc()
    steady = pmc.WorkingSetSize
    peak = pmc.PeakWorkingSetSize
    print(
        f"{module}\tbase={base/1048576:.0f}MiB\t"
        f"steady={steady/1048576:.0f}MiB\tpeak={peak/1048576:.0f}MiB"
    )


if __name__ == "__main__":
    main()
