"""Placement and a bounded, local exposure check for the Windows tray card."""
from __future__ import annotations

import sys


def windows_desktop(app):
    return sys.platform == "win32" and app.platformName() == "windows"


def target_screen(app, pointer, tray_rect):
    # All three inputs use Qt's virtual-desktop coordinates, including on
    # mixed-DPI desktops with negative coordinates and gaps between screens.
    screen = app.screenAt(pointer)
    if screen is None and tray_rect.isValid():
        screen = app.screenAt(tray_rect.center())
    return screen or app.primaryScreen()


def corner(area, size, *, upper=False):
    x = max(0, area.width() - size.width())
    y = max(0, area.height() - size.height())
    return area.left() + max(0, x - 12), area.top() + (min(12, y) if upper else max(0, y - 12))


def exposure(widget):
    """Check only our tool window. No capture, desktop enumeration or focus changes."""
    import ctypes as c
    from ctypes import wintypes as w

    window = widget.windowHandle()
    if window is None or not window.isExposed():
        return "hidden"
    try:
        user = c.WinDLL("user32")
        dwm = c.WinDLL("dwmapi")
        hwnd = w.HWND(int(widget.winId()))
        rect = w.RECT()
        cloaked = w.DWORD()
        if not user.IsWindowVisible(hwnd):
            return "hidden"
        # DWMWA_CLOAKED includes windows left on a different virtual desktop.
        if dwm.DwmGetWindowAttribute(hwnd, 14, c.byref(cloaked), c.sizeof(cloaked)) != 0:
            return "unknown"
        if cloaked.value:
            return "hidden"
        if not user.GetWindowRect(hwnd, c.byref(rect)):
            return "unknown"
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return "hidden"
        # The rect and hit tests belong to the same DPI-aware GUI thread.
        # HWND is pointer-sized, including the handles of any Qt children.
        hit = user.WindowFromPoint
        hit.argtypes, hit.restype = [w.POINT], w.HWND
        ancestor = user.GetAncestor
        ancestor.argtypes, ancestor.restype = [w.HWND, w.UINT], w.HWND
        x = (rect.left + rect.right) // 2
        for part in (1, 2, 3):
            y = rect.top + (rect.bottom - rect.top) * part // 4
            other = hit(w.POINT(x, y))
            if other and (other == hwnd.value or ancestor(other, 2) == hwnd.value):
                return "exposed"
        return "covered"
    except (OSError, AttributeError, ValueError, c.ArgumentError):
        return "unknown"
