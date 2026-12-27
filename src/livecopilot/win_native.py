"""Win32 helpers for the stealth overlay.

The important one is ``SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)``:
on Windows 10 2004+ (build 19041+) the window is excluded from screen capture
APIs (BitBlt, PrintWindow, DXGI Desktop Duplication, Windows Graphics Capture).
That is what makes the overlay invisible to Zoom / Teams / Meet / 腾讯会议 screen
sharing and to ``desktopCapturer`` in Electron/Chrome — the same mechanism
HireMe AI 0.3.51 uses (``WDA_EXCLUDEFROMCAPTURE = 17`` in its main bundle).

On non-Windows platforms every function degrades to a no-op so the UI can be
developed and tested elsewhere.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Tuple

IS_WINDOWS = sys.platform == "win32"

# --- constants (winuser.h) -------------------------------------------------
WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011  # 17, Windows 10 2004+

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

if IS_WINDOWS:
    import ctypes.wintypes as wt

    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wt.BOOL

    _user32.GetWindowDisplayAffinity.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetWindowDisplayAffinity.restype = wt.BOOL

    _user32.SetWindowPos.argtypes = [
        wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT,
    ]
    _user32.SetWindowPos.restype = wt.BOOL

    if hasattr(_user32, "GetWindowLongPtrW"):
        _user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
        _user32.GetWindowLongPtrW.restype = ctypes.c_void_p
        _user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
        _user32.SetWindowLongPtrW.restype = ctypes.c_void_p

        def _get_exstyle(hwnd: int) -> int:
            return int(_user32.GetWindowLongPtrW(wt.HWND(hwnd), GWL_EXSTYLE) or 0)

        def _set_exstyle(hwnd: int, style: int) -> int:
            return int(_user32.SetWindowLongPtrW(wt.HWND(hwnd), GWL_EXSTYLE, ctypes.c_void_p(style)) or 0)
    else:  # 32-bit Python
        _user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
        _user32.GetWindowLongW.restype = ctypes.c_long
        _user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
        _user32.SetWindowLongW.restype = ctypes.c_long

        def _get_exstyle(hwnd: int) -> int:
            return int(_user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE) or 0)

        def _set_exstyle(hwnd: int, style: int) -> int:
            return int(_user32.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, style) or 0)


def windows_build() -> int:
    if not IS_WINDOWS:
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def set_display_affinity(hwnd: int, exclude: bool = True) -> Tuple[bool, int]:
    """Exclude (or re-include) a window from screen capture.

    Returns ``(ok, actual_affinity)``.  Tries ``WDA_EXCLUDEFROMCAPTURE`` first
    (full invisibility) and falls back to ``WDA_MONITOR`` (black box in
    captures) on older Windows builds.
    """
    if not IS_WINDOWS or not hwnd:
        return False, -1
    desired = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
    try:
        ok = bool(_user32.SetWindowDisplayAffinity(wt.HWND(hwnd), desired))
        if ok:
            return True, _get_affinity(hwnd)
        if exclude:
            ok = bool(_user32.SetWindowDisplayAffinity(wt.HWND(hwnd), WDA_MONITOR))
            if ok:
                return True, _get_affinity(hwnd)
        return False, _get_affinity(hwnd)
    except Exception:
        return False, -1


def _get_affinity(hwnd: int) -> int:
    try:
        val = wt.DWORD(0)
        if _user32.GetWindowDisplayAffinity(wt.HWND(hwnd), ctypes.byref(val)):
            return int(val.value)
    except Exception:
        pass
    return -1


def set_tool_window(hwnd: int, *, no_activate: bool = True) -> bool:
    """Hide from taskbar / Alt-Tab (WS_EX_TOOLWINDOW) and avoid activation."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        style = _get_exstyle(hwnd)
        style &= ~WS_EX_APPWINDOW
        style |= WS_EX_TOOLWINDOW
        if no_activate:
            style |= WS_EX_NOACTIVATE
        _set_exstyle(hwnd, style)
        _user32.SetWindowPos(
            wt.HWND(hwnd), wt.HWND(0), 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


def set_click_through(hwnd: int, enabled: bool) -> bool:
    """Make the window ignore mouse input (clicks pass through to the app below)."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        style = _get_exstyle(hwnd)
        style |= WS_EX_LAYERED
        if enabled:
            style |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            style &= ~WS_EX_TRANSPARENT
        _set_exstyle(hwnd, style)
        _user32.SetWindowPos(
            wt.HWND(hwnd), wt.HWND(0), 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


def apply_stealth(hwnd: int) -> Tuple[bool, int]:
    """Apply the full stealth treatment: exclusion from capture + tool window."""
    set_tool_window(hwnd)
    return set_display_affinity(hwnd, True)
