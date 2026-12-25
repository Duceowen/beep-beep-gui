# -*- coding: utf-8 -*-
"""Every window colour, taken from EDMC's current theme.

EDMC supplies background, foreground, activebackground, activeforeground,
disabledforeground and highlight. They can be names ("grey4",
"SystemButtonFace") as well as hex, so Tk resolves them before any mixing. The
in-between shades (borders, input boxes, the clicked row) are blends of those.
Without a theme, Tk's own default colours are used. No colour is written here.
"""
import tkinter as tk

try:
    import theme as edmc_theme
except Exception:
    edmc_theme = None

_KEYS = (
    "background", "foreground", "activebackground", "activeforeground", "disabledforeground", "highlight",
)
_cache: dict = {}


def edmc_colors() -> dict:
    """What EDMC supplies right now, untouched. Cheap enough to poll."""
    current = getattr(getattr(edmc_theme, "theme", None), "current", None)
    if not isinstance(current, dict):
        return {}
    return {key: str(current[key]) for key in _KEYS if current.get(key)}


def _hex(widget, color):
    red, green, blue = widget.winfo_rgb(color)
    return "#%02x%02x%02x" % (red >> 8, green >> 8, blue >> 8)


def _channels(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def mix(start, end, amount) -> str:
    return "#%02x%02x%02x" % tuple(
        round(a + (b - a) * amount) for a, b in zip(_channels(start), _channels(end))
    )


def luminance(color) -> float:
    linear = [
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        for c in (channel / 255 for channel in _channels(color))
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second) -> float:
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def is_dark(color) -> bool:
    return luminance(color) < 0.18


def palette(widget) -> dict:
    """EDMC's colours as hex, plus the shades blended from them."""
    supplied = edmc_colors()
    key = tuple(sorted(supplied.items()))
    if key in _cache:
        return dict(_cache[key])
    defaults = tk.Label(widget)
    try:
        colors = {}
        for name, option in (
            ("background", "background"), ("foreground", "foreground"),
            ("activebackground", None), ("activeforeground", None),
            ("disabledforeground", None), ("highlight", None),
        ):
            try:
                colors[name] = _hex(widget, supplied[name])
            except (KeyError, tk.TclError):
                colors[name] = _hex(widget, defaults.cget(option)) if option else None
    finally:
        defaults.destroy()
    bg, fg = colors["background"], colors["foreground"]
    colors["activebackground"] = colors["activebackground"] or fg
    colors["activeforeground"] = colors["activeforeground"] or bg
    colors["highlight"] = colors["highlight"] or fg
    muted = colors["disabledforeground"] = colors["disabledforeground"] or mix(fg, bg, 0.35)
    for _ in range(8):
        # Hints are still meant to be read, whatever shade EDMC uses for disabled text.
        if contrast(muted, bg) >= 4.5:
            break
        muted = mix(muted, fg, 0.25)
    colors["muted"] = muted
    colors["surface"] = mix(bg, fg, 0.11)
    colors["hover"] = mix(bg, fg, 0.18)
    colors["border"] = mix(bg, fg, 0.35)
    colors["here"] = mix(bg, fg, 0.10)
    colors["selection"] = mix(bg, fg, 0.24)
    if len(_cache) > 20:
        _cache.clear()
    _cache[key] = dict(colors)
    return colors


def plain_shade(widget) -> str:
    """A mid shade of Tk's own colours, for a page EDMC leaves unthemed."""
    probe = tk.Label(widget)
    try:
        return mix(_hex(widget, probe.cget("background")), _hex(widget, probe.cget("foreground")), 0.35)
    finally:
        probe.destroy()


def set_role(widget, role):
    """Say what a widget is, so the theme can weigh it: heading, hint, rule,
    primary (the button that does the job) or slider."""
    widget._beep_role = role
    return widget


def paint_check(canvas, checked, hover=False):
    """Draw a tick box. Checked ones are filled, so they stand out from a distance."""
    canvas._beep_checked = checked = bool(checked)
    box, tick = canvas._beep_check_items
    canvas.itemconfigure(tick, state="normal" if checked else "hidden")
    colors = getattr(canvas, "_beep_colors", None)
    if not colors:
        return
    if hover:
        ink, paper = colors["activeforeground"], colors["activebackground"]
        edge = ink
    else:
        ink, paper = colors["foreground"], colors["background"]
        edge = ink if checked else colors["muted"]
    canvas.configure(background=paper)
    canvas.itemconfigure(box, outline=edge, fill=ink if checked else paper)
    canvas.itemconfigure(tick, fill=paper)


def style_button(button, colors):
    primary = getattr(button, "_beep_role", None) == "primary"
    normal = (
        (colors["activebackground"], colors["activeforeground"]) if primary
        else (colors["surface"], colors["foreground"])
    )
    over = (mix(normal[0], colors["background"], 0.2), normal[1]) if primary else (colors["hover"], normal[1])
    button._beep_faces = (normal, over)
    button.configure(
        background=normal[0], foreground=normal[1],
        activebackground=colors["activebackground"], activeforeground=colors["activeforeground"],
        disabledforeground=colors["disabledforeground"],
        relief="flat", bd=0, highlightthickness=1,
        highlightbackground=colors["border"], highlightcolor=colors["highlight"],
        padx=8, pady=3,
    )
    if getattr(button, "_beep_hover_bound", False):
        return
    button._beep_hover_bound = True

    def face(index):
        if str(button.cget("state")) != "disabled":
            bg, fg = button._beep_faces[index]
            button.configure(background=bg, foreground=fg)

    button.bind("<Enter>", lambda _e: face(1), add="+")
    button.bind("<Leave>", lambda _e: face(0), add="+")


def style_dropdown(widget, colors, font):
    """Flat drop-down with a small arrow in place of Tk's raised bar."""
    if not hasattr(widget, "_beep_chars"):
        widget._beep_chars = max(6, int(widget.cget("width") or 0))
    arrow = tk.PhotoImage(master=widget, width=17, height=5)
    for y in range(5):
        arrow.put(colors["foreground"], to=(8 + y, y, 17 - y, y + 1))
    widget._beep_arrow = arrow  # Tk drops an image nothing refers to
    widget.configure(
        indicatoron=False, image=arrow, compound="right",
        width=widget._beep_chars * font.measure("0") + 17,
        background=colors["surface"], foreground=colors["foreground"],
        activebackground=colors["hover"], activeforeground=colors["foreground"],
        disabledforeground=colors["disabledforeground"],
        relief="flat", bd=4, padx=0, pady=0,
        highlightthickness=1, highlightbackground=colors["border"], highlightcolor=colors["highlight"],
    )
    try:
        widget["menu"]
        menu = widget.nametowidget(widget["menu"])
        menu.configure(
            background=colors["background"], foreground=colors["foreground"],
            activebackground=colors["activebackground"], activeforeground=colors["activeforeground"],
            bd=0, activeborderwidth=0,
        )
    except (KeyError, tk.TclError):
        pass
