"""Run a command in a Windows terminal of its own, and close that terminal when stdin closes.

    python windows_terminal.py COMMAND [ARG ...]

It uses a pseudo console, which is what Windows Terminal gives each tab. ``ClosePseudoConsole`` is what the
X on a tab does: every program in it gets ``CTRL_CLOSE_EVENT``. ``subprocess`` cannot start a program in a
pseudo console, hence the plain Win32 calls. Exits with the command's exit code.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
from ctypes import wintypes as w

EXTENDED_STARTUPINFO_PRESENT = 0x00080000
PSEUDOCONSOLE_ATTRIBUTE = 0x00020016
STARTF_USESTDHANDLES = 0x00000100


class StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
        ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
        ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
        ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD), ("lpReserved2", w.LPVOID),
        ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE),
        ("lpAttributeList", w.LPVOID),  # this one makes it STARTUPINFOEX
    ]


class ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


def main(command: list[str]) -> int:
    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k.CreatePseudoConsole.argtypes = [w._COORD, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    k.CreatePseudoConsole.restype = ctypes.c_long
    k.ClosePseudoConsole.argtypes = [w.HANDLE]
    k.ClosePseudoConsole.restype = None
    k.InitializeProcThreadAttributeList.argtypes = [w.LPVOID, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k.UpdateProcThreadAttribute.argtypes = [
        w.LPVOID, w.DWORD, ctypes.c_size_t, w.HANDLE, ctypes.c_size_t, w.LPVOID, w.LPVOID
    ]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]

    def check(ok: int) -> None:
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]

    keyboard_read, keyboard_write, screen_read, screen_write = (w.HANDLE() for _ in range(4))
    check(k.CreatePipe(ctypes.byref(keyboard_read), ctypes.byref(keyboard_write), None, 0))
    check(k.CreatePipe(ctypes.byref(screen_read), ctypes.byref(screen_write), None, 0))
    console = w.HANDLE()
    result = k.CreatePseudoConsole(w._COORD(120, 30), keyboard_read, screen_write, 0, ctypes.byref(console))
    if result != 0:
        raise OSError(f"CreatePseudoConsole failed: 0x{result & 0xFFFFFFFF:08x}")

    def show() -> None:  # someone has to read the screen, or the console blocks
        buffer, got = ctypes.create_string_buffer(4096), w.DWORD()
        while k.ReadFile(screen_read, buffer, len(buffer), ctypes.byref(got), None) and got.value:
            pass

    threading.Thread(target=show, daemon=True).start()

    size = ctypes.c_size_t()
    k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))  # asks for the size
    attributes = ctypes.create_string_buffer(size.value)
    check(k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
    check(k.UpdateProcThreadAttribute(
        attributes, 0, PSEUDOCONSOLE_ATTRIBUTE, console, ctypes.sizeof(w.HANDLE), None, None))
    # Empty standard handles, or the program would write to ours instead of to its console.
    startup = StartupInfo(cb=ctypes.sizeof(StartupInfo), dwFlags=STARTF_USESTDHANDLES,
                          lpAttributeList=ctypes.addressof(attributes))
    process = ProcessInformation()
    check(k.CreateProcessW(None, ctypes.create_unicode_buffer(subprocess.list2cmdline(command)), None, None, False,
                           EXTENDED_STARTUPINFO_PRESENT, None, None, ctypes.byref(startup), ctypes.byref(process)))

    sys.stdin.buffer.read()  # until the test closes our stdin
    k.ClosePseudoConsole(console)
    k.WaitForSingleObject(process.hProcess, 20_000)
    code = w.DWORD()
    check(k.GetExitCodeProcess(process.hProcess, ctypes.byref(code)))
    return code.value & 0x7FFFFFFF  # 0xC000013A, "ended by its console", does not fit sys.exit


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
