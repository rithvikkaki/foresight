"""Run live.py on a hidden Windows desktop, so a test never covers your screen.

  python experiments/out_of_sight.py --wav recordings/6_devices.wav

The helpdesk page is still a real Chrome window, only on a desktop nobody is
looking at. Everything started here is closed at the end.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
from ctypes import wintypes as w
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "foresight_hidden"
u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)


class Startup(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("r1", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                *((n, w.DWORD) for n in ("x", "y", "cx", "cy", "cols", "rows", "fill", "flags")),
                ("show", w.WORD), ("r2", w.WORD), ("r3", ctypes.c_void_p),
                ("i", w.HANDLE), ("o", w.HANDLE), ("e", w.HANDLE)]


class Process(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class Limits(ctypes.Structure):          # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("t1", ctypes.c_int64), ("t2", ctypes.c_int64), ("flags", w.DWORD), ("min", ctypes.c_size_t),
                ("max", ctypes.c_size_t), ("n", w.DWORD), ("aff", ctypes.c_size_t), ("prio", w.DWORD), ("sched", w.DWORD),
                ("io", ctypes.c_uint64 * 6), ("mem", ctypes.c_size_t * 4)]


def need(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return ok


def run(args, seconds=100, script=ROOT / "live.py"):
    os.environ["FORESIGHT_PROFILE"] = ".browser-hidden"   # never joins a window you have open
    os.environ["FORESIGHT_PORT"] = "8766"
    u.CreateDesktopW.restype = k.CreateJobObjectW.restype = w.HANDLE
    u.CreateDesktopW.argtypes = [w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    for f in (k.CloseHandle, k.ResumeThread, u.CloseDesktop):
        f.argtypes = [w.HANDLE]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    desk = need(u.CreateDesktopW(NAME, None, None, 0, 0x10000000, None))
    job = need(k.CreateJobObjectW(None, None))
    lim = Limits(flags=0x2000)            # closing the job closes everything in it, Chrome too
    need(k.SetInformationJobObject(job, 9, ctypes.byref(lim), ctypes.sizeof(lim)))
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "log.txt"
        inner = subprocess.list2cmdline([sys.executable, "-u", str(script), *args])
        line = ctypes.create_unicode_buffer(f'cmd /s /c "{inner} > "{log}" 2>&1"')
        s, p = Startup(desktop=NAME), Process()
        s.cb = ctypes.sizeof(s)
        # no console window, start suspended so that it is in the job before it runs
        need(k.CreateProcessW(None, line, None, None, False, 0x08000004, None, str(ROOT), ctypes.byref(s), ctypes.byref(p)))
        try:
            need(k.AssignProcessToJobObject(job, p.process))
            k.ResumeThread(p.thread)
            late = k.WaitForSingleObject(p.process, seconds * 1000) != 0
        finally:
            k.CloseHandle(job)
            k.WaitForSingleObject(p.process, 5000)
            for h in (p.thread, p.process):
                k.CloseHandle(h)
            u.CloseDesktop(desk)
        print(log.read_text(encoding="utf-8", errors="replace"), end="")
    if late:
        print("Stopped: it took too long")
    return late


if __name__ == "__main__":
    paths = [str(Path(a).resolve()) if a.endswith(".wav") else a for a in sys.argv[1:]]
    if "--wav" not in paths:
        sys.exit("Give it recordings: --wav a.wav ...  (the microphone needs your screen)")
    sys.exit(run(paths))
