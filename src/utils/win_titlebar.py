"""Theme the native Windows title bar (caption) to match Ghosty's colour theme and glass setting.

Windows 11 (build 22000+): dark mode, caption / text / border colours.
Windows 11 22H2 (build 22621+) with glass on: the caption uses the acrylic "glass" material.
Windows 10 (build 17763+): dark mode only; colour attributes are not supported there and are skipped.
Anything else, or any failure, leaves the title bar as it was: this is purely cosmetic.
"""

import sys

DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19   # Windows 10 1809 – 1909
DWMWA_USE_IMMERSIVE_DARK_MODE = 20       # Windows 10 2004+ and Windows 11
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF
DWMSBT_AUTO, DWMSBT_NONE, DWMSBT_MAINWINDOW, DWMSBT_TRANSIENTWINDOW = 0, 1, 2, 3


def colorref(hex_colour):
    """'#rrggbb' -> COLORREF (0x00BBGGRR)."""
    value = hex_colour.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b << 16) | (g << 8) | r


def windows_build():
    try:
        return sys.getwindowsversion().build
    except AttributeError:
        return 0


def plan(dark, caption, text, border, glass, build):
    """The DWM attributes to set, in order, for this Windows build. Pure, so it can be tested anywhere."""
    steps = []
    if build >= 17763:
        attribute = DWMWA_USE_IMMERSIVE_DARK_MODE if build >= 18985 else DWMWA_USE_IMMERSIVE_DARK_MODE_OLD
        steps.append((attribute, 1 if dark else 0))
    if build >= 22000:
        steps.append((DWMWA_BORDER_COLOR, colorref(border)))
        steps.append((DWMWA_TEXT_COLOR, colorref(text)))
        if glass and build >= 22621:
            # Let the acrylic material show: no solid caption colour.
            steps.append((DWMWA_CAPTION_COLOR, DWMWA_COLOR_DEFAULT))
            steps.append((DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_TRANSIENTWINDOW))
        else:
            if build >= 22621:
                steps.append((DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE))
            steps.append((DWMWA_CAPTION_COLOR, colorref(caption)))
    return steps


def apply_title_bar(hwnd, dark, caption, text, border, glass=False, build=None, dwm=None):
    """Apply the plan to a window. Returns the list of (attribute, ok) pairs; never raises."""
    if dwm is None:
        if sys.platform != "win32":
            return []
        try:
            import ctypes
            dwm = ctypes.windll.dwmapi
        except Exception:
            return []
    build = windows_build() if build is None else build
    import ctypes
    results = []
    for attribute, value in plan(dark, caption, text, border, glass, build):
        try:
            data = ctypes.c_uint32(value) if value > 0x7FFFFFFF else ctypes.c_int(value)
            hr = dwm.DwmSetWindowAttribute(int(hwnd), attribute, ctypes.byref(data), ctypes.sizeof(data))
            results.append((attribute, hr == 0))
        except Exception:
            results.append((attribute, False))
    return results
