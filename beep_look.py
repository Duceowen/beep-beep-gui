"""How the plugin looks: headers, tabs, buttons, ticks and headings.

Every colour comes from EDMC's current theme and every size from its font, so
this follows the theme, the UI scale and the language. Nothing here moves.
"""
import math
import tkinter as tk
from tkinter import font as tkfont

try:
    from theme import theme
except Exception:  # outside EDMC
    theme = None

_fonts = {}
_ticks = {}


# ---------------------------------------------------------------- colours and fonts

def _current():
    current = getattr(theme, "current", None)
    return current if isinstance(current, dict) else {}


def theme_key():
    """Changes when EDMC's theme does. Cheap enough to compare often."""
    current = _current()
    return tuple(str(current.get(name) or "") for name in ("background", "foreground", "highlight"))


def mix(widget, first, second, share):
    """The colour `share` of the way from first to second."""
    a, b = widget.winfo_rgb(first), widget.winfo_rgb(second)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * share) >> 8 for x, y in zip(a, b))


def colors(widget):
    back, text, accent = theme_key()

    def known(name, other):
        try:
            widget.winfo_rgb(name)
            return name if name else other
        except tk.TclError:
            return other

    back = known(back, None) or known("SystemButtonFace", "#d9d9d9")
    text = known(text, None) or "black"
    accent = known(accent, None) or text
    dark = sum(widget.winfo_rgb(back)) < 3 * 0x7fff
    return {
        "back": mix(widget, back, back, 0), "text": mix(widget, text, text, 0),
        "accent": mix(widget, accent, accent, 0), "dark": dark,
        "dim": mix(widget, back, text, 0.68 if dark else 0.7),
        "edge": mix(widget, back, text, 0.36), "faint": mix(widget, back, text, 0.24),
        "tint": mix(widget, back, text, 0.1), "tint_hot": mix(widget, back, text, 0.26),
        "accent_tint": mix(widget, back, accent, 0.16), "accent_hot": mix(widget, back, accent, 0.36),
    }


def fonts(widget):
    """The fonts, and `u`: the height of a line of EDMC's text, which everything scales with."""
    base = tkfont.nametofont("TkDefaultFont", root=widget)
    unit = base.metrics("linespace")
    key = (str(widget.tk), base.actual("family"), unit)
    if key not in _fonts:
        families = set(tkfont.families(widget))
        elite = "Euro Caps" in families  # EDMC loads the game's font itself
        display = "Euro Caps" if elite else "Bahnschrift" if "Bahnschrift" in families else base.actual("family")
        body = "Segoe UI" if "Segoe UI" in families else base.actual("family")

        def font(family, size, weight="normal"):
            return tkfont.Font(widget, family=family, size=-max(9, round(unit * size)), weight=weight)

        weight = "normal" if elite else "bold"
        _fonts[key] = {
            "u": unit, "title": font(display, 1.3, weight), "tab": font(display, 0.95, weight),
            "name": font(display, 1.12, weight), "heading": font(display, 1.0, weight),
            "body": font(body, 0.76), "bold": font(body, 0.76, "bold"), "small": font(body, 0.68),
            "head": font(body, 0.62, "bold"), "chat": font(body, 0.84), "chat_bold": font(body, 0.84, "bold"),
        }
    return _fonts[key]


def fit(text, font, room):
    if font.measure(text) <= room:
        return text
    while text and font.measure(text + "\u2026") > room:
        text = text[:-1]
    return text.rstrip() + "\u2026"


# ---------------------------------------------------------------- little drawings

def _wave(c, x, y, r, color, line):
    c.create_arc(x - r, y - r, x + r, y + r, start=-42, extent=84, style=tk.ARC, outline=color, width=line)


def _speaker(c, x, y, r, color, line, muted=False):
    c.create_polygon(x - r, y - r * 0.32, x - r * 0.55, y - r * 0.32, x - r * 0.02, y - r * 0.8,
                     x - r * 0.02, y + r * 0.8, x - r * 0.55, y + r * 0.32, x - r, y + r * 0.32,
                     fill=color, outline="")
    if muted:
        for way in (1, -1):
            c.create_line(x + r * 0.32, y - r * 0.36 * way, x + r * 1.0, y + r * 0.36 * way, fill=color, width=line)
    else:
        _wave(c, x - r * 0.05, y, r * 0.55, color, line)
        _wave(c, x - r * 0.05, y, r * 1.0, color, line)


def _popout(c, x, y, r, color, line):
    c.create_line(x + r * 0.05, y - r * 0.6, x - r * 0.75, y - r * 0.6, x - r * 0.75, y + r * 0.8,
                  x + r * 0.65, y + r * 0.8, x + r * 0.65, y, fill=color, width=line)
    c.create_line(x - r * 0.15, y + r * 0.15, x + r * 0.85, y - r * 0.85, fill=color, width=line)
    c.create_line(x + r * 0.35, y - r * 0.85, x + r * 0.85, y - r * 0.85, x + r * 0.85, y - r * 0.35,
                  fill=color, width=line)


def _sliders(c, x, y, r, color, line):
    for row, knob in ((-0.6, 0.35), (0, -0.4), (0.6, 0.1)):
        c.create_line(x - r * 0.85, y + r * row, x + r * 0.85, y + r * row, fill=color, width=line)
        size = r * 0.2
        c.create_rectangle(x + r * knob - size, y + r * row - size, x + r * knob + size, y + r * row + size,
                           fill=color, outline="")


def _copy(c, x, y, r, color, line):
    c.create_rectangle(x - r * 0.35, y - r * 0.85, x + r * 0.85, y + r * 0.35, outline=color, width=line)
    c.create_line(x - r * 0.35, y - r * 0.3, x - r * 0.85, y - r * 0.3, x - r * 0.85, y + r * 0.85, x + r * 0.3,
                  y + r * 0.85, x + r * 0.3, y + r * 0.35, fill=color, width=line)


GLYPHS = {
    "copy": _copy,
    "speaker": _speaker, "muted": lambda *a: _speaker(*a, muted=True), "popout": _popout, "sliders": _sliders,
}


def _icon_beep(c, x, y, r, p, line):
    c.create_oval(x - r, y - r, x + r, y + r, outline=p["edge"], width=max(1, line // 2))
    _speaker(c, x - r * 0.1, y, r * 0.58, p["text"], line)
    c.create_arc(x - r, y - r, x + r, y + r, start=-32, extent=64, style=tk.ARC, outline=p["accent"], width=line + 1)
    c.create_arc(x - r, y - r, x + r, y + r, start=148, extent=64, style=tk.ARC, outline=p["accent"], width=line + 1)


def _icon_route(c, x, y, r, p, line):
    points = ((-0.8, 0.66), (-0.12, 0.2), (0.12, -0.26), (0.74, -0.7))
    c.create_line(*[v for a, b in points for v in (x + r * a, y + r * b)], fill=p["edge"], width=line)
    for (a, b), size, color in zip(points[1:3], (0.15, 0.15), (p["text"], p["text"])):
        c.create_oval(x + r * (a - size), y + r * (b - size), x + r * (a + size), y + r * (b + size),
                      fill=color, outline="")
    a, b = points[0]
    c.create_oval(x + r * (a - 0.2), y + r * (b - 0.2), x + r * (a + 0.2), y + r * (b + 0.2),
                  outline=p["text"], fill=p["back"], width=line)
    a, b = points[3]  # the destination: a four-pointed star
    star = []
    for corner in range(8):
        size, turn = (0.46 if corner % 2 == 0 else 0.13), math.pi / 4 * corner
        star += [x + r * (a + size * math.sin(turn)), y + r * (b - size * math.cos(turn))]
    c.create_polygon(star, fill=p["accent"], outline="")


def _icon_chat(c, x, y, r, p, line):
    c.create_polygon(x - r * 0.95, y - r * 0.72, x + r * 0.95, y - r * 0.72, x + r * 0.95, y + r * 0.46,
                     x - r * 0.2, y + r * 0.46, x - r * 0.62, y + r * 0.92, x - r * 0.6, y + r * 0.46,
                     x - r * 0.95, y + r * 0.46, outline=p["accent"], fill=p["back"], width=line)
    dot = max(1.2, r * 0.13)
    for step in (-0.46, 0, 0.46):
        c.create_oval(x + r * step - dot, y - r * 0.13 - dot, x + r * step + dot, y - r * 0.13 + dot,
                      fill=p["text"], outline="")


ICONS = {"beep": _icon_beep, "route": _icon_route, "chat": _icon_chat}


# ---------------------------------------------------------------- canvas parts

class Drawn(tk.Canvas):
    """A canvas that redraws itself when its size or EDMC's theme changes."""

    def __init__(self, parent, **options):
        super().__init__(parent, highlightthickness=0, bd=0, height=10, width=10, **options)
        self.zones = []  # (left, top, right, bottom, name, action, tip)
        self.hot = None
        self._drawn = None
        self.bind("<Configure>", lambda _e: self.refresh())
        self.bind("<Map>", lambda _e: self.after(60, self.refresh), add="+")
        self.bind("<Enter>", self._moved, add="+")
        self.bind("<Motion>", self._moved, add="+")
        self.bind("<Leave>", lambda _e: self._point_at(None), add="+")
        self.bind("<Button-1>", self._clicked)

    def refresh(self):
        """Redraw if anything it shows has changed."""
        try:
            if not self.winfo_exists():
                return
            state = (self.winfo_width(), theme_key(), fonts(self)["u"], self.hot, self.shown())
            if state != self._drawn:
                self._drawn = state
                self.redraw()
        except tk.TclError:
            pass

    def shown(self):
        return None

    def redraw(self):
        self.delete("all")
        self.zones = []
        palette = colors(self)
        self.configure(background=palette["back"])
        self.draw(palette, fonts(self), max(1, self.winfo_width()))

    def draw(self, p, f, width):
        raise NotImplementedError

    def zone_at(self, x, y):
        return next((z for z in reversed(self.zones) if z[0] <= x <= z[2] and z[1] <= y <= z[3]), None)

    def _point_at(self, name):
        if name != self.hot:
            self.hot = name
            self.configure(cursor="hand2" if name else "")
            self.refresh()

    def _moved(self, event):
        zone = self.zone_at(event.x, event.y)
        self._point_at(zone[4] if zone else None)

    def _clicked(self, event):
        zone = self.zone_at(event.x, event.y)
        if zone and zone[5]:
            zone[5]()
        return "break"

    def press(self, name):
        """What a click on that part does. Used by the tests."""
        next(z for z in self.zones if z[4] == name)[5]()


class Header(Drawn):
    """Icon, title, a line of small text and some buttons, over a stepped line.

    `buttons` are (name, text or glyph, action, tip), shown at the right.
    A slim header is one line high and shows its small text beside the title.
    """

    def __init__(self, parent, title, icon, slim=False, on_title=None):
        super().__init__(parent)
        self.title, self.icon, self.slim, self.on_title = title, icon, slim, on_title
        self.buttons, self.link, self.sub, self.sub_action = (), None, "", None
        self._fit_size()

    def set(self, **changes):
        for name, value in changes.items():
            setattr(self, name, value)
        self._fit_size()
        self.refresh()

    def shown(self):
        return (self.title, self.sub, bool(self.sub_action), self.link and self.link[:2],
                tuple((b[0], b[1]) for b in self.buttons))

    def _button_width(self, face, f):
        return f["u"] * 1.55 if face in GLYPHS else f["body"].measure(face) + f["u"] * 0.76

    def _fit_size(self):
        f = fonts(self)
        u = f["u"]
        needed = u * (2.0 if self.slim else 2.75) + f["title"].measure(self.title.upper()) + u * 0.25
        needed += sum(self._button_width(b[1], f) + u * 0.22 for b in self.buttons)
        size = dict(width=round(min(needed, u * 18)), height=round(u * (1.85 if self.slim else 2.85)))
        if any(str(self.cget(name)) != str(value) for name, value in size.items()):
            self.configure(**size)

    def draw(self, p, f, width):
        u = f["u"]
        line = max(2, round(u * 0.1))
        middle = u * (0.8 if self.slim else 0.78)
        icon_x, icon_y, icon_r = (u * 0.85, u * 0.8, u * 0.66) if self.slim else (u * 1.15, u * 1.18, u * 0.98)
        ICONS[self.icon](self, icon_x, icon_y, icon_r, p, line)
        left = u * (1.9 if self.slim else 2.6)

        # Buttons, from the right edge inwards. Long translations are cut to fit.
        right, tall = width - 2, u * 1.28
        title_end = left + f["title"].measure(self.title.upper())
        share = max(u * 1.5, (width - title_end - u * 0.4) / max(1, len(self.buttons)) - u * 0.3)
        glyphs = sum(1 for b in self.buttons if b[1] in GLYPHS)
        wanted = sum(self._button_width(b[1], f) + u * 0.22 for b in self.buttons)
        if wanted <= width - title_end - u * 0.1:
            share = width
        elif glyphs and glyphs < len(self.buttons):
            words = len(self.buttons) - glyphs
            share = max(u * 2, (width - title_end - u * 0.4 - glyphs * u * 1.85) / words - u * 0.3)
        tip = ""
        for name, face, action, hint in reversed(self.buttons):
            wide = min(self._button_width(face, f), share)
            hot = self.hot == name
            tip = hint or tip if hot else tip
            box = (right - wide, middle - tall / 2, right, middle + tall / 2)
            self.create_rectangle(*box, fill=p["accent_tint"] if hot else p["tint"],
                                  outline=p["accent"] if hot else p["edge"])
            ink = p["accent"] if hot else p["text"]
            if face in GLYPHS:
                GLYPHS[face](self, right - wide / 2, middle, u * 0.42, ink, max(1, round(u * 0.08)))
            else:
                self.create_text(right - wide / 2, middle, text=fit(face, f["body"], wide - u * 0.4),
                                 font=f["body"], fill=ink)
            self.zones.append((*box, name, action, hint))
            right -= wide + u * 0.22

        title = fit(self.title.upper(), f["title"], right - left)
        hot = self.hot == "title"
        self.create_text(left, middle, text=title, font=f["title"], anchor=tk.W,
                         fill=p["accent"] if hot else p["text"])
        title_end = left + f["title"].measure(title)
        if self.on_title:
            self.zones.append((0, 0, title_end, middle + u * 0.6, "title", self.on_title, ""))

        # The small text. While the mouse is on a glyph it says what the glyph does.
        if self.slim:
            x, y, room = title_end + u * 0.5, middle + u * 0.08, right - title_end - u * 0.6
        else:
            x, y, room = left, u * 1.84, width - left - u * 0.3
            if self.link and not tip:
                name, text, action = self.link
                size = f["small"].measure(text)
                self.create_text(width - 4, y, text=text, font=f["small"], anchor=tk.E,
                                 fill=p["accent"] if self.hot == name else p["dim"])
                self.zones.append((width - size - u * 0.5, u * 1.5, width, u * 2.25, name, action, ""))
                room -= size + u * 0.6
        if tip or self.sub:
            hot = self.hot == "sub" and not tip
            text = fit(tip or self.sub, f["small"], room - (u * 0.5 if self.sub_action else 0))
            self.create_text(x, y, text=text, font=f["small"], anchor=tk.W, fill=p["accent"] if tip or hot else p["dim"])
            if self.sub_action and not tip:
                end, a = x + f["small"].measure(text) + u * 0.25, u * 0.14
                self.create_polygon(end, y - a * 0.6, end + a * 2, y - a * 0.6, end + a, y + a * 0.8,
                                    fill=p["accent"], outline="")
                self.zones.append((x, y - u * 0.4, end + a * 2, y + u * 0.4, "sub", self.sub_action, ""))
        _step_line(self, p, width, u * (1.68 if self.slim else 2.68), u)


def _step_line(c, p, width, y, u):
    step, middle = u * 0.22, width * 0.42
    c.create_line(0, y, middle, y, middle + step, y - step, width, y - step, fill=p["faint"], width=1)
    c.create_line(0, y, width * 0.16, y, fill=p["accent"], width=max(2, round(u * 0.13)))


class Tabs(Drawn):
    """A row of words; the chosen one is bright and underlined."""

    def __init__(self, parent, on_pick):
        super().__init__(parent)
        self.items, self.chosen, self.on_pick = (), None, on_pick
        self.configure(height=round(fonts(self)["u"] * 1.45))

    def set(self, items, chosen):
        self.items, self.chosen = tuple(items), chosen
        self.refresh()

    def shown(self):
        return self.items, self.chosen

    def draw(self, p, f, width):
        u, x = f["u"], f["u"] * 0.2
        for name, text in self.items:
            text, on = text.upper(), name == self.chosen
            size = f["tab"].measure(text)
            self.create_text(x, u * 0.66, text=text, font=f["tab"], anchor=tk.W,
                             fill=p["text"] if on else p["accent"] if self.hot == name else p["dim"])
            if on:
                self.create_rectangle(x, u * 1.2, x + size, u * 1.32, fill=p["accent"], outline="")
            self.zones.append((x - u * 0.5, 0, x + size + u * 0.5, u * 1.45, name,
                               lambda n=name: self.on_pick(n), ""))
            x += size + u * 1.3


class Heading(Drawn):
    """A section title with a line running on to the right."""

    def __init__(self, parent, text):
        super().__init__(parent)
        self.text = text
        f = fonts(self)
        self.configure(height=round(f["u"] * 1.3), width=round(f["heading"].measure(text.upper()) + f["u"] * 2))

    def draw(self, p, f, width):
        u, text = f["u"], self.text.upper()
        self.create_text(1, u * 0.65, text=text, font=f["heading"], fill=p["accent"], anchor=tk.W)
        self.create_line(f["heading"].measure(text) + u * 0.6, u * 0.68, width, u * 0.68, fill=p["faint"])


class Slider(Drawn):
    """A thin line with a block to drag. Works on a tk.IntVar."""

    def __init__(self, parent, variable, low, high, width=5):
        super().__init__(parent)
        self.variable, self.low, self.high = variable, low, high
        u = fonts(self)["u"]
        self.configure(height=round(u * 0.9), width=round(u * width), cursor="hand2")
        self.bind("<B1-Motion>", lambda e: self._drag(e.x))
        self.bind("<Button-1>", lambda e: self._drag(e.x))
        variable.trace_add("write", lambda *_a: self.refresh())

    def shown(self):
        return self.variable.get()

    def _drag(self, x):
        half = fonts(self)["u"] * 0.22
        share = min(1, max(0, (x - half) / max(1, self.winfo_width() - half * 2)))
        value = round(self.low + share * (self.high - self.low))
        if value != self.variable.get():
            self.variable.set(value)

    def _point_at(self, name):
        pass

    def draw(self, p, f, width):
        half, y = f["u"] * 0.22, f["u"] * 0.45
        at = half + (width - half * 2) * (self.variable.get() - self.low) / max(1, self.high - self.low)
        self.create_line(half, y, width - half, y, fill=p["edge"], width=max(2, round(f["u"] * 0.1)))
        self.create_line(half, y, at, y, fill=p["text"], width=max(2, round(f["u"] * 0.1)))
        self.create_rectangle(at - half, y - half * 1.5, at + half, y + half * 1.5, fill=p["accent"], outline="")


# ---------------------------------------------------------------- ordinary widgets

def style_button(button, border=None, primary=False):
    """Colour a flat tk.Button, and the thin frame around it if it has one."""
    p = colors(button)
    edge, ink = (p["accent"], p["accent"]) if primary else (p["edge"], p["text"])
    button._look_faces = ((p["accent_tint"] if primary else p["tint"], ink, edge),
                          (p["accent_hot"] if primary else p["accent_tint"], p["accent"], p["accent"]))
    fill, ink, edge = button._look_faces[0]
    button.configure(background=fill, foreground=ink, activebackground=button._look_faces[1][0],
                     activeforeground=p["accent"], disabledforeground=p["edge"],
                     relief=tk.FLAT, bd=0, highlightthickness=0)
    if border is not None:
        border.configure(background=edge)
    if getattr(button, "_look_bound", False):
        return
    button._look_bound = True

    def face(index):
        if str(button.cget("state")) == tk.DISABLED:
            index = 0
        fill_, ink_, edge_ = button._look_faces[index]
        button.configure(background=fill_, foreground=ink_)
        if border is not None:
            border.configure(background=edge_)

    button.bind("<Enter>", lambda _e: face(1), add="+")
    button.bind("<Leave>", lambda _e: face(0), add="+")


def tick_images(widget, ink):
    """(off, on) pictures of a small square box, for a tk.Checkbutton."""
    p, u = colors(widget), fonts(widget)["u"]
    size = max(10, round(u * 0.62))
    key = (str(widget.tk), size, ink, p["back"], p["dim"])
    if key not in _ticks:
        line, gap = max(1, round(size * 0.1)), max(3, round(size * 0.27))
        pictures = []
        for on in (False, True):
            picture = tk.PhotoImage(master=widget.winfo_toplevel(), width=size + 6, height=size)
            edge = ink if on else p["dim"]
            picture.put(edge, to=(0, 0, size, size))
            picture.put(p["back"], to=(line, line, size - line, size - line))
            if on:
                picture.put(ink, to=(gap, gap, size - gap, size - gap))
            pictures.append(picture)
        if len(_ticks) > 60:
            _ticks.clear()
        _ticks[key] = tuple(pictures)
    return _ticks[key]


def style_tick(check, ink=None):
    """Draw a tk.Checkbutton as a small square that fills when it is on."""
    p = colors(check)
    pictures = tick_images(check, ink or p["accent"])
    check._look_pictures = pictures  # Tk drops a picture nothing refers to
    check.configure(image=pictures[0], selectimage=pictures[1], compound=tk.LEFT, indicatoron=False,
                    background=p["back"], foreground=ink if ink and p["dark"] else p["text"], selectcolor=p["back"],
                    activebackground=p["back"], activeforeground=p["accent"], disabledforeground=p["dim"],
                    relief=tk.FLAT, offrelief=tk.FLAT, overrelief=tk.FLAT, bd=0, highlightthickness=0,
                    padx=2, pady=2, cursor="hand2")
