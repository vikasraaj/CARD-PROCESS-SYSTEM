"""EZCAD (laser marking software) window automation.

Used by the Devices Testing page's SEND TO TEST DATA button:

    1. make sure EZCAD is open (launch EzCad2.exe if it is not)
    2. bring its window to the front
    3. press F1, wait, press F2, wait 2 s
    4. send the test data to the laser

Windows are matched by process name as well as by title: EZCAD's window
title is the open file name, so title-only matching misses it.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

#: Default EzCad2.exe location on the target machine (the folder given for
#: this installation).  A browsed/saved executable always wins over this.
DEFAULT_EZCAD_EXE = r"D:\TECHWARE\390 PTF 300526390 BHAVINTECH\390 PTF 300526390 BHAVINTECH\EzCad2.exe"

VK_F1 = 0x70
VK_F2 = 0x71

#: Pause between the F1 and F2 key presses.
KEY_GAP_S = 1.0
#: Pause after F2 before the test data is sent to the laser.
AFTER_F2_DELAY_S = 2.0
#: How long to wait for the EZCAD window after launching it.
OPEN_TIMEOUT_S = 20.0
OPEN_POLL_S = 0.25


def is_ezcad_window(title: str, process_name: str = "") -> bool:
    """True when a window belongs to EZCAD (title or executable name)."""
    if "ezcad" in (title or "").lower():
        return True
    exe = os.path.basename(process_name or "").lower()
    return "ezcad" in exe


def find_ezcad_exe(saved: str | None = None) -> str:
    """Return the EzCad2.exe to launch, or "" when none is found.

    Order: the executable saved from an earlier browse, then the default
    installation path above.
    """
    for candidate in (saved or "", DEFAULT_EZCAD_EXE):
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def perform_test_data_sequence(
    *,
    ensure_window: Callable[[], int | None],
    focus: Callable[[int], bool],
    press_key: Callable[[int], None],
    sleep: Callable[[float], None],
    send_data: Callable[[int], tuple[bool, str]],
) -> tuple[bool, str]:
    """Run F1 -> F2 -> 2 s -> send, returning (ok, detail).

    Each step is a callable so the order/timing can be unit-tested without
    a real EZCAD installation.  ``send_data`` receives the EZCAD window
    handle (it may need to focus the window again before typing).
    """
    hwnd = ensure_window()
    if not hwnd:
        return False, "EZCAD is not open and could not be started."
    if not focus(hwnd):
        return False, "Could not bring the EZCAD window to the front."
    press_key(VK_F1)
    sleep(KEY_GAP_S)
    press_key(VK_F2)
    sleep(AFTER_F2_DELAY_S)
    return send_data(hwnd)


# ── Win32 implementation (Windows only) ─────────────────────────────────────


def _user32():
    import ctypes

    return ctypes.windll.user32, ctypes


def _window_process_name(hwnd) -> str:
    user32, ctypes = _user32()
    from ctypes import wintypes

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    kernel32 = ctypes.windll.kernel32
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(process)
    return ""


def find_ezcad_window() -> int | None:
    """Return the handle of the visible EZCAD window, or None."""
    try:
        user32, ctypes = _user32()
    except Exception:
        return None
    from ctypes import wintypes

    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd) and user32.GetWindow(hwnd, 4) == 0:  # GW_OWNER
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            if is_ezcad_window(buf.value, _window_process_name(hwnd)):
                found.append(int(hwnd))
                return False
        return True

    user32.EnumWindows(_enum_cb, 0)
    return found[0] if found else None


def wait_for_ezcad_window(timeout_s: float = OPEN_TIMEOUT_S) -> int | None:
    """Poll for the EZCAD window until *timeout_s* elapses."""
    deadline = time.monotonic() + timeout_s
    while True:
        hwnd = find_ezcad_window()
        if hwnd:
            return hwnd
        if time.monotonic() >= deadline:
            return None
        time.sleep(OPEN_POLL_S)


def focus_window(hwnd: int) -> bool:
    """Bring *hwnd* to the front and verify it actually has focus."""
    try:
        user32, ctypes = _user32()
    except Exception:
        return False
    SW_RESTORE = 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # Windows ignores SetForegroundWindow from a background process; borrow
    # the foreground thread's input queue for a moment, then retry.
    kernel32 = ctypes.windll.kernel32
    foreground = user32.GetForegroundWindow()
    if foreground:
        fg_thread = user32.GetWindowThreadProcessId(foreground, None)
        cur_thread = kernel32.GetCurrentThreadId()
        if fg_thread and fg_thread != cur_thread:
            user32.AttachThreadInput(cur_thread, fg_thread, True)
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(cur_thread, fg_thread, False)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # Fallback: tap Alt (VK_MENU) to release Windows foreground lock and retry.
    VK_MENU = 0x12
    KEYEVENTF_KEYUP = 0x0002
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    return user32.GetForegroundWindow() == hwnd


# ── Key sending (SendInput) ─────────────────────────────────────────────────


def _send_input(events) -> bool:
    user32, ctypes = _user32()
    from ctypes import wintypes

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
        ]

    class _UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    inputs = []
    for kind, value in events:
        event = INPUT()
        event.type = INPUT_KEYBOARD
        if kind == "vk":
            event.u.ki.wVk = value
            event.u.ki.wScan = 0
            event.u.ki.dwFlags = 0
        else:  # unicode character
            event.u.ki.wVk = 0
            event.u.ki.wScan = value
            event.u.ki.dwFlags = KEYEVENTF_UNICODE
        inputs.append(event)
        up = INPUT()
        up.type = INPUT_KEYBOARD
        if kind == "vk":
            up.u.ki.wVk = value
            up.u.ki.dwFlags = KEYEVENTF_KEYUP
        else:
            up.u.ki.wVk = 0
            up.u.ki.wScan = value
            up.u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        inputs.append(up)

    array_type = INPUT * len(inputs)
    sent = user32.SendInput(len(inputs), array_type(*inputs), ctypes.sizeof(INPUT))
    return sent == len(inputs)


def press_key(vk: int) -> bool:
    """Press and release one virtual key (e.g. VK_F1)."""
    try:
        return _send_input([("vk", vk)])
    except Exception:
        return False


def type_text(text: str) -> bool:
    """Type *text* as Unicode characters into the focused window."""
    try:
        return _send_input([("char", ord(ch)) for ch in text if ch not in "\r\n"])
    except Exception:
        return False
