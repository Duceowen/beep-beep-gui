from datetime import datetime, timezone
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import tkinter.font as tkFont
from beep_beep_config import config
from commander_names import is_unknown_name
from commander_history import backup_list_kind, describe_import_plan, history_inst, import_plan_lines, add_alias
from beep_beep import beep_inst, sound_inst
import beep_look as look
import clickthrough
import theming
from naming_window import NamingWindow
import cooldown_timer
from status_flags import is_scanner_focus, on_foot_from_status
from overlay_announcer import (
    stop_cooldown as stop_overlay_cooldown,
)
from i18n import shown_error, tl
from lifetime import lifetime
from logutil import log

_WIN_DATETIME_FMT = None

MIN_COL_WIDTH = 50
TOPMOST_REASSERT_MS = 1000
# A click's selection bar clears itself. It is not the Now highlight.
SELECTION_CLEAR_MS = 5000
SEEN_COLUMNS = ("name", "sound", "seen_count", "kills", "last_seen")
COLUMN_LABELS = (
    ("name", "Name"),
    ("sound", "Sound"),
    ("seen_count", "Seen"),
    ("kills", "Kills"),
    ("last_seen", "Last Encounter"),
)
# Right-aligned, so the digits line up. The cells end this far from the column edge.
NUMBER_COLUMNS = ("seen_count", "kills")
CELL_PAD = 10
CELL_LEFT = 6
# Tk 8.6, which EDMC ships, adds this to both sides of every cell. Tk 9 does not.
TK_CELL_PAD = 4 if tk.TkVersion < 9 else 0
DIVIDER_HIT = 8
DIVIDER_LINE = 1


def layout_seen_columns(available, visible, fixed, mins):
    """Width for each Seen Commanders column.

    Name stays on the left and takes whatever space is left. Sound, Seen,
    and Last Encounter keep the widths in ``fixed``. A very narrow window
    shrinks Name first, then those columns, so the row still fits.
    """
    order = [col for col in SEEN_COLUMNS if col in visible]
    if not order:
        return [0] * len(SEEN_COLUMNS)
    available = max(len(order), int(available))
    held = [col for col in ("sound", "seen_count", "kills", "last_seen") if col in order]
    slack = "name" if "name" in order else order[0]
    if slack in held:
        held = [col for col in held if col != slack]
    widths = {col: 0 for col in SEEN_COLUMNS}
    for col in held:
        widths[col] = max(0, int(fixed.get(col, 0)))
    held_sum = sum(widths[col] for col in held)
    slack_min = max(1, int(mins.get(slack, 1))) if slack else 0
    if not slack:
        scaled = _scale_parts([widths[col] for col in held], available)
        for col, width in zip(held, scaled):
            widths[col] = width
    elif available >= held_sum + slack_min:
        widths[slack] = available - held_sum
    else:
        slack_w = slack_min if available > slack_min + len(held) else 1
        scaled = _scale_parts([widths[col] for col in held], available - slack_w)
        for col, width in zip(held, scaled):
            widths[col] = width
        widths[slack] = max(0, available - sum(widths[col] for col in held))
    total = sum(widths[col] for col in order)
    if total != available:
        widths[slack] = max(0, widths.get(slack, 0) + available - total)
    return [widths[col] for col in SEEN_COLUMNS]


def _scale_parts(parts, budget):
    if not parts:
        return []
    budget = max(len(parts), int(budget))
    cleaned = [max(0, int(part)) for part in parts]
    total = sum(cleaned) or len(cleaned)
    scaled = [
        max(1, int(round((part or (total / len(cleaned))) * budget / total)))
        for part in cleaned
    ]
    scaled[-1] += budget - sum(scaled)
    if scaled[-1] < 1:
        scaled[-1] = 1
        overflow = sum(scaled) - budget
        for index in range(len(scaled) - 1, -1, -1):
            if overflow <= 0:
                break
            give = min(overflow, max(0, scaled[index] - 1))
            scaled[index] -= give
            overflow -= give
    return scaled


def set_always_on_top(window, enabled, lift=True):
    """Keep a window above others so a fullscreen game cannot cover it."""
    try:
        window.wm_attributes("-topmost", bool(enabled))
        if enabled and lift and window.winfo_viewable():
            window.lift()
    except Exception:
        pass


def window_is_topmost(window):
    """True when Tk currently has this window in the always-on-top band."""
    if window is None:
        return False
    try:
        if not window.winfo_exists():
            return False
        return bool(window.wm_attributes("-topmost"))
    except Exception:
        return False


def show_without_activate(window):
    """Map a withdrawn window without taking the game's keyboard focus."""
    foreground = None
    if sys.platform == "win32":
        try:
            import ctypes
            foreground = ctypes.windll.user32.GetForegroundWindow()
        except Exception:
            foreground = None
    try:
        window.deiconify()
    except Exception:
        return
    try:
        window.update_idletasks()
    except Exception:
        pass
    if not foreground:
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = int(window.winfo_id())
        root = user32.GetAncestor(hwnd, 2) or hwnd
        current = user32.GetForegroundWindow()
        if current in (root, hwnd) and foreground not in (root, hwnd):
            user32.SetForegroundWindow(foreground)
    except Exception:
        pass


def _winpattern_to_strftime(pattern):
    _y = lambda n: "%y"
    _M = lambda n: {1: "%#m", 2: "%m", 3: "%b", 4: "%B"}.get(n, "%m")
    _d = lambda n: {1: "%#d", 2: "%d", 3: "%a", 4: "%A"}.get(n, "%d")
    _H = lambda n: {1: "%#H", 2: "%H"}.get(n, "%H")
    _h = lambda n: {1: "%#I", 2: "%I"}.get(n, "%I")
    _m = lambda n: {1: "%#M", 2: "%M"}.get(n, "%M")
    _s = lambda n: {1: "%#S", 2: "%S"}.get(n, "%S")
    tokens = {"y": _y, "M": _M, "d": _d, "H": _H, "h": _h, "m": _m, "s": _s, "t": lambda n: "%p"}
    out = []
    i, n = 0, len(pattern)
    while i < n:
        ch = pattern[i]
        j = i
        while j < n and pattern[j] == ch:
            j += 1
        run = j - i
        if ch in tokens:
            out.append(tokens[ch](run))
        elif not ch.isalpha():
            out.append(pattern[i:j].replace("%", "%%"))
        i = j
    return "".join(out)


def _win_datetime_format():
    global _WIN_DATETIME_FMT
    if _WIN_DATETIME_FMT is not None:
        return _WIN_DATETIME_FMT
    pattern = None
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
                def q(name, default=""):
                    try:
                        return winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        return default
                date_fmt = q("sShortDate", "M/d/yyyy")
                time_fmt = q("sShortTime") or q("sTimeFormat", "h:mm tt")
            pattern = _winpattern_to_strftime(date_fmt) + " " + _winpattern_to_strftime(time_fmt)
        except Exception:
            pattern = None
    _WIN_DATETIME_FMT = pattern or "%x %X"
    return _WIN_DATETIME_FMT


class ThemedScrollbar(tk.Canvas):
    MIN_THUMB = 32

    # No colours are chosen here. apply_theme() sets them from EDMC's palette.
    def __init__(self, master, command=None, width=10, **kw):
        kw.setdefault("highlightthickness", 0)
        kw.setdefault("bd", 0)
        super().__init__(master, width=width, **kw)
        self.command = command
        self._thumb = None
        self._thumb_active = None
        self._first = 0.0
        self._last = 1.0
        self._drag = False
        self._offset = 0
        self._top = 0
        self._bottom = 0
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_move)
        self.bind("<ButtonRelease-1>", self._on_release)

    def apply_theme(self, palette):
        self._thumb = palette["border"]
        self._thumb_active = palette["foreground"]
        self.configure(background=palette["background"])
        self._redraw()

    def set(self, first, last):
        try:
            self._first = float(first)
            self._last = float(last)
        except Exception:
            return
        self._redraw()

    def _redraw(self):
        self.delete("thumb")
        w = self.winfo_width()
        h = self.winfo_height()
        if h <= 1 or w <= 1:
            return
        if self._last - self._first >= 0.999:
            self._top = 0
            self._bottom = h
            return
        # A long list would shrink the handle to a sliver, so it has a smallest
        # size and travels over what is left of the track.
        span = self._last - self._first
        size = min(h, max(self.MIN_THUMB, int(span * h)))
        top = int(round(self._first / (1.0 - span) * (h - size)))
        bottom = top + size
        self._top = top
        self._bottom = bottom
        color = (self._thumb_active if self._drag else self._thumb) or theming.plain_shade(self)
        self.create_rectangle(1, top + 1, w - 1, bottom - 1, fill=color, outline="", tags="thumb")

    def _on_press(self, event):
        h = self.winfo_height() or 1
        if self._top <= event.y <= self._bottom:
            self._drag = True
            self._offset = event.y - self._top
        else:
            self._drag = True
            self._offset = max(0, (self._bottom - self._top) // 2)
            self._move_to(event.y - self._offset, h)
        self._redraw()

    def _on_move(self, event):
        if not self._drag:
            return
        self._move_to(event.y - self._offset, self.winfo_height() or 1)

    def _on_release(self, _event):
        self._drag = False
        self._redraw()

    def _move_to(self, top, height):
        if not self.command:
            return
        track = height - (self._bottom - self._top)
        if track <= 0:
            return
        span = self._last - self._first
        frac = max(0.0, min(1.0, top / track)) * (1.0 - span)
        self.command("moveto", frac)


class HeaderDivider(tk.Canvas):
    """Grab strip in the header color with a single theme-colored line."""

    def __init__(self, master):
        super().__init__(
            master,
            width=DIVIDER_HIT,
            height=8,
            cursor="sb_h_double_arrow",
            highlightthickness=0,
            bd=0,
        )
        self.resizable = True
        self.grip_width = DIVIDER_HIT
        self.line = self.create_line(
            DIVIDER_HIT // 2, 0, DIVIDER_HIT // 2, 8,
            width=DIVIDER_LINE,
        )
        self.bind("<Configure>", self._place_line, add="+")

    def _place_line(self, _event=None):
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        x = width // 2
        try:
            inset = height // 5
            self.coords(self.line, x, inset, x, height - inset)
            self.itemconfigure(self.line, width=DIVIDER_LINE)
        except Exception:
            pass

    def apply_theme(self, palette):
        try:
            self.configure(background=palette["background"])
            self.itemconfigure(self.line, fill=palette["border"], width=DIVIDER_LINE)
        except Exception:
            pass


class SeenCommandersGUI:
    def __init__(self):
        self.plugin_dir = os.path.dirname(__file__)
        self.tree_items = {} 
        self.tree = None 
        self.name_vars = {}
        self.last_seen_vars = {}
        self.seen_count_vars = {}
        self.kills_vars = {}
        self.widgets = {}
        self.sound_vars = {}
        self.window = None
        self.parent = None
        self.plugin_parent = None
        self.scrollbar = None
        self.resize_after_id = None
        self.row_offset = 0
        self.sort_field = "last_seen"
        self.sort_asc = False
        # The history worker must not touch the tree. Updates wait here until
        # the main thread draws them. _list_reloading is true while import or
        # restore throws the old rows away and builds the new ones.
        self._gui_lock = threading.Lock()
        self._gui_pending = []
        self._list_reloading = False
        self.refresh_interval = 5000
        self.presence_poll_ms = 250        
        self.beep_inst = None
        self._refresh_id = None
        self._on_foot = False
        self._on_foot_seeded = False
        self._hide_manual = "auto"  # session-only: auto / hidden / shown
        self._plugin_header = None
        self._in_scanner = False
        self._scanner_hidden = False
        self._scanner_geometry = None
        self._scanner_restoring = False
        self.ui_cache = {
            "name": {},
            "sound": {},
            "seen_count": {},
            "kills": {},
            "last_seen": {},
        }        

        
    def display_last_seen(self, cmdr_id, info: dict) -> str:
        """Show Now for commanders in your instance, otherwise the last encounter time."""
        label = None
        try:
            label = history_inst.now_label(cmdr_id)
        except Exception:
            label = tl("Now") if history_inst.is_shown_present(cmdr_id) else None
        if label:
            return label
        return self.format_last_seen(info.get("last_seen"))

    def format_last_seen(self, ts_iso: str) -> str:
        # The full list is redrawn every few seconds and most stamps do not
        # change, so each stored stamp is converted to local text once.
        memo = self.__dict__.setdefault("_seen_text_memo", {})
        if isinstance(ts_iso, str):
            cached = memo.get(ts_iso)
            if cached is not None:
                return cached
        try:
            ts = datetime.fromisoformat(ts_iso)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            local = ts.astimezone()
            text = local.strftime(_win_datetime_format())
        except (ValueError, TypeError):
            return ts_iso
        if len(memo) > 20000:
            memo.clear()
        memo[ts_iso] = text
        return text

    

    def build_plugin_button(self, parent):
        # Leave this frame unmanaged. EDMC grids the widget plugin_app returns
        # across the whole main window. Packing it here, or raising while it
        # is built, makes EDMC drop the row. Children packed left and right
        # land on the edges of that row.
        self.plugin_parent = parent
        lifetime.set_host(parent)
        container = tk.Frame(parent)

        header = look.Header(container, tl("Beep Beep"), "beep", on_title=lambda: self.open(parent))
        header.pack(fill="x", expand=True, padx=2, pady=(3, 2))
        self._plugin_header = header
        self._refresh_plugin_header()
        return container

    def _toggle_mute(self):
        beep_inst.set_muted(not config.get_config("mute", False))
        self._refresh_plugin_header()

    def _refresh_plugin_header(self):
        """The main window row: open the list, mute, hide from mouse and Options."""
        header = getattr(self, "_plugin_header", None)
        try:
            if header is None or not header.winfo_exists():
                return
            mode = tl(self._HIDE_LABELS.get(self._hide_manual, "Detect"))
            header.set(
                title=tl("Beep Beep"),
                sub=tl("Hide from mouse: {MODE}").format(MODE=mode),
                sub_action=self.cycle_hide_manual,
                buttons=(
                    ("list", tl("Seen Commanders"), lambda: self.open(self.plugin_parent), ""),
                    ("mute", "muted" if config.get_config("mute", False) else "speaker", self._toggle_mute, ""),
                ),
                link=("options", tl("Options"), self.open_options_popup),
            )
        except tk.TclError:
            pass

    def _on_cooldown_toggle(self, enabled):
        if not enabled:
            cooldown_timer.stop()
            stop_overlay_cooldown()

    def open(self, parent):
        self.parent = parent
    
        x = config.get_config("seen_window_x", 50)
        y = config.get_config("seen_window_y", 50)
        width = config.get_config("seen_window_width", 800)
        height = config.get_config("seen_window_height", 400)
    
        width = max(100, width)
        height = max(100, height)

        self._pending_width = width

        self.topmost_var = tk.BooleanVar(value=bool(config.get_config("stay_on_top", False)))

        if self.window and self.window.winfo_exists():
            self._window_open = True
            self._track_toplevel(self.window, own=True)
            self.window.lift()
            self.build_ui(self.window)
            self._apply_topmost()
            self.apply_seen_opacity()
            self.refresh_clickthrough()
            self._apply_scanner_visibility()
            self._sync_seen_list_with_options()
            return
    
        self.window = tk.Toplevel(parent)
        # Own the pop-out before it is shown, so Windows does not treat it as
        # the process main window and deliver EDMC's close here.
        self._track_toplevel(self.window, own=True)
        self.window.title(tl("Seen Commanders"))
    
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.window.minsize(100, 100)
        self.apply_seen_opacity()  
        # Windows can reset the extended style after redraws, so make sure
        # the click-through state survives every re-map.
        self.window.bind(
            "<Map>",
            lambda _event: clickthrough.reapply(self.window.winfo_id()),
            add="+",
        )
        self.window.bind(
            "<Map>",
            lambda _event: self._on_seen_window_raised(),
            add="+",
        )
        self.window.bind(
            "<FocusIn>",
            lambda _event: self._on_seen_window_raised(),
            add="+",
        )
    
        self.window.grid_rowconfigure(2, weight=1)
        self.window.grid_columnconfigure(0, weight=1)
        self.window.grid_columnconfigure(1, weight=1)
        self.window.grid_columnconfigure(2, weight=1)
        
        
        self._window_open = True
        self.build_ui(self.window)
        self.make_tree_editable()
        self.start_auto_refresh()
        self.attach_resize_listener()
        
        
        self.tree.bind("<ButtonRelease-1>", self._enforce_column_limits, add="+")
        self.window.after(50, self._enforce_column_limits)

        self._apply_topmost()
        self.apply_seen_opacity()
        self.refresh_clickthrough()
        self._apply_scanner_visibility()
        self.window.after(150, self._on_seen_window_raised)
        self.window.after(150, self.apply_seen_opacity)
        self._sync_seen_list_with_options()

    def _apply_topmost(self, window=None):
        """Apply the saved "stay on top" preference to a window."""
        win = window if window is not None else self.window
        if not win:
            return
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        enabled = bool(config.get_config("stay_on_top", False))
        lift = not getattr(self, "_scanner_restoring", False)
        # Re-lifting Seen Commanders while Options or a confirmation is open
        # puts that dialog back behind the always-on-top list.
        if lift and win is getattr(self, "window", None) and self._has_open_dialog():
            lift = False
        set_always_on_top(win, enabled, lift=lift)
        self._schedule_topmost(win, enabled)
        lifetime.reown(win)

    def _on_seen_window_raised(self):
        """Keep stay-on-top, then put any open plugin dialog back in front."""
        self._apply_topmost()
        self._raise_open_dialogs()

    def _stacked_windows(self):
        windows = getattr(self, "_open_stack", None)
        if windows is None:
            self._open_stack = []
            windows = self._open_stack
        alive = []
        for win in windows:
            try:
                if win is not None and win.winfo_exists():
                    alive.append(win)
            except Exception:
                continue
        self._open_stack = alive
        return alive

    def _has_open_dialog(self):
        seen = getattr(self, "window", None)
        for win in self._stacked_windows():
            if win is seen:
                continue
            try:
                if win.winfo_viewable():
                    return True
            except Exception:
                continue
        return False

    def _needs_topmost_band(self, window=None, owner=None):
        """True when a dialog must stay topmost to sit above its launcher.

        Seen Commanders can be topmost while Options is owned by EDMC, which
        is not. Checking only the immediate owner drops Options, and every
        confirmation it opens, behind the list.
        """
        # Do not read ``window`` itself: _raise_in_front briefly sets
        # -topmost to get above the focused window, and a retry must not
        # treat that flash as a reason to stay in the topmost band.
        if bool(config.get_config("stay_on_top", False)):
            return True
        for candidate in (
            owner,
            getattr(self, "window", None),
            getattr(self, "options_popup", None),
        ):
            if candidate is window:
                continue
            if window_is_topmost(candidate):
                return True
        return False

    def _raise_open_dialogs(self):
        seen = getattr(self, "window", None)
        for win in self._stacked_windows():
            if win is seen:
                continue
            try:
                if not win.winfo_viewable():
                    continue
            except Exception:
                continue
            owner = None
            try:
                owner = win.master
            except Exception:
                owner = None
            self._raise_in_front(win, owner)

    def _raise_mapped_toplevels(self, host):
        """Lift message boxes and file dialogs that Tk maps under ``host``."""
        if host is None:
            return
        try:
            root = host.winfo_toplevel()
        except Exception:
            root = host
        seen = set()
        stack = [root, host]
        while stack:
            widget = stack.pop()
            marker = id(widget)
            if marker in seen:
                continue
            seen.add(marker)
            try:
                children = widget.winfo_children()
            except Exception:
                continue
            for child in children:
                stack.append(child)
                if not isinstance(child, tk.Toplevel):
                    continue
                try:
                    if not child.winfo_exists() or not child.winfo_viewable():
                        continue
                    owner = child.master
                    if self._needs_topmost_band(child, owner) or self._needs_topmost_band(host, owner):
                        child.wm_attributes("-topmost", True)
                    child.lift()
                except Exception:
                    continue

    def _show_messagebox(self, func, title, message, parent):
        """Show a Tk message box in front of the window that asked for it."""
        host = parent
        if host is not None:
            try:
                host.after(1, lambda: self._raise_mapped_toplevels(host))
                host.after(40, lambda: self._raise_mapped_toplevels(host))
                host.after(120, lambda: self._raise_mapped_toplevels(host))
            except Exception:
                pass
        return func(title, message, parent=host)

    def _ask_open_filename(self, parent, **kwargs):
        """Open a file dialog in front of the window that asked for it."""
        if parent is not None:
            try:
                parent.after(1, lambda: self._raise_mapped_toplevels(parent))
                parent.after(40, lambda: self._raise_mapped_toplevels(parent))
            except Exception:
                pass
        from tkinter import filedialog
        kwargs["parent"] = parent
        return filedialog.askopenfilename(**kwargs)

    def _schedule_topmost(self, win, enabled):
        """Reassert the X11 above flag while the window is visible.

        Some Linux window managers drop the above state when another window
        takes focus. Reapplying it keeps the window above normal windows; a
        focused fullscreen window still wins because the window manager owns
        that layer.
        """
        job = getattr(win, "_beep_topmost_job", None)
        if not enabled:
            if job:
                try:
                    win.after_cancel(job)
                except Exception:
                    pass
                win._beep_topmost_job = None
            return
        if job or not sys.platform.startswith("linux"):
            return

        def tick():
            win._beep_topmost_job = None
            if lifetime.shutting_down:
                return
            try:
                if not win.winfo_exists():
                    return
            except Exception:
                return
            if not bool(config.get_config("stay_on_top", False)):
                set_always_on_top(win, False)
                return
            set_always_on_top(win, True, lift=False)
            try:
                win._beep_topmost_job = lifetime.note_after(
                    win, win.after(TOPMOST_REASSERT_MS, tick)
                )
            except Exception:
                win._beep_topmost_job = None

        try:
            win._beep_topmost_job = lifetime.note_after(
                win, win.after(TOPMOST_REASSERT_MS, tick)
            )
        except Exception:
            win._beep_topmost_job = None

    def _track_toplevel(self, window, on_close=None, *, own=False):
        """Remember a plugin window so EDMC can exit while it is open."""
        host = getattr(self, "plugin_parent", None) or getattr(self, "parent", None)
        if host is not None:
            lifetime.set_host(host)
        lifetime.track(window, on_close=on_close, own=own)
        stacked = self._stacked_windows()
        if window not in stacked:
            stacked.append(window)
            self._open_stack = stacked

    def shutdown(self):
        """Close every plugin window and cancel its scheduled callbacks.

        The commander list is not written here. plugin_stop flushes it
        through the usual save after the windows are gone.
        """
        try:
            self._close_column_menu()
        except Exception:
            pass
        try:
            self._close_beep_mark_menu()
        except Exception:
            pass
        window = getattr(self, "window", None)
        try:
            if window is not None and window.winfo_exists():
                self.save_window_geometry()
        except Exception:
            log.exception("Could not save the Seen Commanders window position")
        popup = getattr(self, "options_popup", None)
        try:
            if popup is not None and popup.winfo_exists():
                self.save_options_geometry(popup)
        except Exception:
            log.exception("Could not save the Options window position")
        lifetime.shutdown()
        self._window_open = False
        self.window = None
        self.options_popup = None

    def _grab_when_viewable(self, popup):
        """Show a dialog without taking a modal grab.

        A grab makes Tk ignore the close sent to EDMC's window, so the
        process stays running until that dialog is closed by hand.
        """
        try:
            popup._beep_allow_grab = False
        except Exception:
            pass
        owner = None
        try:
            owner = popup.master
        except Exception:
            owner = None
        self._raise_in_front(popup, owner)

    def _raise_in_front(self, window, owner=None):
        """Show a dialog above the window the commander is using.

        Windows maps a new Toplevel behind the focused window. A topmost
        owner, such as Options while Seen Commanders stays above the game,
        hides that dialog until the dialog is topmost too.
        """
        def attempt(tries_left):
            if lifetime.shutting_down:
                return
            try:
                if not window.winfo_exists():
                    return
                window.update_idletasks()
                window.deiconify()
                keep = self._needs_topmost_band(window, owner)
                # Lift only. Forcing the foreground makes this window the
                # process main window, so an external close never reaches EDMC.
                window.wm_attributes("-topmost", True)
                window.lift()
                if not keep:
                    window.wm_attributes("-topmost", False)
                    window.lift()
            except tk.TclError:
                return
            if tries_left > 0:
                window.after(60, lambda: attempt(tries_left - 1))

        window.after(0, lambda: attempt(2))

    def _on_topmost_toggle(self, value):
        self._apply_topmost()
        for win in self._stacked_windows():
            if win is getattr(self, "window", None):
                continue
            self._apply_topmost(win)
        self._raise_open_dialogs()

    # ------------------------------------------------------------------ #
    # Hide from mouse (click-through)
    # ------------------------------------------------------------------ #
    _HIDE_MODES = ("auto", "hidden", "shown")
    _HIDE_LABELS = {"auto": "Detect", "hidden": "Hidden", "shown": "Off"}

    def set_on_foot(self, value):
        """Called from journal_entry whenever EDMC's state changes."""
        value = bool(value)
        self._on_foot_seeded = True
        if value == self._on_foot:
            return
        self._on_foot = value
        self.refresh_clickthrough()

    def set_status_on_foot(self, entry):
        """Refine on-foot from Status.json (taxi/shuttle and multicrew)."""
        if not isinstance(entry, dict):
            return
        value = on_foot_from_status(entry.get("Flags"), entry.get("Flags2"))
        if value is not None:
            self.set_on_foot(value)

    def set_scanner_focus(self, entry):
        """Hide or restore the pop-out when Status.json GuiFocus is DSS/FSS."""
        if not isinstance(entry, dict):
            return
        in_scanner = is_scanner_focus(entry.get("GuiFocus"))
        if in_scanner == self._in_scanner:
            if in_scanner:
                self._hide_for_scanner()
            return
        self._in_scanner = in_scanner
        self._apply_scanner_visibility()

    def _hide_during_scanner_enabled(self):
        return bool(config.get_config("hide_during_dss_fss", True))

    def _on_hide_during_scanner_toggle(self, value):
        self._apply_scanner_visibility()

    def _apply_scanner_visibility(self):
        if self._in_scanner and self._hide_during_scanner_enabled():
            self._hide_for_scanner()
        else:
            self._restore_from_scanner()

    def _hide_for_scanner(self):
        if self._scanner_hidden:
            return
        win = self.window
        if not win:
            return
        try:
            if not win.winfo_exists() or not win.winfo_viewable():
                return
        except Exception:
            return
        try:
            self._scanner_geometry = (
                max(100, int(win.winfo_width())),
                max(100, int(win.winfo_height())),
                int(win.winfo_x()),
                int(win.winfo_y()),
            )
        except Exception:
            self._scanner_geometry = None
        geom = self._scanner_geometry
        if geom:
            width, height, x, y = geom
            config.set_config("seen_window_x", x)
            config.set_config("seen_window_y", y)
            config.set_config("seen_window_width", width)
            config.set_config("seen_window_height", height)
            try:
                config.save_config()
            except Exception:
                pass
        try:
            win.withdraw()
            self._scanner_hidden = True
        except Exception:
            self._scanner_hidden = False

    def _restore_from_scanner(self):
        if not self._scanner_hidden:
            return
        win = self.window
        geom = self._scanner_geometry
        if not win:
            self._scanner_hidden = False
            self._scanner_geometry = None
            return
        try:
            if not win.winfo_exists():
                self._scanner_hidden = False
                self._scanner_geometry = None
                return
        except Exception:
            self._scanner_hidden = False
            self._scanner_geometry = None
            return
        self._scanner_restoring = True
        try:
            if geom:
                width, height, x, y = geom
                win.geometry(f"{width}x{height}+{x}+{y}")
            show_without_activate(win)
            self._apply_topmost(win)
            self.apply_seen_opacity()
            self.refresh_clickthrough()
        except Exception:
            log.exception("Could not restore the Seen Commanders window after DSS/FSS")
            try:
                win.deiconify()
            except Exception:
                pass
        finally:
            self._scanner_hidden = False
            self._scanner_geometry = None

            def _clear():
                self._scanner_restoring = False

            try:
                win.after(200, _clear)
            except Exception:
                self._scanner_restoring = False

    def _game_running(self):
        try:
            from monitor import monitor
            return bool(monitor.game_running())
        except Exception:
            return True

    def _current_on_foot(self):
        # Seed once from EDMC's live monitor state so the correct value is
        # known even before the first journal line after startup.
        if not self._on_foot_seeded:
            self._on_foot_seeded = True
            try:
                from monitor import monitor
                self._on_foot = bool(monitor.state.get("OnFoot"))
            except Exception:
                pass
        # EDMC catches up on the last journal at startup, which can leave
        # OnFoot set from a session that has already ended. Do not hide the
        # window for Detect mode unless the game process is actually running.
        if not self._game_running():
            return False
        return self._on_foot

    def hide_from_mouse_active(self) -> bool:
        if self._hide_manual == "hidden":
            return True
        if self._hide_manual == "shown":
            return False
        return self._current_on_foot()

    def refresh_clickthrough(self):
        """Apply the effective click-through state to the Seen window."""
        active = self.hide_from_mouse_active()
        win = self.window
        if win is not None:
            try:
                if win.winfo_exists():
                    clickthrough.apply(win.winfo_id(), active)
                    win.title(
                        tl("Seen Commanders (hidden from mouse)") if active else tl("Seen Commanders")
                    )
            except tk.TclError:
                pass
        self._update_hide_button()

    def cycle_hide_manual(self):
        """Button bar control: auto -> hidden -> shown -> auto."""
        try:
            idx = self._HIDE_MODES.index(self._hide_manual)
        except ValueError:
            idx = 0
        self._hide_manual = self._HIDE_MODES[(idx + 1) % len(self._HIDE_MODES)]
        self.refresh_clickthrough()

    def _update_hide_button(self):
        self._refresh_plugin_header()

    def refresh_language(self):
        """Show the language chosen in EDMC on windows that are already open."""
        # Settings were applied: re-read the date format on the next redraw.
        self._seen_text_memo = {}
        self._refresh_plugin_header()
        self._refresh_list_header()
        notice = getattr(self, "_options_notice", None)
        try:
            if notice is not None and notice.winfo_exists():
                notice.configure(
                    text=tl("Beep Beep Options are Open. Close Options window to edit list")
                )
        except tk.TclError:
            pass
        self.refresh_clickthrough()
        self._content_dirty = True
        self._locked_cache = None
        self._fitted_sig = None
        self._fitted_cheap = None
        if self._tree_alive():
            self._relabel_rows()
            self.sort_rows(
                config.get_config("sort_field", "last_seen"),
                config.get_config("sort_asc", False),
            )
            self._fit_columns()
        self._refresh_options_popup()

    def _relabel_rows(self):
        for cmdr_id, item_id in list(getattr(self, "tree_items", {}).items()):
            info = history_inst.seen_data.get(str(cmdr_id))
            if not isinstance(info, dict):
                info = {}
            name = self._marked_name(str(cmdr_id), self._row_text(info, "name", "unknown"))
            label = self.display_last_seen(str(cmdr_id), info)
            name_var = self.name_vars.get(str(cmdr_id))
            if name_var is not None:
                name_var.set(name)
            last_var = self.last_seen_vars.get(str(cmdr_id))
            if last_var is not None:
                last_var.set(label)
            try:
                self._set_name_cell(item_id, name)
                self.tree.set(item_id, "last_seen", label)
            except tk.TclError:
                continue

    def _refresh_options_popup(self):
        popup = getattr(self, "options_popup", None)
        try:
            if popup is None or not popup.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            popup.title(tl("Options"))
            for child in list(popup.winfo_children()):
                child.destroy()
        except tk.TclError:
            return
        self.options_menu(popup)
        self.apply_edmc_theme(popup)

    def _enforce_column_limits(self, _event=None):
        self._fit_columns()

    def _widget_width(self, widget):
        if not widget:
            return 0
        try:
            if not widget.winfo_exists():
                return 0
            return widget.winfo_width()
        except Exception:
            return 0

    def _seen_row_width(self):
        widths = []
        for widget in (getattr(self, "header_frame", None), getattr(self, "tree", None)):
            width = self._widget_width(widget)
            if width > 1:
                widths.append(width)
        if not widths:
            return 0
        return min(widths)

    def _visible_columns(self):
        enabled = self._column_enabled()
        visible = [col for col in SEEN_COLUMNS if enabled.get(col, True)]
        return visible or ["name"]

    def _column_enabled(self):
        saved = config.get_config("seen_columns_enabled", None)
        enabled = {col: True for col in SEEN_COLUMNS}
        if isinstance(saved, dict):
            for col in SEEN_COLUMNS:
                if col in saved:
                    enabled[col] = bool(saved[col])
        if not any(enabled.values()):
            enabled["name"] = True
        return enabled

    def _saved_col_widths(self):
        saved = config.get_config("seen_col_widths", None)
        return saved if isinstance(saved, dict) else {}

    def _legacy_share_save(self, saved):
        """Older builds stored Name and Sound as parts of 1000, not pixels."""
        try:
            return int(saved["name"]) + int(saved["sound"]) == 1000
        except (KeyError, TypeError, ValueError):
            return False

    def _user_fixed_widths(self):
        cached = getattr(self, "_user_fixed", None)
        if isinstance(cached, dict):
            return cached
        if not config.get_config("seen_widths_refit", False):
            # Widths saved before the columns were tightened hold the old
            # spare room. Drop them once; dragging a line saves new ones.
            config.set_config("seen_widths_refit", True)
            if not self._legacy_share_save(self._saved_col_widths()):
                config.set_config("seen_col_widths", {})
            config.save_config()
        saved = self._saved_col_widths()
        keys = ("seen_count", "kills", "last_seen")
        if not self._legacy_share_save(saved):
            keys = ("sound",) + keys
        fixed = {}
        for col in keys:
            if col not in saved:
                continue
            try:
                fixed[col] = max(1, int(saved[col]))
            except (TypeError, ValueError):
                continue
        self._user_fixed = fixed
        return fixed

    def _set_user_fixed(self, col, width):
        fixed = dict(self._user_fixed_widths())
        try:
            fixed[col] = max(1, int(width))
        except (TypeError, ValueError):
            return
        self._user_fixed = fixed

    def _migrate_legacy_sound(self, available):
        """Turn the old Name/Sound ratio into one Sound width.

        Name then keeps every new pixel when the window changes size.
        """
        if getattr(self, "_sound_migrated", False):
            return
        user = self._user_fixed_widths()
        if "sound" in user:
            self._sound_migrated = True
            return
        saved = self._saved_col_widths()
        if not self._legacy_share_save(saved):
            return
        try:
            saved_window = int(config.get_config("seen_window_width", 0) or 0)
        except (TypeError, ValueError):
            saved_window = 0
        # The first layout pass can run before the window has its real width.
        if saved_window > int(available) + 80:
            return
        try:
            share = int(saved["sound"]) / 1000.0
        except (TypeError, ValueError):
            return
        content = self._locked_widths()
        seen = int(user.get("seen_count", content.get("seen_count", 0)))
        kills = int(user.get("kills", content.get("kills", 0)))
        last_floor = int(content.get("last_seen", 0))
        last_user = user.get("last_seen")
        last = last_floor if last_user is None else max(last_floor, int(last_user))
        flex = int(available) - seen - kills - last
        sound = int(round(share * flex))
        name_min = self._min_label_width("name")
        sound_min = self._min_label_width("sound")
        if sound < sound_min or flex - sound < name_min:
            return
        self._set_user_fixed("sound", sound)
        self._sound_migrated = True
        try:
            self._save_col_widths()
        except Exception:
            self._sound_migrated = False

    def _preferred_fixed(self):
        """Widths Sound, Seen, and Last Encounter keep until the window is too narrow.

        Name is not included. It stays on the left and fills the remaining space.
        None of them starts narrower than the text it holds.
        """
        content = self._locked_widths()
        user = self._user_fixed_widths()
        # A saved width can be too narrow after EDMC's text size changes.
        return {
            col: max(int(user.get(col, content.get(col, 0))), self._fixed_floor(col))
            for col in ("sound", "seen_count", "kills", "last_seen")
        }

    def _fixed_floor(self, col):
        """Never narrower than the text in the column, with its padding."""
        return max(1, int(self._locked_widths().get(col, 0)) or self._min_label_width(col))

    def _sorted_column(self):
        return getattr(self, "_arrow_col", None) or config.get_config("sort_field", "last_seen")

    def _text_px(self, text, bold=True):
        """Pixel width of text. Results are remembered, because column fitting
        measures every row and most of the same strings come back.

        Bold by default: headers and the rows of commanders here are bold."""
        try:
            font = self._bold_font() if bold else tkFont.nametofont("TkDefaultFont")
            value = "" if text is None else str(text)
            key = (font.cget("family"), font.cget("size"), bold, value)
            memo = self.__dict__.setdefault("_px_memo", {})
            px = memo.get(key)
            if px is None:
                if len(memo) > 20000:
                    memo.clear()
                px = font.measure(value)
                memo[key] = px
            return px
        except Exception:
            return MIN_COL_WIDTH

    def _fit_text(self, text, room, bold):
        """Text cut to room pixels, ending in an ellipsis. Tk only clips it."""
        if room <= 0 or self._text_px(text, bold) <= room:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if self._text_px(text[:middle].rstrip(" /") + "\u2026", bold) <= room:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip(" /") + "\u2026"

    def _name_cell(self, item):
        """The whole name of a row, which may be shortened on screen."""
        full = self.__dict__.setdefault("_full_names", {})
        return full[item] if item in full else self.tree.set(item, "name")

    def _set_name_cell(self, item, text):
        text = str(text)
        self.__dict__.setdefault("_full_names", {})[item] = text
        width = (getattr(self, "_applied_widths", None) or {}).get("name", 0)
        shown = self._fit_text(text, width - CELL_LEFT - CELL_PAD, bool(self.tree.tag_has("here", item)))
        if self.tree.set(item, "name") != shown:
            self.tree.set(item, "name", shown)

    def _fit_names(self):
        """Shorten or restore every name after the Name column changes width."""
        names = {item: self._name_cell(item) for item in self.tree.get_children("")}
        self._full_names = names
        for item, text in names.items():
            self._set_name_cell(item, text)

    def _wide_timestamp_sample(self):
        fmt = _win_datetime_format()
        samples = []
        for stamp in (
            datetime(2026, 9, 30, 22, 59),
            datetime(2026, 12, 31, 12, 59),
            datetime(2026, 5, 28, 8, 8),
        ):
            try:
                samples.append(stamp.strftime(fmt))
            except Exception:
                continue
        if not samples:
            return ""
        return max(samples, key=self._text_px)

    def _locked_widths(self):
        if not getattr(self, "_content_dirty", True):
            cached = getattr(self, "_locked_cache", None)
            if isinstance(cached, dict):
                return cached
        locked = {}
        tree = getattr(self, "tree", None)
        tree_ok = tree is not None and tree.winfo_exists()
        column_values = self._distinct_cell_values(tree) if tree_ok else {}
        for col, label in COLUMN_LABELS:
            if col == "name":
                continue
            widest = self._text_px(tl(label))
            if col == self._sorted_column():
                # Only the sorted column shows an arrow, so only it needs the room.
                widest += self._text_px(" \u25bc")
            if col == "last_seen":
                widest = max(
                    widest,
                    self._text_px(self._wide_timestamp_sample(), bold=False),
                    self._text_px(tl("Now")),
                    self._text_px(tl("Last Seen {MINUTES}m ago").format(MINUTES=99)),
                    self._text_px(tl("Last Seen {SECONDS}s ago").format(SECONDS=59)),
                )
            if tree_ok:
                widest = max(widest, self._widest_cell(column_values.get(col, ())))
                if col == "last_seen":
                    # Dates are on ordinary rows, which are not bold.
                    widest = max(widest, self._widest_cell(column_values.get("dates", ()), bold=False))
            locked[col] = widest + CELL_LEFT + CELL_PAD
        self._locked_cache = locked
        self._content_dirty = False
        return locked

    def _distinct_cell_values(self, tree) -> dict:
        """Each column's distinct cell texts, reading every row once.

        Asking Tk for one cell at a time cost four calls per row on every
        content change, about 12,000 calls for a 3,000-row list.
        """
        wanted = [col for col, _label in COLUMN_LABELS if col != "name"]
        found = {col: set() for col in wanted}
        found["dates"] = set()
        try:
            here = set(tree.tag_has("here"))
        except Exception:
            here = set()
        try:
            items = tree.get_children("")
        except Exception:
            return found
        for item in items:
            try:
                row = tree.set(item)
            except Exception:
                continue
            for col in wanted:
                value = row.get(col)
                if value is not None:
                    plain = col == "last_seen" and item not in here
                    found["dates" if plain else col].add(str(value))
        return found

    def _widest_cell(self, values, bold=True) -> int:
        """Pixel width of the widest text. The font is looked up once per call."""
        if not values:
            return 0
        try:
            font = self._bold_font() if bold else tkFont.nametofont("TkDefaultFont")
            prefix = (font.cget("family"), font.cget("size"), bold)
        except Exception:
            return max(self._text_px(value, bold) for value in values)
        memo = self.__dict__.setdefault("_px_memo", {})
        widest = 0
        for value in values:
            key = prefix + (value,)
            px = memo.get(key)
            if px is None:
                if len(memo) > 20000:
                    memo.clear()
                try:
                    px = font.measure(value)
                except Exception:
                    px = MIN_COL_WIDTH
                memo[key] = px
            if px > widest:
                widest = px
        return widest

    def _min_label_width(self, col):
        label = tl(dict(COLUMN_LABELS).get(col, col))
        return max(36, self._text_px(label) + self._text_px(" \u25bc") + 12)

    def _column_floor(self, col):
        if col == "name":
            return max(1, self._min_label_width(col))
        return max(1, self._fixed_floor(col))

    def _apply_column_widths(self, widths):
        if not getattr(self, "tree", None) or not self.tree.winfo_exists():
            return
        visible = set(self._visible_columns())
        applied = {}
        for col, width in zip(SEEN_COLUMNS, widths):
            width = 0 if col not in visible else max(1, int(width))
            applied[col] = width
            floor = 0 if width == 0 else max(1, min(width, self._column_floor(col)))
            try:
                current = int(self.tree.column(col, "width"))
                current_min = int(self.tree.column(col, "minwidth"))
            except Exception:
                current = -1
                current_min = -1
            if current == width and current_min == floor:
                continue
            try:
                # Tk will not shrink a column until its minwidth is lowered.
                self.tree.column(col, minwidth=0)
                self.tree.column(col, width=width, stretch=False)
                self.tree.column(col, minwidth=floor)
            except Exception:
                pass
        shown = tuple(self._visible_columns())
        if getattr(self, "_display_columns", None) != shown:
            try:
                self.tree.configure(displaycolumns=shown)
            except Exception:
                pass
            self._display_columns = shown
        before = (getattr(self, "_applied_widths", None) or {}).get("name")
        self._applied_widths = applied
        if applied.get("name") != before:
            self._fit_names()

    def _apply_initial_col_widths(self, parent):
        width = self._widget_width(parent)
        if width <= 1:
            width = getattr(self, "_pending_width", None) or 0
        if not width or width <= 1:
            try:
                width = int(config.get_config("seen_window_width", 800))
            except (TypeError, ValueError):
                width = 800
        widths = layout_seen_columns(
            width,
            self._visible_columns(),
            self._preferred_fixed(),
            {col: self._min_label_width(col) for col in SEEN_COLUMNS},
        )
        self._apply_column_widths(widths)
        self._layout_tree_header(widths)

    def _fit_columns(self, persist=False):
        if getattr(self, "_resize_col", None):
            self._layout_tree_header()
            return
        if not getattr(self, "tree", None) or not self.tree.winfo_exists():
            return
        available = self._seen_row_width()
        if available <= 1:
            return
        dirty = bool(getattr(self, "_content_dirty", True))
        self._migrate_legacy_sound(available)
        user = self._user_fixed_widths()
        header = getattr(self, "header_frame", None)
        try:
            header_h = header.winfo_height() if header and header.winfo_exists() else 0
        except Exception:
            header_h = 0
        cheap = (
            available,
            tuple(self._visible_columns()),
            user.get("sound"),
            user.get("seen_count"),
            user.get("kills"),
            user.get("last_seen"),
            header_h,
        )
        # Same window size and same saved widths: do not touch the widgets.
        # Touching them schedules another resize and keeps EDMC busy.
        if not persist and not dirty and header_h > 1 and cheap == getattr(self, "_fitted_cheap", None):
            return
        widths = layout_seen_columns(
            available,
            self._visible_columns(),
            self._preferred_fixed(),
            {col: self._min_label_width(col) for col in SEEN_COLUMNS},
        )
        self._fitting = True
        try:
            self._apply_column_widths(widths)
            self._layout_tree_header(widths)
        finally:
            self._fitting = False
        if header_h > 1:
            self._fitted_cheap = cheap
            self._fitted_sig = cheap
        if persist:
            self._save_col_widths()

    def _save_col_widths(self):
        payload = {}
        for col, width in self._user_fixed_widths().items():
            payload[col] = max(1, int(width))
        config.set_config("seen_col_widths", payload)
        config.save_config()

    def _sync_column_vars(self):
        enabled = self._column_enabled()
        if not hasattr(self, "_column_vars"):
            self._column_vars = {}
        master = self.window if getattr(self, "window", None) else None
        for col, _label in COLUMN_LABELS:
            var = self._column_vars.get(col)
            if var is None:
                self._column_vars[col] = tk.BooleanVar(master=master, value=enabled[col])
            else:
                var.set(enabled[col])

    def _on_column_toggle(self, col):
        var = self._column_vars.get(col)
        enabled = self._column_enabled()
        enabled[col] = bool(var.get()) if var is not None else True
        if not any(enabled.values()):
            enabled[col] = True
            if var is not None:
                var.set(True)
        config.set_config("seen_columns_enabled", enabled)
        config.save_config()
        self._fitted_sig = None
        self._fitted_cheap = None
        self._fit_columns()

    def _close_column_menu(self):
        popup = getattr(self, "_column_menu", None)
        self._column_menu = None
        self._column_menu_redraws = []
        if popup is None:
            return
        try:
            if popup.winfo_exists():
                popup.destroy()
        except Exception:
            pass

    def _dismiss_column_menu(self, event):
        popup = getattr(self, "_column_menu", None)
        if popup is None:
            return
        try:
            if not popup.winfo_exists():
                self._column_menu = None
                return
            widget = getattr(event, "widget", None)
            if widget is not None and widget.winfo_toplevel() is popup:
                return
        except Exception:
            return
        self._close_column_menu()

    def _redraw_column_menu(self):
        for redraw in list(getattr(self, "_column_menu_redraws", []) or []):
            try:
                redraw()
            except Exception:
                pass

    def _add_column_menu_row(self, parent, col, label, palette):
        background = palette["background"]
        foreground = palette["foreground"]
        active = palette["activebackground"]
        active_foreground = palette["activeforeground"]
        row = tk.Frame(parent, background=background, highlightthickness=0, bd=0)
        row.pack(fill="x")
        size = 16
        canvas = tk.Canvas(
            row,
            width=size,
            height=size,
            background=background,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(side="left", padx=(8, 4), pady=3)
        box = canvas.create_rectangle(
            2, 2, size - 2, size - 2, width=1, outline=foreground, fill=background,
        )
        tick = canvas.create_line(
            size * 0.28, size * 0.52,
            size * 0.44, size * 0.70,
            size * 0.74, size * 0.32,
            width=2, capstyle="round", joinstyle="round", fill=foreground,
        )
        canvas._beep_check_items = (box, tick)
        canvas._beep_colors = palette
        text = tk.Label(
            row,
            text=label,
            anchor="w",
            background=background,
            foreground=foreground,
            highlightthickness=0,
            bd=0,
        )
        text.pack(side="left", fill="x", expand=True, padx=(0, 14), pady=2)

        def redraw():
            theming.paint_check(canvas, self._column_vars[col].get(), hover=row.cget("background") == active)

        def toggle(_event=None):
            var = self._column_vars[col]
            var.set(not bool(var.get()))
            self._on_column_toggle(col)
            self._redraw_column_menu()
            return "break"

        def enter(_event=None):
            row.configure(background=active)
            text.configure(background=active, foreground=active_foreground)
            redraw()

        def leave(_event=None):
            row.configure(background=background)
            text.configure(background=background, foreground=foreground)
            redraw()

        for widget in (row, canvas, text):
            widget.bind("<Button-1>", toggle)
            widget.bind("<Enter>", enter)
            widget.bind("<Leave>", leave)
        redraw()
        self._column_menu_redraws.append(redraw)

    def _pointer_root(self, event):
        try:
            return int(event.x_root), int(event.y_root)
        except Exception:
            pass
        widget = getattr(event, "widget", None)
        if widget is not None:
            try:
                return (
                    int(widget.winfo_rootx()) + int(getattr(event, "x", 0)),
                    int(widget.winfo_rooty()) + int(getattr(event, "y", 0)),
                )
            except Exception:
                pass
        return 0, 0

    def _screen_bounds(self, widget):
        """Left, top, right, bottom of the whole desktop, including other monitors."""
        if sys.platform == "win32":
            try:
                import ctypes
                user32 = ctypes.windll.user32
                left = int(user32.GetSystemMetrics(76))
                top = int(user32.GetSystemMetrics(77))
                span_w = int(user32.GetSystemMetrics(78))
                span_h = int(user32.GetSystemMetrics(79))
                if span_w > 0 and span_h > 0:
                    return left, top, left + span_w, top + span_h
            except Exception:
                pass
        try:
            left = int(widget.winfo_vrootx())
            top = int(widget.winfo_vrooty())
            return left, top, left + int(widget.winfo_vrootwidth()), top + int(widget.winfo_vrootheight())
        except Exception:
            return 0, 0, int(widget.winfo_screenwidth()), int(widget.winfo_screenheight())

    def _work_area(self, widget):
        """Usable area of the monitor the widget is on (excludes the taskbar)."""
        if sys.platform == "win32":
            try:
                import ctypes
                import ctypes.wintypes as wt

                class MONITORINFO(ctypes.Structure):
                    _fields_ = [
                        ("cbSize", wt.DWORD),
                        ("rcMonitor", wt.RECT),
                        ("rcWork", wt.RECT),
                        ("dwFlags", wt.DWORD),
                    ]

                user32 = ctypes.windll.user32
                monitor = user32.MonitorFromWindow(int(widget.winfo_toplevel().winfo_id()), 2)
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(MONITORINFO)
                if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    work = info.rcWork
                    return work.left, work.top, work.right, work.bottom
            except Exception:
                pass
        return self._screen_bounds(widget)

    def _move_popup(self, popup, x, y, keep_above=None):
        """Place a popup at x, y. keep_above is a screen y that the popup's bottom
        should not pass when it fits (the bottom edge of the window it belongs to)."""
        popup.update_idletasks()
        width = max(1, popup.winfo_reqwidth())
        height = max(1, popup.winfo_reqheight())
        left, top, right, bottom = self._work_area(popup)
        # Leave room for the window title bar, which sits outside the geometry we set.
        title_allowance = 40
        x = int(x)
        y = int(y)
        if keep_above is not None and y + height > keep_above:
            y = int(keep_above) - height
        x = min(max(x, left), max(left, right - width))
        y = min(max(y, top), max(top, bottom - height - title_allowance))
        popup.geometry(f"{width}x{height}+{x}+{y}")
        return x, y

    def _popup_column_menu(self, event):
        if not getattr(self, "window", None) or not self.window.winfo_exists():
            return "break"
        self._close_column_menu()
        self._sync_column_vars()
        palette = self._edmc_palette()
        popup = tk.Toplevel(self.window)
        self._track_toplevel(popup)
        # Keep it hidden until it has a position. A borderless window on
        # Windows otherwise opens at the top-right of the screen.
        popup.withdraw()
        popup.overrideredirect(True)
        popup.configure(background=palette["border"], highlightthickness=0, bd=0)
        try:
            popup.attributes("-topmost", window_is_topmost(self.window))
        except Exception:
            pass
        inner = tk.Frame(popup, background=palette["background"], highlightthickness=0, bd=0)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        self._column_menu = popup
        self._column_menu_redraws = []
        for col, label in COLUMN_LABELS:
            self._add_column_menu_row(inner, col, tl(label), palette)
        x, y = self._pointer_root(event)
        x, y = self._move_popup(popup, x, y)
        popup.deiconify()
        self._raise_in_front(popup, self.window)
        if not getattr(self, "_column_menu_bound", False):
            self.window.bind_all("<Button-1>", self._dismiss_column_menu, add="+")
            self._column_menu_bound = True
        popup.bind("<Escape>", lambda _e: self._close_column_menu())
        try:
            popup.focus_set()
        except Exception:
            pass
        # Windows drops the first position when the borderless window is shown.
        self._move_popup(popup, x, y)
        return "break"

    def _on_tree_configure(self, event=None):
        self._fit_columns_for_resize(event)

    def _on_header_configure(self, event=None):
        self._fit_columns_for_resize(event)

    def _fit_columns_for_resize(self, event=None):
        if getattr(self, "_fitting", False) or getattr(self, "_resize_col", None):
            return
        width = getattr(event, "width", 0) if event is not None else 0
        if width is not None and width <= 1:
            return
        if getattr(self, "_fit_job", None):
            return
        window = getattr(self, "window", None)
        if not window or not window.winfo_exists():
            self._fit_columns()
            return

        def run():
            self._fit_job = None
            if getattr(self, "_resize_col", None):
                return
            self._fit_columns()

        try:
            self._fit_job = window.after_idle(run)
        except Exception:
            self._fit_columns()
        
        
    def attach_resize_listener(self):
        if not self.window or not self.window.winfo_exists():
            return
    
        self.resize_after_id = None 
    
        def on_resize(event):
            if not self.window or not self.window.winfo_exists():
                return
            if event.widget is not self.window:
                return

            self._fit_columns_for_resize(event)

            if self.resize_after_id:
                try:
                    self.window.after_cancel(self.resize_after_id)
                except Exception:
                    pass

            self.resize_after_id = self.window.after(
                300,
                self.save_window_geometry
            )


    
        self.window.bind("<Configure>", on_resize)
        
        def on_window_close():
            self._window_open = False
            self._cancel_selection_clear()
            layout_job = getattr(self, "_header_layout_job", None)
            if layout_job:
                try:
                    self.window.after_cancel(layout_job)
                except Exception:
                    pass
                self._header_layout_job = None
            job = getattr(self.window, "_beep_topmost_job", None)
            if job:
                try:
                    self.window.after_cancel(job)
                except Exception:
                    pass
                self.window._beep_topmost_job = None
            try:
                clickthrough.forget(self.window.winfo_id())
            except Exception:
                pass
            self.save_window_geometry()
            self.window.destroy()

        self._track_toplevel(self.window, on_window_close, own=True)
        self.window.protocol("WM_DELETE_WINDOW", on_window_close)


    def save_window_geometry(self):
        if getattr(self, "_scanner_hidden", False):
            return
        width = max(100, self.window.winfo_width())
        height = max(100, self.window.winfo_height())
        x = self.window.winfo_x()
        y = self.window.winfo_y()

        config.set_config("seen_window_x", x)
        config.set_config("seen_window_y", y)
        config.set_config("seen_window_width", width)
        config.set_config("seen_window_height", height)
        config.save_config()

        self.resize_after_id = None


    def apply_seen_opacity(self, value=None):
        if value is None:
            value = config.get_config("seen_window_opacity", 100)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 100
        value = max(10, min(100, value))
        window = self.window
        if not window or not window.winfo_exists():
            return
        try:
            window.attributes("-alpha", value / 100.0)
        except tk.TclError:
            pass
        # Tk's -alpha write can rebuild the extended style and drop the
        # click-through bits set with SetWindowLong (observed at alpha 1.0),
        # so re-assert the current state after every opacity change.
        try:
            self.refresh_clickthrough()
        except Exception:
            pass
        lifetime.reown(window)


    def make_tree_editable(self):
        self.tree.bind("<Double-1>", self.on_tree_double_click_popup)
        self.tree.bind("<Return>", self.on_tree_enter_pressed)
        # No prior row context menu — headers use Button-3 for columns only.
        self.tree.bind("<Button-3>", self._popup_beep_mark_menu)
        self.tree.bind("<Control-Button-1>", self._popup_beep_mark_menu)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_selection, add="+")
        self.tree.bind("<ButtonPress-1>", self._on_selection_press, add="+")
        self.tree.bind("<ButtonRelease-1>", self._on_selection_release, add="+")
        self.tree.bind("<KeyPress>", self._on_selection_key, add="+")
        self.tree.bind("<KeyRelease>", self._on_selection_key, add="+")

    def _edit_popup_open(self) -> bool:
        popup = getattr(self, "_edit_popup", None)
        if popup is None:
            return False
        try:
            return bool(popup.winfo_exists())
        except Exception:
            return False

    def _selection_busy(self) -> bool:
        """True while an edit, a modifier, or a click gesture should keep the bar."""
        if self._edit_popup_open():
            return True
        if getattr(self, "_selection_keys", None):
            return True
        if getattr(self, "_selection_gesture", False):
            return True
        return False

    def _cancel_selection_clear(self) -> None:
        job = getattr(self, "_selection_clear_job", None)
        self._selection_clear_job = None
        window = getattr(self, "window", None)
        if not job or window is None:
            return
        try:
            window.after_cancel(job)
        except Exception:
            pass

    def _arm_selection_clear(self) -> None:
        """Start the clear delay over. Each new click calls this again."""
        self._cancel_selection_clear()
        if self._selection_busy():
            return
        window = getattr(self, "window", None)
        tree = getattr(self, "tree", None)
        if window is None or tree is None:
            return
        try:
            if not tree.selection():
                return
            self._selection_clear_job = window.after(SELECTION_CLEAR_MS, self._clear_tree_selection)
        except Exception:
            self._selection_clear_job = None

    def _clear_tree_selection(self) -> None:
        self._selection_clear_job = None
        if self._selection_busy():
            self._arm_selection_clear()
            return
        tree = getattr(self, "tree", None)
        if tree is None:
            return
        self._clearing_selection = True
        try:
            selected = tree.selection()
            if selected:
                tree.selection_remove(selected)
        except Exception:
            pass
        finally:
            self._clearing_selection = False

    def _on_tree_selection(self, _event=None):
        if getattr(self, "_clearing_selection", False):
            return
        if self._selection_busy():
            self._cancel_selection_clear()
            return
        self._arm_selection_clear()

    def _on_selection_press(self, event):
        state = getattr(event, "state", 0) or 0
        # Shift or Control: the selection gesture is still going.
        if state & 0x1 or state & 0x4:
            self._selection_gesture = True
            self._cancel_selection_clear()

    def _on_selection_release(self, event=None):
        self._selection_gesture = False
        state = getattr(event, "state", 0) or 0
        if state & 0x1 or state & 0x4:
            self._cancel_selection_clear()
            return
        if not self._selection_busy():
            self._arm_selection_clear()

    def _on_selection_key(self, event):
        if event.keysym not in ("Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        held = getattr(self, "_selection_keys", None)
        if held is None:
            held = set()
            self._selection_keys = held
        kind = str(getattr(event, "type", ""))
        if "Release" in kind:
            held.discard(event.keysym)
            if not self._selection_busy():
                self._arm_selection_clear()
        else:
            held.add(event.keysym)
            self._cancel_selection_clear()

    def on_tree_enter_pressed(self, _event):
        if self._options_are_open():
            return
        selection = self.tree.selection()
        if not selection:
            return
    
        row_id = selection[0]
        cmdr_id = next((k for k, v in self.tree_items.items() if v == row_id), None)
        if not cmdr_id:
            return
    
        bbox = self.tree.bbox(row_id)
        if bbox:
            x, y, width, height = bbox
            x_root = self.tree.winfo_rootx() + x + width // 2
            y_root = self.tree.winfo_rooty() + y + height // 2
        else:
            x_root = self.tree.winfo_rootx() + 50
            y_root = self.tree.winfo_rooty() + 50
    
        class FakeEvent:
            def __init__(self, y, x_root, y_root):
                self.y = y
                self.x_root = x_root
                self.y_root = y_root            
            
    
        e = FakeEvent(y + height // 2, x_root, y_root)
    
        self.on_tree_double_click_popup(e)        
    

    _BEEP_MARK_ITEMS = (
        ("not_here", "Not here (shown as Now)"),
        ("no_beep", "No beep (missed)"),
        ("extra_beep", "Extra beep (unexpected)"),
        ("beeped_early", "Beeped early"),
        ("beeped_late", "Beeped late"),
        ("interdiction", "Interdiction"),
        ("killed", "Killed"),
        ("wrong_name", "Wrong name"),
    )

    def _tree_cmdr_at_event(self, event):
        """Commander id under the pointer, or the current selection."""
        row_id = None
        try:
            row_id = self.tree.identify_row(getattr(event, "y", 0))
        except Exception:
            row_id = None
        if not row_id:
            selection = self.tree.selection()
            row_id = selection[0] if selection else None
        if not row_id:
            return None
        return next((k for k, v in self.tree_items.items() if v == row_id), None)

    def _popup_beep_mark_menu(self, event):
        """Right-click a Seen Commanders row to log a troubleshooting mark."""
        if self._options_are_open():
            return
        cmdr_id = self._tree_cmdr_at_event(event)
        if not cmdr_id:
            return "break"
        try:
            self.tree.selection_set(self.tree_items[cmdr_id])
        except Exception:
            pass
        self._close_beep_mark_menu()
        palette = self._edmc_palette()
        popup = tk.Toplevel(self.window)
        self._track_toplevel(popup)
        popup.withdraw()
        popup.overrideredirect(True)
        try:
            popup.attributes("-topmost", window_is_topmost(self.window))
        except Exception:
            pass
        bg = palette["background"]
        fg = palette["foreground"]
        active_bg = palette.get("activebackground") or bg
        active_fg = palette.get("activeforeground") or fg
        popup.configure(background=palette["border"])
        inner = tk.Frame(popup, background=bg, highlightthickness=0, bd=0)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        def add_separator():
            tk.Frame(inner, height=1, background=palette["border"]).pack(fill="x", padx=8, pady=3)

        def add_naming_item(text, action):
            item = tk.Label(
                inner, text=text, anchor="w", background=bg, foreground=fg, padx=10, pady=3, cursor="hand2",
            )
            item.pack(fill="x")
            item.bind("<Enter>", lambda _e: item.configure(background=active_bg, foreground=active_fg))
            item.bind("<Leave>", lambda _e: item.configure(background=bg, foreground=fg))

            def run(_e):
                self._close_beep_mark_menu()
                action()

            item.bind("<Button-1>", run)

        info = history_inst.seen_data.get(cmdr_id)
        if isinstance(info, dict) and is_unknown_name(info.get("name")):
            try:
                options = history_inst.candidate_names(cmdr_id)
            except Exception:
                options = []
            for option in options[:6]:
                add_naming_item(
                    tl("This is {NAME}").format(NAME=option),
                    lambda value=option: self.save_commanders([(cmdr_id, value, None)]),
                )
            if self._several_unnamed_here(cmdr_id):
                px, py = self._pointer_root(event)
                add_naming_item(
                    tl("Name everyone here..."), lambda: self.open_naming_window(cmdr_id, px + 20, py - 20),
                )
            if inner.winfo_children():
                add_separator()
        title = tk.Label(
            inner,
            text=tl("Report beep issue"),
            anchor="w",
            background=bg,
            foreground=palette["muted"],
            font=self._bold_font(),
            padx=10,
            pady=4,
        )
        title.pack(fill="x")
        for kind, label in self._BEEP_MARK_ITEMS:
            row = tk.Label(
                inner,
                text=tl(label),
                anchor="w",
                background=bg,
                foreground=fg,
                padx=10,
                pady=3,
                cursor="hand2",
            )
            row.pack(fill="x")

            def enter(_e, w=row, ab=active_bg, af=active_fg):
                w.configure(background=ab, foreground=af)

            def leave(_e, w=row, b=bg, f=fg):
                w.configure(background=b, foreground=f)

            def click(_e, k=kind, lab=tl(label), cid=cmdr_id):
                self._close_beep_mark_menu()
                self._mark_beep_issue(k, lab, cid)

            row.bind("<Enter>", enter)
            row.bind("<Leave>", leave)
            row.bind("<Button-1>", click)
        add_separator()
        remove_row = tk.Label(
            inner,
            text=tl("Remove from list..."),
            anchor="w",
            background=bg,
            foreground=fg,
            padx=10,
            pady=3,
            cursor="hand2",
        )
        remove_row.pack(fill="x")

        def remove_enter(_e, w=remove_row, ab=active_bg, af=active_fg):
            w.configure(background=ab, foreground=af)

        def remove_leave(_e, w=remove_row, b=bg, f=fg):
            w.configure(background=b, foreground=f)

        def remove_click(_e, cid=cmdr_id):
            self._close_beep_mark_menu()
            self._confirm_remove_commander(cid)

        remove_row.bind("<Enter>", remove_enter)
        remove_row.bind("<Leave>", remove_leave)
        remove_row.bind("<Button-1>", remove_click)
        self._beep_mark_menu = popup
        x, y = self._pointer_root(event)
        x, y = self._move_popup(popup, x, y)
        popup.deiconify()
        self._raise_in_front(popup, self.window)
        if not getattr(self, "_beep_mark_menu_bound", False):
            self.window.bind_all("<Button-1>", self._dismiss_beep_mark_menu, add="+")
            self._beep_mark_menu_bound = True
        popup.bind("<Escape>", lambda _e: self._close_beep_mark_menu())
        try:
            popup.focus_set()
        except Exception:
            pass
        self._move_popup(popup, x, y)
        return "break"

    def save_commanders(self, entries):
        """Save names and sounds set by hand. entries: (id, name, sound or None to keep it)."""
        for cmdr_id, new_name, new_sound in entries:
            info = history_inst.seen_data.get(cmdr_id)
            if not isinstance(info, dict):
                continue
            new_sound = new_sound or str(info.get("sound") or "neutral")
            add_alias(info, info.get("name"), new_name)
            info["name"] = new_name
            info["sound"] = new_sound
            history_inst.note_manual_name(cmdr_id)
            if cmdr_id in self.name_vars:
                self.name_vars[cmdr_id].set(new_name)
            if cmdr_id in self.sound_vars:
                self.sound_vars[cmdr_id].set(new_sound)
            row_id = self.tree_items.get(cmdr_id)
            if row_id:
                self._set_name_cell(row_id, new_name)
                self.tree.set(row_id, "sound", self._sound_text(new_sound))
                self.tree.set(row_id, "last_seen", self.display_last_seen(cmdr_id, info))
        history_inst.save_seen_commanders()
        self.sort_rows(config.get_config("sort_field", "last_seen"), config.get_config("sort_asc", False))

    def _several_unnamed_here(self, cmdr_id) -> bool:
        """True when this commander is one of two or more unnamed ones here."""
        try:
            ids = history_inst.unnamed_here()
        except Exception:
            return False
        return len(ids) > 1 and str(cmdr_id) in ids

    def open_naming_window(self, cmdr_id, x, y):
        current = getattr(self, "_edit_popup", None)
        try:
            if current is not None and current.winfo_exists():
                current.destroy()
        except tk.TclError:
            pass
        popup = NamingWindow(self, cmdr_id)
        # Shares the editor's slot, so the row highlight stays while it is open.
        self._edit_popup = popup.window

        def forget(event, editor=popup.window):
            if event.widget is not editor:
                return
            if getattr(self, "_edit_popup", None) is editor:
                self._edit_popup = None
            self._arm_selection_clear()

        popup.window.bind("<Destroy>", forget, add="+")
        self._cancel_selection_clear()
        popup.show(x, y)

    def _confirm_remove_commander(self, cmdr_id):
        cmdr_id = str(cmdr_id)
        info = history_inst.seen_data.get(cmdr_id)
        name = info.get("name", cmdr_id) if isinstance(info, dict) else cmdr_id
        answer = self._show_messagebox(
            messagebox.askyesno,
            tl("Remove commander"),
            tl(
                "Remove {NAME} (id {ID}) from the seen list?{CR}{CR}"
                "Only a backup restore brings it back. If the game still lists this commander, "
                "they will reappear as a new row when next seen."
            ).format(NAME=name, ID=cmdr_id),
            self.window,
        )
        if not answer:
            return
        try:
            history_inst.remove_commander(cmdr_id)
        except Exception as err:
            self._show_messagebox(
                messagebox.showerror,
                tl("Remove commander"),
                tl("Could not remove: {ERROR}").format(ERROR=shown_error(err)),
                self.window,
            )
            return
        self._remove_tree_row(cmdr_id)

    def _remove_tree_row(self, cmdr_id):
        item = self.tree_items.pop(cmdr_id, None)
        if item:
            try:
                self.tree.delete(item)
            except Exception:
                pass
        for store in (self.name_vars, self.sound_vars, self.last_seen_vars, self.seen_count_vars, self.kills_vars):
            store.pop(cmdr_id, None)

    def _dismiss_beep_mark_menu(self, event):
        menu = getattr(self, "_beep_mark_menu", None)
        if not menu:
            return
        try:
            if event.widget == menu or str(event.widget).startswith(str(menu)):
                return
        except Exception:
            pass
        self._close_beep_mark_menu()

    def _close_beep_mark_menu(self):
        menu = getattr(self, "_beep_mark_menu", None)
        self._beep_mark_menu = None
        if not menu:
            return
        try:
            menu.destroy()
        except Exception:
            pass

    def _mark_beep_issue(self, kind, label, cmdr_id):
        try:
            history_inst.record_beep_mark(kind, cmdr_id)
        except Exception:
            log.exception("Failed to record beep mark for %s", cmdr_id)
            self._flash_mark_feedback(tl("Mark failed"))
            return
        self._flash_mark_feedback(tl("Marked: {LABEL}").format(LABEL=label))

    def _flash_mark_feedback(self, text):
        """Brief on-window confirmation; does not add a permanent UI control."""
        win = getattr(self, "window", None)
        if not win or not win.winfo_exists():
            return
        job = getattr(self, "_mark_feedback_job", None)
        if job:
            try:
                win.after_cancel(job)
            except Exception:
                pass
        tip = getattr(self, "_mark_feedback", None)
        if tip is not None:
            try:
                tip.destroy()
            except Exception:
                pass
        palette = self._edmc_palette()
        bg = palette["background"]
        fg = palette["foreground"]
        tip = tk.Label(win, text=text, background=bg, foreground=fg, padx=8, pady=4, relief="solid", bd=1)
        tip.place(relx=0.5, rely=0.02, anchor="n")
        self._mark_feedback = tip

        def hide():
            self._mark_feedback_job = None
            self._mark_feedback = None
            try:
                tip.destroy()
            except Exception:
                pass

        self._mark_feedback_job = win.after(1800, hide)

    def on_tree_double_click_popup(self, event):

        if self._options_are_open():
            return
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
    
        cmdr_id = next((k for k, v in self.tree_items.items() if v == row_id), None)
        if not cmdr_id:
            return
    
        info = history_inst.seen_data[cmdr_id]
        unnamed = is_unknown_name(info.get("name"))
        if unnamed and self._several_unnamed_here(cmdr_id):
            self.open_naming_window(cmdr_id, event.x_root + 20, event.y_root - 20)
            return
    
        popup = tk.Toplevel(self.window)
        # Keep hidden until it is placed, then show once. Moving a visible window
        # after it opens lets Windows hand keyboard focus to whatever is under the mouse.
        popup.withdraw()
        self._track_toplevel(popup)
        popup.title(tl("Edit Commander {NAME}").format(NAME=info.get("name", "unknown")))
        popup.transient(self.window)
        popup.bind("<Escape>", lambda e: popup.destroy())
        self._edit_popup = popup

        def forget_edit(event, editor=popup):
            if event.widget is not editor:
                return
            if getattr(self, "_edit_popup", None) is editor:
                self._edit_popup = None
            self._arm_selection_clear()

        popup.bind("<Destroy>", forget_edit)
        self._cancel_selection_clear()
    
    
        tk.Label(popup, text=tl("Name:")).grid(row=0, column=0, padx=5, pady=5, sticky="w")
        name_var = tk.StringVar(value=info.get("name", "unknown"))
        # exportselection=False: the Treeview row selection must not clear this entry's highlight.
        name_entry = tk.Entry(popup, textvariable=name_var, exportselection=False)
        name_entry.grid(row=0, column=1, padx=5, pady=5)
        name_entry.focus_set()
        name_entry.selection_range(0, tk.END)
        name_entry.icursor(0)

        def _popup_regained_focus(e):
            # Topmost toggles and lifts (and the periodic topmost reassert) can give the
            # window itself the focus and drop the entry. Return it to the name box.
            if e.widget is popup:
                try:
                    name_entry.focus_set()
                except tk.TclError:
                    pass

        popup.bind("<FocusIn>", _popup_regained_focus, add="+")

        tk.Label(popup, text=tl("Sound:")).grid(row=1, column=0, padx=5, pady=5, sticky="w")
        
        sound_key = info.get("sound", "neutral").lower()
        sound_var = tk.StringVar(value=sound_key.capitalize())
        
        combo = tk.OptionMenu(
            popup,
            sound_var,
            *[s.capitalize() for s in sound_inst.sound_files]
        )
        combo.configure(width=14, anchor="w")
        combo.grid(row=1, column=1, padx=5, pady=5, sticky="w")
        
        tk.Button(
            popup,
            text=tl("▶ Play"),
            command=lambda: beep_inst.play_sound(sound_var.get().lower())
        ).grid(row=1, column=2, padx=5, pady=5, sticky="w")


        
        opened_as = name_var.get()

        def save_popup_changes():
            name = name_var.get()
            if name == opened_as:
                # Not edited. The plugin may have named them while this was open.
                row = history_inst.seen_data.get(cmdr_id)
                name = (row.get("name") if isinstance(row, dict) else None) or name
            self.save_commanders([(cmdr_id, name, sound_var.get().lower())])
            popup.destroy()
  
        options = []
        if unnamed:
            try:
                options = history_inst.candidate_names(cmdr_id)
            except Exception:
                options = []
        if options:
            # Names seen with this commander. One click saves.
            tk.Label(popup, text=tl("Could be:")).grid(row=2, column=0, padx=5, pady=5, sticky="nw")
            picks = tk.Frame(popup)
            picks.grid(row=2, column=1, columnspan=2, padx=5, pady=5, sticky="w")
            for index, option in enumerate(options[:8]):
                tk.Button(
                    picks,
                    text=option,
                    command=lambda value=option: (name_var.set(value), save_popup_changes()),
                ).grid(row=index // 2, column=index % 2, padx=2, pady=2, sticky="w")
        theming.set_role(
            tk.Button(popup, text=tl("Save"), width=10, command=save_popup_changes), "primary",
        ).grid(row=3, column=0, columnspan=3, padx=5, pady=(10, 4), sticky="e")
        popup.configure(padx=8, pady=8)
    
        def open_sound_menu(_event=None):
            try:
                menu = combo["menu"]
                menu.post(combo.winfo_rootx(), combo.winfo_rooty() + combo.winfo_height())
            except Exception:
                pass

        def on_name_enter(_event):
            typed = name_var.get().strip()
            if unnamed and typed and not is_unknown_name(typed):
                # Naming someone new: Enter saves. The sound can be set first or later.
                save_popup_changes()
                return "break"
            combo.focus_set()
            open_sound_menu()
            return "break"
    
        name_entry.bind("<Return>", on_name_enter)
    
        def on_combo_enter(_event):
            save_popup_changes()
            return "break"
    
        combo.bind("<Return>", on_combo_enter)
        combo.bind("<KP_Enter>", on_combo_enter)

        # Theme and topmost first, so the size used for placement is final.
        self._apply_topmost(popup)
        self.apply_edmc_theme(popup)
        window_bottom = self.window.winfo_rooty() + self.window.winfo_height()
        # Place the popup beside the pointer, not under it. A pointer on the popup
        # border shows the resize cursor and a click there moves focus away from the entry.
        self._move_popup(popup, event.x_root + 20, event.y_root - 20, keep_above=window_bottom)
        name_entry.focus_set()
        self._grab_when_viewable(popup)

        def focus_name_when_mapped():
            # Tk ignores focus and selection set before the popup is mapped.
            # Set them again once it shows, so the name is ready to type over.
            # No grab and no focus_force, so closing still reaches EDMC.
            try:
                if not popup.winfo_exists() or not popup.winfo_viewable():
                    popup.after(50, focus_name_when_mapped)
                    return
                popup.lift()
                name_entry.focus_set()
                name_entry.selection_range(0, tk.END)
                name_entry.icursor(0)
            except tk.TclError:
                pass

        popup.after(80, focus_name_when_mapped)

    def build_ui(self, parent):
        sort_field = config.get_config("sort_field", "last_seen")
        sort_asc = config.get_config("sort_asc", False)
    
        if not hasattr(self, "tree") or not self.tree or not self.tree.winfo_exists() or self.tree.master != parent:
            for attr in ["scrollbar", "tree", "header_frame", "list_header"]:
                if hasattr(self, attr) and getattr(self, attr) and getattr(self, attr).winfo_exists():
                    getattr(self, attr).destroy()
                    
            style = ttk.Style(parent)
            default_font = tkFont.nametofont("TkDefaultFont")
            row_height = default_font.metrics("linespace") + 7
            style.configure("Beep.Treeview", rowheight=row_height)
    
            self.tree = ttk.Treeview(parent, columns=SEEN_COLUMNS, show="", style="Beep.Treeview")
            self.tree.grid(row=2, column=0, columnspan=3, sticky="nsew")

            self.list_header = look.Header(parent, tl("Seen Commanders"), "beep", slim=True)
            self.list_header.grid(row=0, column=0, columnspan=4, sticky="ew", padx=4, pady=(4, 0))
            self._refresh_list_header()

            self.header_frame = tk.Frame(parent, height=row_height + 6)
            self.header_frame.grid(row=1, column=0, columnspan=3, sticky="ew")
            self.header_frame.grid_propagate(False)
            self.header_frame.bind("<Button-3>", self._popup_column_menu)
            self.header_frame.bind("<Control-Button-1>", self._popup_column_menu)
            self.header_labels = {}
            self.header_handles = {}
            for _col, _label in COLUMN_LABELS:
                _lbl = tk.Label(
                    self.header_frame,
                    text=tl(_label),
                    anchor="e" if _col in NUMBER_COLUMNS else "w",
                    cursor="hand2",
                    font=look.fonts(self.header_frame)["head"],
                    bd=0,
                    highlightthickness=0,
                    padx=0,
                )
                _lbl.bind("<Button-1>", lambda _e, c=_col: self.on_header_click(c))
                _lbl.bind("<Button-3>", self._popup_column_menu)
                _lbl.bind("<Control-Button-1>", self._popup_column_menu)
                self.header_labels[_col] = _lbl
            self._header_rule = theming.set_role(tk.Frame(self.header_frame, height=1), "rule")
            self._header_rule.place(relx=0, rely=1.0, y=-1, relwidth=1.0, height=1)
            for _col in ("sound", "seen_count", "kills", "last_seen"):
                _handle = HeaderDivider(self.header_frame)
                self._bind_divider(_handle, _col)
                self.header_handles[_col] = _handle

            self.tree.column("name", anchor="w")
            self.tree.column("sound", anchor="w")
            self.tree.column("seen_count", anchor="e")
            self.tree.column("kills", anchor="e")
            self.tree.column("last_seen", anchor="w")

            for _col in SEEN_COLUMNS:
                try:
                    self.tree.column(_col, stretch=False, minwidth=MIN_COL_WIDTH)
                except Exception:
                    pass
            self._apply_initial_col_widths(parent)

            self.scrollbar = ThemedScrollbar(parent, command=self.tree.yview)
            self.tree.configure(yscroll=self.scrollbar.set)
            self.scrollbar.grid(row=2, column=3, sticky="ns")

            parent.grid_rowconfigure(2, weight=1)
            for col in range(3):
                parent.grid_columnconfigure(col, weight=1)

            self.tree.bind("<Configure>", self._on_tree_configure, add="+")
            self.header_frame.bind("<Configure>", self._on_header_configure, add="+")
            # Schedule on the window. An idle callback on the header itself
            # still fires after that header is destroyed and reports an error.
            self._header_layout_job = parent.after_idle(self._layout_tree_header)
    
            self.widgets.clear()
            self.sound_vars.clear()
            self.name_vars.clear()
            self.last_seen_vars.clear()
            self.seen_count_vars.clear()
            self.kills_vars.clear()
            self.tree_items = {}

        with history_inst._data_lock:
            # Copy the ids first. The history worker can insert a row while
            # this list is built, and that used to raise and leave the tree empty.
            new_ids = [cmdr_id for cmdr_id in list(history_inst.seen_data) if cmdr_id not in self.tree_items]
        if new_ids:
            self.add_rows(new_ids)
    
        self.sort_rows(sort_field, sort_asc)

        self.apply_edmc_theme_to_window(parent)

    def _refresh_list_header(self):
        """The band over the list: its name and Options."""
        header = getattr(self, "list_header", None)
        try:
            if header is None or not header.winfo_exists():
                return
            header.set(
                title=tl("Seen Commanders"),
                buttons=(("options", tl("Options"), self.open_options_popup, ""),),
            )
        except tk.TclError:
            pass

    def _bind_divider(self, divider, col):
        if divider.resizable:
            divider.bind("<ButtonPress-1>", lambda _e, c=col: self._start_col_resize(_e, c))
            divider.bind("<B1-Motion>", self._do_col_resize)
            divider.bind("<ButtonRelease-1>", self._end_col_resize)
            try:
                divider.configure(cursor="sb_h_double_arrow")
            except Exception:
                pass
        divider.bind("<Button-3>", self._popup_column_menu)
        divider.bind("<Control-Button-1>", self._popup_column_menu)

    def _divider_can_resize(self, col, shown):
        if col not in shown or col == "name":
            return False
        return shown.index(col) > 0

    def _layout_tree_header(self, widths=None, _event=None):
        tree = getattr(self, "tree", None)
        header = getattr(self, "header_frame", None)
        if not tree or not tree.winfo_exists():
            return
        if not header or not header.winfo_exists():
            return
        if widths is None:
            stored = getattr(self, "_applied_widths", None) or {}
            widths = []
            for col in SEEN_COLUMNS:
                if col in stored:
                    widths.append(stored[col])
                    continue
                try:
                    widths.append(int(tree.column(col, "width")))
                except Exception:
                    widths.append(0)
        height = header.winfo_height()
        if height <= 1:
            height = header.winfo_reqheight()
        if height <= 1:
            return
        limit = header.winfo_width()
        visible = self._visible_columns()
        width_map = dict(zip(SEEN_COLUMNS, widths))
        for handle in getattr(self, "header_handles", {}).values():
            if handle and handle.winfo_exists():
                handle.place_forget()
        x = 0
        shown = [col for col in SEEN_COLUMNS if col in visible and width_map.get(col, 0) > 0]
        for index, col in enumerate(shown):
            width = max(0, int(width_map.get(col, 0)))
            if limit > 1 and x >= limit:
                width = 0
            elif limit > 1:
                width = min(width, limit - x)
            label = self.header_labels.get(col)
            if label and label.winfo_exists():
                if width <= 0:
                    label.place_forget()
                else:
                    inset = min(6, max(0, width // 6))
                    if col in NUMBER_COLUMNS:
                        # Ends where the numbers below it end.
                        label.place(x=x + inset, y=0, width=max(1, width - inset - CELL_PAD), height=height - 1)
                    else:
                        label.place(x=x + inset, y=0, width=max(1, width - inset), height=height - 1)
            handle = self.header_handles.get(col)
            if handle and handle.winfo_exists() and index > 0 and width > 0:
                grip = getattr(handle, "grip_width", DIVIDER_HIT)
                can_resize = self._divider_can_resize(col, shown)
                handle.configure(cursor="sb_h_double_arrow" if can_resize else "")
                hx = x - grip // 2
                if limit > 1:
                    hx = min(max(0, hx), max(0, limit - grip))
                handle.place(x=hx, y=0, width=grip, height=height - 1)
                tk.Misc.lift(handle)
            x += width
        for col, label in self.header_labels.items():
            if col not in shown and label and label.winfo_exists():
                label.place_forget()

    def _start_col_resize(self, event, col):
        shown = [c for c in self._visible_columns() if int((getattr(self, "_applied_widths", None) or {}).get(c, 0)) > 0]
        if not self._divider_can_resize(col, shown):
            return
        applied = getattr(self, "_applied_widths", None) or {}
        visible = set(self._visible_columns())
        self._resize_col = col
        self._resize_x0 = event.x_root
        self._resize_start = {
            c: int(applied.get(c, 0)) if c in visible else 0
            for c in SEEN_COLUMNS
        }

    def _resize_widths(self, start, col, delta):
        """Drag the line on the left of ``col``.

        Moving right shrinks that column. Name stays on the left and takes the
        space. The other columns keep their widths, so a line further right
        stays on that column's edge.
        """
        widths = {c: int(start.get(c, 0)) for c in SEEN_COLUMNS}
        total = sum(widths.values())
        order = [c for c in SEEN_COLUMNS if widths[c] > 0]
        if total <= 0 or col not in order or order.index(col) == 0:
            return widths
        absorber = "name" if widths.get("name", 0) > 0 else order[order.index(col) - 1]
        if absorber == col:
            return widths
        requested = int(start[col]) - int(delta)
        floor = self._fixed_floor(col)
        absorb_floor = self._min_label_width(absorber) if absorber == "name" else self._fixed_floor(absorber)
        others = total - int(start[col]) - int(start[absorber])
        cap = total - others - max(1, absorb_floor)
        if cap < 1:
            cap = 1
        low = floor if floor <= cap else 1
        chosen = int(min(max(requested, low), cap))
        widths[col] = chosen
        widths[absorber] = total - others - chosen
        return widths

    def _do_col_resize(self, event):
        col = getattr(self, "_resize_col", None)
        start = getattr(self, "_resize_start", None)
        if col not in SEEN_COLUMNS or not start:
            return
        delta = int(event.x_root - self._resize_x0)
        widths = self._resize_widths(start, col, delta)
        ordered = [widths[c] for c in SEEN_COLUMNS]
        self._apply_column_widths(ordered)
        self._layout_tree_header(ordered)

    def _end_col_resize(self, _event=None):
        col = getattr(self, "_resize_col", None)
        if not col:
            return
        applied = getattr(self, "_applied_widths", None) or {}
        start = getattr(self, "_resize_start", None) or {}
        if col in ("sound", "seen_count", "kills", "last_seen"):
            new_w = int(applied.get(col, 0))
            if abs(new_w - int(start.get(col, new_w))) >= 2:
                self._set_user_fixed(col, new_w)
        self._resize_col = None
        self._resize_start = None
        self._fitted_sig = None
        self._fitted_cheap = None
        self._fit_columns(persist=True)

    def apply_edmc_theme_to_window(self, parent):
        palette = self._edmc_palette()
        background = palette["background"]
        foreground = palette["foreground"]
        try:
            parent.configure(background=background)
        except Exception:
            pass
        style = ttk.Style(parent)
        style.configure(
            "Beep.Treeview", background=background, fieldbackground=background, foreground=foreground,
            borderwidth=0, relief="flat",
        )
        # The rows only. The default layout draws its own box around them.
        style.layout("Beep.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Beep.Treeview.Cell", padding=(CELL_LEFT - TK_CELL_PAD, 0, CELL_PAD - TK_CELL_PAD, 0))
        style.map(
            "Beep.Treeview",
            background=[("selected", palette["selection"])],
            foreground=[("selected", foreground)],
        )
        if getattr(self, "tree", None) and self.tree.winfo_exists():
            try:
                self.tree.configure(style="Beep.Treeview")
                self.tree.tag_configure(
                    "here", foreground=palette["highlight"], background=palette["here"], font=self._bold_font(),
                )
            except Exception:
                pass
        self.apply_edmc_theme(parent)

   
    def _options_owner(self):
        """Window that should own the Options dialog.

        The button lives on the main EDMC row, and Seen Commanders may be
        closed, so the dialog cannot depend on that window.
        """
        for candidate in (getattr(self, "plugin_parent", None), self.window):
            if not candidate:
                continue
            try:
                if not candidate.winfo_exists():
                    continue
                return candidate.winfo_toplevel()
            except Exception:
                continue
        return None

    def open_options_popup(self):
        owner = self._options_owner()
        if owner is None:
            return
        existing = getattr(self, "options_popup", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_set()
                self._raise_in_front(existing, existing.master)
                self._set_seen_list_locked(True)
                return
        except Exception:
            pass
        popup = tk.Toplevel(owner)
        self._track_toplevel(popup)
        popup.title(tl("Options"))
        popup.transient(owner)

        self.options_popup = popup
        self._apply_topmost(popup)

        self.restore_options_geometry(popup)

    
        self.options_menu(popup)
        self.apply_edmc_theme(popup)
    
        popup.grid_rowconfigure(0, weight=1)
        popup.grid_columnconfigure(0, weight=1)
        
        self.attach_options_resize_listener(popup)
        self._grab_when_viewable(popup)
        self._set_seen_list_locked(True)

    def _options_are_open(self):
        popup = getattr(self, "options_popup", None)
        try:
            return popup is not None and popup.winfo_exists()
        except tk.TclError:
            return False

    def _sync_seen_list_with_options(self):
        self._set_seen_list_locked(self._options_are_open())

    def _set_seen_list_locked(self, locked):
        """Replace the commander list while Options is open.

        The list comes back when that window closes, which is when editing
        is allowed again.
        """
        if lifetime.shutting_down:
            return
        window = getattr(self, "window", None)
        try:
            if not window or not window.winfo_exists():
                return
        except tk.TclError:
            return

        notice = getattr(self, "_options_notice", None)
        pieces = (
            (getattr(self, "header_frame", None), {"row": 1, "column": 0, "columnspan": 3, "sticky": "ew"}),
            (getattr(self, "tree", None), {"row": 2, "column": 0, "columnspan": 3, "sticky": "nsew"}),
            (getattr(self, "scrollbar", None), {"row": 2, "column": 3, "sticky": "ns"}),
        )
        if locked:
            editor = getattr(self, "_edit_popup", None)
            try:
                if editor is not None and editor.winfo_exists():
                    editor.destroy()
            except tk.TclError:
                pass
            for widget, _grid in pieces:
                try:
                    if widget is not None and widget.winfo_exists():
                        widget.grid_remove()
                except tk.TclError:
                    pass
            if notice is None or not notice.winfo_exists():
                notice = tk.Label(
                    window,
                    text=tl("Beep Beep Options are Open. Close Options window to edit list"),
                    justify="center",
                    anchor="center",
                )
                self._options_notice = notice

                def fit_notice(_event=None, label=notice, host=window):
                    try:
                        width = host.winfo_width()
                        if width > 80:
                            label.configure(wraplength=width - 48)
                    except tk.TclError:
                        pass

                window.bind("<Configure>", fit_notice, add="+")
                fit_notice()
            notice.grid(row=1, column=0, rowspan=2, columnspan=4, sticky="nsew", padx=24, pady=24)
            try:
                self._theme_widget(notice, self._edmc_palette())
            except Exception:
                pass
            return

        try:
            if notice is not None and notice.winfo_exists():
                notice.grid_remove()
        except tk.TclError:
            pass
        for widget, grid in pieces:
            try:
                if widget is not None and widget.winfo_exists():
                    widget.grid(**grid)
            except tk.TclError:
                pass
        try:
            job = getattr(self, "_header_layout_job", None)
            if job:
                window.after_cancel(job)
            self._header_layout_job = window.after_idle(self._layout_tree_header)
        except Exception:
            pass

    def _edmc_palette(self):
        """EDMC's theme colours, resolved by whichever plugin window is open."""
        for name in ("window", "options_popup", "plugin_parent", "parent"):
            widget = getattr(self, name, None)
            try:
                if widget is not None and widget.winfo_exists():
                    return theming.palette(widget)
            except tk.TclError:
                continue
        return theming.palette(tk._get_default_root())

    def _bold_font(self):
        font = getattr(self, "_bold", None)
        base = tkFont.nametofont("TkDefaultFont")
        look = (str(base), base.cget("family"), base.cget("size"), base._tk)
        if font is None or self._bold_look != look:
            font = base.copy()
            font.configure(weight="bold")
            self._bold, self._bold_look = font, look
        return font

    def retheme(self):
        """Recolour what is open. EDMC's theme can change while it runs."""
        self._theme_seen = theming.edmc_colors()
        self._refresh_plugin_header()
        for name, apply in (
            ("window", self.apply_edmc_theme_to_window),
            ("options_popup", self.apply_edmc_theme),
            ("_edit_popup", self.apply_edmc_theme),
        ):
            widget = getattr(self, name, None)
            try:
                if widget is not None and widget.winfo_exists():
                    apply(widget)
            except tk.TclError:
                continue

    def note_prefs_changed(self):
        """EDMC may switch its theme just after it tells plugins."""
        self.retheme()
        host = getattr(self, "plugin_parent", None)
        try:
            if host is not None and host.winfo_exists():
                lifetime.note_after(host, host.after(500, self.retheme))
        except tk.TclError:
            pass

    def _walk_widgets(self, widget):
        yield widget
        try:
            children = widget.winfo_children()
        except Exception:
            children = []
        for child in children:
            yield from self._walk_widgets(child)

    def _theme_widget(self, widget, palette):
        if isinstance(widget, ThemedScrollbar):
            widget.apply_theme(palette)
            return
        if isinstance(widget, HeaderDivider):
            widget.apply_theme(palette)
            return
        if isinstance(widget, look.Header):
            widget.refresh()
            return
        if isinstance(widget, ttk.Combobox):
            self._theme_combobox(widget, palette)
            return
        if isinstance(widget, tk.Listbox):
            opts = {}
            if palette.get("background"):
                opts["background"] = palette["background"]
                opts["highlightbackground"] = palette["background"]
            if palette.get("foreground"):
                opts["foreground"] = palette["foreground"]
            if palette.get("activebackground"):
                opts["selectbackground"] = palette["activebackground"]
            if palette.get("activeforeground"):
                opts["selectforeground"] = palette["activeforeground"]
            opts.update(relief="flat", bd=0, highlightthickness=1, highlightcolor=palette["border"], activestyle="none")
            opts["highlightbackground"] = palette["border"]
            try:
                widget.configure(**opts)
            except Exception:
                pass
            return
        role = getattr(widget, "_beep_role", None)
        try:
            if isinstance(widget, tk.Button):
                theming.style_button(widget, palette)
                return
            if isinstance(widget, tk.Menubutton):
                theming.style_dropdown(widget, palette, tkFont.nametofont("TkDefaultFont"))
                return
            if role == "rule":
                widget.configure(background=palette["border"])
                return
            if role == "slider":
                widget.configure(
                    background=palette["foreground"], activebackground=palette["highlight"],
                    troughcolor=palette["hover"], highlightthickness=0, bd=0, sliderrelief="flat",
                )
                return
            if getattr(widget, "_beep_check_items", None):
                widget._beep_colors = palette
                theming.paint_check(widget, getattr(widget, "_beep_checked", False))
                return
            keys = widget.keys()
        except Exception:
            return
        background = palette.get("background")
        foreground = palette.get("foreground")
        config_dict = {}
        is_container = isinstance(widget, (tk.Frame, tk.LabelFrame, tk.Toplevel, tk.Canvas))
        is_text = isinstance(widget, (tk.Label, tk.Button, tk.Checkbutton, tk.Radiobutton, tk.Menubutton))
        is_scale = isinstance(widget, tk.Scale)
        is_scrollbar = isinstance(widget, tk.Scrollbar)

        if background:
            if (is_container or is_text or is_scale or is_scrollbar) and "background" in keys:
                config_dict["background"] = background
            if (is_container or is_text or is_scale or is_scrollbar) and "highlightbackground" in keys:
                config_dict["highlightbackground"] = background
            if (is_text or is_scale) and palette.get("activebackground") and "activebackground" in keys:
                config_dict["activebackground"] = palette["activebackground"]
            if (is_scale or is_scrollbar) and "troughcolor" in keys:
                config_dict["troughcolor"] = background
            # Focus ring on the options scroll canvas takes the EDMC background, so it does not show.
            if isinstance(widget, tk.Canvas) and "highlightcolor" in keys:
                config_dict["highlightcolor"] = background

        if foreground:
            if (is_text or is_scale) and "foreground" in keys:
                config_dict["foreground"] = foreground
                if role == "heading":
                    config_dict["foreground"] = palette["highlight"]
                elif role == "hint":
                    config_dict["foreground"] = palette["muted"]
            if (is_text or is_scale) and palette.get("activeforeground") and "activeforeground" in keys:
                config_dict["activeforeground"] = palette["activeforeground"]
            if (is_text or is_scale) and palette.get("disabledforeground") and "disabledforeground" in keys:
                config_dict["disabledforeground"] = palette["disabledforeground"]
            if isinstance(widget, tk.LabelFrame) and "foreground" in keys:
                config_dict["foreground"] = foreground

        if isinstance(widget, tk.Entry):
            if background:
                config_dict["background"] = palette["surface"]
                config_dict["disabledbackground"] = background
                config_dict["disabledforeground"] = palette["muted"]
                config_dict.update(relief="flat", bd=3, highlightthickness=1)
                if "highlightbackground" in keys:
                    config_dict["highlightbackground"] = palette["border"]
                if "highlightcolor" in keys:
                    config_dict["highlightcolor"] = foreground or background
                if "insertbackground" in keys:
                    config_dict["insertbackground"] = foreground or background
            if foreground:
                config_dict["foreground"] = foreground
            if "selectbackground" in keys:
                config_dict["selectbackground"] = palette.get("activebackground") or background
            if "selectforeground" in keys:
                config_dict["selectforeground"] = palette.get("activeforeground") or foreground

        if config_dict:
            try:
                widget.configure(**config_dict)
            except Exception:
                pass

    def _theme_combobox(self, combo, palette):
        background = palette.get("background")
        foreground = palette.get("foreground")
        activebackground = palette.get("activebackground") or background
        activeforeground = palette.get("activeforeground") or foreground
        try:
            style = ttk.Style(combo)
            style.configure(
                "Beep.TCombobox",
                fieldbackground=background,
                background=background,
                foreground=foreground,
                arrowcolor=foreground,
                bordercolor=background,
                lightcolor=background,
                darkcolor=background,
                selectbackground=activebackground,
                selectforeground=activeforeground,
            )
            style.map(
                "Beep.TCombobox",
                fieldbackground=[("readonly", background), ("disabled", background)],
                background=[("readonly", background), ("disabled", background)],
                foreground=[("readonly", foreground), ("disabled", foreground)],
                arrowcolor=[("readonly", foreground), ("disabled", foreground)],
                selectbackground=[("readonly", activebackground)],
                selectforeground=[("readonly", activeforeground)],
            )
            combo.configure(style="Beep.TCombobox")
        except Exception:
            pass
        try:
            combo.option_add("*TCombobox*Listbox.background", background)
            combo.option_add("*TCombobox*Listbox.foreground", foreground)
            combo.option_add("*TCombobox*Listbox.selectBackground", activebackground)
            combo.option_add("*TCombobox*Listbox.selectForeground", activeforeground)
        except Exception:
            pass

    def apply_edmc_theme(self, popup):
        palette = self._edmc_palette()
        for widget in self._walk_widgets(popup):
            self._theme_widget(widget, palette)
        self._theme_titlebar(popup)
        try:
            popup.after(150, lambda: self._theme_titlebar(popup))
        except Exception:
            pass

    def _theme_titlebar(self, window):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            handle = window.winfo_id()
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(handle, 2)
            if not hwnd:
                hwnd = handle
            dark = ctypes.c_int(1 if theming.is_dark(self._edmc_palette()["background"]) else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            palette = self._edmc_palette()
            background = palette.get("background")
            foreground = palette.get("foreground")
            if background:
                value = ctypes.c_uint(self._colorref(window, background))
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(value), ctypes.sizeof(value))
            if foreground:
                value = ctypes.c_uint(self._colorref(window, foreground))
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    def _colorref(self, window, color):
        try:
            r, g, b = window.winfo_rgb(color)
        except Exception:
            return 0
        return ((b >> 8) & 0xFF) << 16 | ((g >> 8) & 0xFF) << 8 | ((r >> 8) & 0xFF)

    
    def on_header_click(self, field):
        if getattr(self, "sort_field", None) == field:
            self.sort_asc = not self.sort_asc
        else:
            self.sort_field = field
            self.sort_asc = field != "last_seen"
    
        config.set_config("sort_field", self.sort_field)
        config.set_config("sort_asc", self.sort_asc)
        config.save_config()
    
        self.sort_rows(self.sort_field, self.sort_asc)
    
    def _tree_alive(self):
        tree = getattr(self, "tree", None)
        if tree is None:
            return False
        try:
            return bool(tree.winfo_exists())
        except tk.TclError:
            return False

    def _row_text(self, info, key, default):
        if not isinstance(info, dict):
            return default
        value = info.get(key, default)
        if isinstance(value, str) and value:
            return value
        return default

    @staticmethod
    def _sound_text(sound):
        return str(sound).capitalize()

    @staticmethod
    def _kills_text(kills):
        return str(kills or 0)

    def _mark_here_rows(self, present):
        """Give the rows of commanders here now the highlight colour."""
        shown = getattr(self, "_here_rows", frozenset())
        if present != shown:
            self._content_dirty = True
        for cmdr_id in present ^ shown:
            item = self.tree_items.get(cmdr_id)
            if item:
                self.tree.item(item, tags=("here",) if cmdr_id in present else ())
                self._set_name_cell(item, self._name_cell(item))
        self._here_rows = present

    def _sound_key(self, info):
        """A sound name the row can store. A bad value must not abort the list."""
        sound = info.get("sound") if isinstance(info, dict) else None
        if not isinstance(sound, str) or not sound.strip():
            fallback = getattr(sound_inst, "neutral", None)
            sound = fallback if isinstance(fallback, str) and fallback else "neutral"
        sound_key = sound.strip().lower()
        files = getattr(sound_inst, "sound_files", None)
        try:
            if files is not None and sound_key not in files:
                sound_key = "neutral"
        except TypeError:
            pass
        return sound_key

    def _commander_sort_value(self, cmdr_id, sort_field):
        """Sort from the saved row, not from the on-screen text variables.

        Rebuilding the list clears those variables before the rows exist.
        Looking them up raised KeyError and left only the column headers.
        """
        info = history_inst.seen_data.get(cmdr_id)
        if not isinstance(info, dict):
            info = {}
        if sort_field == "name":
            return self._row_text(info, "name", "").lower()
        if sort_field == "sound":
            return self._sound_key(info)
        if sort_field == "kills":
            try:
                return int(info.get("kills", 0) or 0)
            except (TypeError, ValueError):
                return 0
        if sort_field == "seen_count":
            try:
                return int(info.get("seen_count", 0) or 0)
            except (TypeError, ValueError):
                return 0
        if sort_field == "last_seen":
            raw = info.get("last_seen", "")
            try:
                ts = datetime.fromisoformat(raw) if isinstance(raw, str) else None
                if ts is None:
                    raise ValueError
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                ts = datetime(1, 1, 1, tzinfo=timezone.utc)
            try:
                here = 1 if history_inst.is_shown_present(cmdr_id) else 0
            except Exception:
                here = 0
            return (here, ts)
        return str(cmdr_id)

    def _ensure_row_vars(self, cmdr_id, info):
        name = self._marked_name(cmdr_id, self._row_text(info, "name", "unknown"))
        self.name_vars.setdefault(cmdr_id, tk.StringVar(value=name))
        if cmdr_id not in self.sound_vars:
            self.sound_vars[cmdr_id] = tk.StringVar(value=self._sound_key(info))
        self.last_seen_vars.setdefault(cmdr_id, tk.StringVar(value=self.display_last_seen(cmdr_id, info)))
        seen = info.get("seen_count", 0) if isinstance(info, dict) else 0
        kills = info.get("kills", 0) if isinstance(info, dict) else 0
        try:
            seen = int(seen or 0)
        except (TypeError, ValueError):
            seen = 0
        try:
            kills = int(kills or 0)
        except (TypeError, ValueError):
            kills = 0
        self.seen_count_vars.setdefault(cmdr_id, tk.StringVar(value=str(seen)))
        self.kills_vars.setdefault(cmdr_id, tk.StringVar(value=self._kills_text(kills)))

    def _insert_tree_row(self, cmdr_id):
        values = (
            self.name_vars[cmdr_id].get(),
            self._sound_text(self.sound_vars[cmdr_id].get()),
            self.seen_count_vars[cmdr_id].get(),
            self.kills_vars[cmdr_id].get(),
            self.last_seen_vars[cmdr_id].get(),
        )
        here = cmdr_id in getattr(self, "_here_rows", ())
        item = self.tree.insert("", "end", values=values, tags=("here",) if here else ())
        self._set_name_cell(item, values[0])
        self.tree_items[cmdr_id] = item
        self.widgets[cmdr_id] = {}
        self._remember_cells(cmdr_id, values)
        self._content_dirty = True

    def add_rows(self, cmdr_ids: list[str]):
        if not hasattr(self, "tree_items"):
            self.tree_items = {}
        if not hasattr(self, "widgets"):
            self.widgets = {}
        if not self._tree_alive():
            return

        for cmdr_id in cmdr_ids:
            if cmdr_id in self.tree_items:
                continue
            info = history_inst.seen_data.get(cmdr_id)
            if not isinstance(info, dict):
                continue
            self._ensure_row_vars(cmdr_id, info)
            self._insert_tree_row(cmdr_id)
        # sort_rows puts them in column order. It reads the saved rows, so it
        # can run after the text variables were cleared and created again.
        self._row_order = None

    def add_or_update_commander(self, data):
        """Show sightings on the Tk thread. The history worker calls this too.

        Do not touch the widgets from the worker. Even winfo_exists() raises
        there, and a tree update during a reload used to hit a half-built list.
        """
        if threading.current_thread() is not threading.main_thread():
            if not getattr(self, "_window_open", False):
                return
            with self._gui_lock:
                self._gui_pending.append(data)
            return
        if getattr(self, "_list_reloading", False):
            with self._gui_lock:
                self._gui_pending.append(data)
            return
        window = getattr(self, "window", None)
        try:
            open_ = window is not None and window.winfo_exists()
        except tk.TclError:
            open_ = False
        if not open_:
            return
        self._apply_commander_rows(data)

    def _flush_gui_pending(self):
        if getattr(self, "_list_reloading", False):
            return
        with self._gui_lock:
            pending = self._gui_pending
            self._gui_pending = []
        for data in pending:
            try:
                self._apply_commander_rows(data)
            except Exception:
                log.exception("Failed to show a commander update")

    def _apply_commander_rows(self, data):
        if not isinstance(data, list):
            data = [data]

        new_cmdr_ids = []
        tree_alive = self._tree_alive() and self.window and self.window.winfo_exists()

        for info in data:
            if not isinstance(info, dict) or "commander_id" not in info:
                continue
            cmdr_id = info["commander_id"]
            cmdr_id_str = str(cmdr_id)
            self._ensure_row_vars(cmdr_id_str, info)
            # A later sighting must replace the text, not keep the first value.
            self.name_vars[cmdr_id_str].set(self._marked_name(cmdr_id_str, self._row_text(info, "name", "unknown")))
            self.sound_vars[cmdr_id_str].set(self._sound_key(info))
            self.last_seen_vars[cmdr_id_str].set(self.display_last_seen(cmdr_id_str, info))
            try:
                seen = int(info.get("seen_count", 0) or 0)
            except (TypeError, ValueError):
                seen = 0
            try:
                kills = int(info.get("kills", 0) or 0)
            except (TypeError, ValueError):
                kills = 0
            self.seen_count_vars[cmdr_id_str].set(str(seen))
            self.kills_vars[cmdr_id_str].set(self._kills_text(kills))

            item_id = self.tree_items.get(cmdr_id_str)
            if tree_alive:
                if item_id:
                    values = (
                        self.name_vars[cmdr_id_str].get(),
                        self._sound_text(self.sound_vars[cmdr_id_str].get()),
                        str(seen),
                        self._kills_text(kills),
                        self.last_seen_vars[cmdr_id_str].get(),
                    )
                    prev = (getattr(self, "_cell_snapshot", {}) or {}).get(cmdr_id_str)
                    if prev != values:
                        self._set_name_cell(item_id, values[0])
                        self.tree.set(item_id, "sound", values[1])
                        self.tree.set(item_id, "seen_count", values[2])
                        self.tree.set(item_id, "kills", values[3])
                        self.tree.set(item_id, "last_seen", values[4])
                        self._remember_cells(cmdr_id_str, values)
                        if prev is None or prev[1:] != values[1:]:
                            self._content_dirty = True
                            self._fitted_cheap = None
                else:
                    new_cmdr_ids.append(cmdr_id_str)

        if new_cmdr_ids and tree_alive:
            self.add_rows(new_cmdr_ids)

        if tree_alive:
            sort_field = config.get_config("sort_field", "last_seen") or self.sort_field
            sort_asc = config.get_config("sort_asc", False)
            if sort_asc is None:
                sort_asc = self.sort_asc
            self.sort_rows(sort_field, sort_asc)
       
    def _refresh_header_text(self, sort_field, sort_asc):
        """Mark the sorted column with an arrow: up for ascending, down for descending."""
        labels = getattr(self, "header_labels", None) or {}
        moved = self._sorted_column() != sort_field
        self._arrow_col = sort_field
        names = {col: tl(label) for col, label in COLUMN_LABELS}
        for col, label in labels.items():
            text = names.get(col, col).upper()
            if col == sort_field:
                text += " \u25b2" if sort_asc else " \u25bc"
            try:
                if label.cget("text") != text:
                    label.configure(text=text)
                theming.set_role(label, "heading" if col == sort_field else "hint")
                self._theme_widget(label, self._edmc_palette())
            except Exception:
                pass
        if moved:
            self._content_dirty = True
            self._fit_columns()

    def sort_rows(self, sort_field, sort_asc):
        self._refresh_header_text(sort_field, sort_asc)
        if not hasattr(self, "tree") or not self.window or not self.window.winfo_exists():
            return        
        
        with history_inst._data_lock:
            ids = list(history_inst.seen_data)
        sorted_ids = sorted(
            ids,
            key=lambda cmdr_id: self._commander_sort_value(cmdr_id, sort_field),
            reverse=not bool(sort_asc),
        )
        order = [cmdr_id for cmdr_id in sorted_ids if self.tree_items.get(cmdr_id)]
        previous = getattr(self, "_row_order", None)
        if previous == order:
            return
        live = list(previous or [])
        for index, cmdr_id in enumerate(order):
            if index < len(live) and live[index] == cmdr_id:
                continue
            item_id = self.tree_items.get(cmdr_id)
            if not item_id:
                continue
            try:
                current = live.index(cmdr_id)
            except ValueError:
                current = -1
            try:
                self.tree.move(item_id, "", index)
            except Exception:
                continue
            if current >= 0:
                live.pop(current)
                live.insert(index, cmdr_id)
            else:
                live.insert(index, cmdr_id)
        self._row_order = order

    def _remember_cells(self, cmdr_id, values):
        snapshot = getattr(self, "_cell_snapshot", None)
        if not isinstance(snapshot, dict):
            snapshot = {}
            self._cell_snapshot = snapshot
        snapshot[cmdr_id] = tuple(values)

    def _refresh_unknown_names(self):
        """Keep the possible names on unnamed rows current as visits end."""
        for cmdr_id, data in list(history_inst.seen_data.items()):
            if not isinstance(data, dict) or not is_unknown_name(data.get("name")):
                continue
            item_id = self.tree_items.get(cmdr_id)
            if not item_id:
                continue
            try:
                text = self._shown_name(cmdr_id, data)
                if self._name_cell(item_id) != text:
                    self._set_name_cell(item_id, text)
                    var = self.name_vars.get(cmdr_id)
                    if var is not None:
                        var.set(text)
                    self._content_dirty = True
            except Exception:
                continue

    def _marked_name(self, cmdr_id, name: str) -> str:
        """Saved name, with ' ?' when another saved row uses the same name, and
        the possible names on an unnamed row."""
        if is_unknown_name(name):
            try:
                options = history_inst.candidate_names(cmdr_id)
            except Exception:
                options = []
            if options:
                shown = " / ".join(options[:4]) + (" / …" if len(options) > 4 else "")
                # Names first: a narrow column used to cut them off.
                return "%s: %s" % (name, shown)
            return name
        try:
            shared = history_inst.shared_name_ids()
        except Exception:
            return name
        return name + " ?" if str(cmdr_id) in shared else name

    def _shown_name(self, cmdr_id, info) -> str:
        try:
            provisional = history_inst.session_name(cmdr_id)
        except Exception:
            provisional = None
        if provisional:
            return provisional
        return self._marked_name(cmdr_id, self._row_text(info, "name", "unknown"))

    def _refresh_now_rows(self):
        """Keep the Now / last-heard text current. Quiet rows stay the normal color."""
        if not self._tree_alive():
            return
        try:
            here = history_inst.instance_ids()
        except Exception:
            return
        try:
            shared = set(history_inst.shared_name_ids())
        except Exception:
            shared = None
        if shared is not None and shared != getattr(self, "_last_shared_names", None):
            self._last_shared_names = shared
            for cmdr_id, item_id in list(self.tree_items.items()):
                info = history_inst.seen_data.get(str(cmdr_id))
                if not isinstance(info, dict):
                    continue
                marked = self._marked_name(str(cmdr_id), self._row_text(info, "name", "unknown"))
                var = self.name_vars.get(str(cmdr_id))
                if var is not None:
                    var.set(marked)
                try:
                    if self._name_cell(item_id) != marked:
                        self._set_name_cell(item_id, marked)
                except Exception:
                    continue
        for cmdr_id in here:
            item_id = self.tree_items.get(str(cmdr_id))
            if not item_id:
                continue
            info = history_inst.seen_data.get(str(cmdr_id))
            if not isinstance(info, dict):
                info = {}
            try:
                label = self.display_last_seen(str(cmdr_id), info)
                name = self._shown_name(str(cmdr_id), info)
                if self.tree.set(item_id, "last_seen") != label:
                    self.tree.set(item_id, "last_seen", label)
                if self._name_cell(item_id) != name:
                    self._set_name_cell(item_id, name)
            except Exception:
                continue

    def refresh_gui(self):
        if not self.tree or not self.tree.winfo_exists():
            return
        present = frozenset(cid for cid in list(history_inst.seen_data) if history_inst.is_shown_present(cid))
        if present != getattr(self, "_sorted_present", None):
            self._sorted_present = present
            self.sort_rows(config.get_config("sort_field", "last_seen"), config.get_config("sort_asc", False))
        snapshot = getattr(self, "_cell_snapshot", None)
        if not isinstance(snapshot, dict):
            snapshot = {}
            self._cell_snapshot = snapshot
        self._refresh_unknown_names()
        changed = False
        for cmdr_id, data in list(history_inst.seen_data.items()):
            item_id = self.tree_items.get(cmdr_id)
            if not item_id:
                continue
            try:
                new_time = self.display_last_seen(cmdr_id, data)
                new_count = str(data.get("seen_count", 0))
                new_kills = self._kills_text(data.get("kills", 0))
            except Exception:
                continue
            prev = snapshot.get(cmdr_id)
            if prev and prev[2] == new_count and prev[3] == new_kills and prev[4] == new_time:
                continue
            try:
                self.tree.set(item_id, "last_seen", new_time)
                self.tree.set(item_id, "seen_count", new_count)
                self.tree.set(item_id, "kills", new_kills)
            except Exception:
                continue
            if prev:
                snapshot[cmdr_id] = (prev[0], prev[1], new_count, new_kills, new_time)
            else:
                snapshot[cmdr_id] = ("", "", new_count, new_kills, new_time)
            changed = True
        if not changed:
            return
        self._content_dirty = True
        self._fitted_sig = None
        self._fitted_cheap = None
        self._fit_columns()


    def start_auto_refresh(self):
    
        if self._refresh_id:
            try:
                self.window.after_cancel(self._refresh_id)
            except Exception:
                pass
    
        def refresh():
            if lifetime.shutting_down:
                return
            if not self.window or not self.window.winfo_exists():
                return

            try:
                redraw()
            except Exception:
                # One bad pass must not stop the list from updating for good.
                log.exception("Seen list refresh failed; trying again")

            self._refresh_id = lifetime.note_after(
                self.window,
                self.window.after(self.presence_poll_ms, refresh),
            )

        def redraw():
            # Sightings reported by the history worker are drawn here, on the Tk thread.
            self._flush_gui_pending()
            # Presence changes (the Now group) show up on the short poll, so arrivals
            # appear right away. The full pass over every row stays on the slow timer.
            present = frozenset(cid for cid in list(history_inst.seen_data) if history_inst.is_shown_present(cid))
            now = time.monotonic()
            if theming.edmc_colors() != getattr(self, "_theme_seen", None):
                self.retheme()
            if self._tree_alive():
                self._mark_here_rows(present)
            self._refresh_now_rows()
            if present != getattr(self, "_sorted_present", None) or now - getattr(self, "_last_full_refresh", 0.0) >= self.refresh_interval / 1000:
                self._last_full_refresh = now
                self.refresh_gui()
    
        refresh()

    
        
    def attach_options_resize_listener(self, popup):
        resize_after_id = None
    
        def on_resize(_event):
            nonlocal resize_after_id
            if resize_after_id:
                try:
                    popup.after_cancel(resize_after_id)
                except Exception:
                    pass
            resize_after_id = popup.after(300, lambda: self.save_options_geometry(popup))
    
        popup.bind("<Configure>", on_resize)
    
        def on_window_close():
            self.save_options_geometry(popup)
            if getattr(self, "options_popup", None) is popup:
                self.options_popup = None
            popup.destroy()
            self._set_seen_list_locked(False)

        def on_destroy(event):
            if event.widget is not popup:
                return
            if getattr(self, "options_popup", None) is popup:
                self.options_popup = None
            self._set_seen_list_locked(False)

        self._track_toplevel(popup, on_window_close)
        popup.protocol("WM_DELETE_WINDOW", on_window_close)
        popup.bind("<Destroy>", on_destroy)
    
    
    
    def save_options_geometry(self, popup):
        if not popup or not popup.winfo_exists():
            return
    
        width = max(100, popup.winfo_width())
        height = max(100, popup.winfo_height())
        x = popup.winfo_x()
        y = popup.winfo_y()
    
        config.set_config("options_window_x", x)
        config.set_config("options_window_y", y)
        config.set_config("options_window_width", width)
        config.set_config("options_window_height", height)
        config.save_config()
    
    
    def restore_options_geometry(self, popup):
        width = config.get_config("options_window_width", None)
        height = config.get_config("options_window_height", None)
        x = config.get_config("options_window_x", None)
        y = config.get_config("options_window_y", None)
    

        if width is None or height is None or x is None or y is None:
            screen_width = popup.winfo_screenwidth()
            screen_height = popup.winfo_screenheight()
            width = min(600, screen_width - 100)
            height = min(800, screen_height - 100)
            x = (screen_width - width) // 2   
            y = (screen_height - height) // 2 


        popup.geometry(f"{width}x{height}+{x}+{y}")
        
    def open_sounds_folder(self):
        import subprocess
        import platform
        folder = os.path.join(self.plugin_dir, "sounds")
        os.makedirs(folder, exist_ok=True)
        system = platform.system()
        if system == "Windows":
            os.startfile(folder)
        elif system == "Darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def open_recordings_folder(self):
        import subprocess
        import platform
        try:
            folder = os.path.join(history_inst.plugin_dir, "recordings")
            os.makedirs(folder, exist_ok=True)
            system = platform.system()
            if system == "Windows":
                os.startfile(folder)
            elif system == "Darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception:
            log.exception("Could not open the recordings folder")

    def open_backups_folder(self):
        import subprocess
        import platform
        folder = history_inst.backup_dir
        os.makedirs(folder, exist_ok=True)
        system = platform.system()
        if system == "Windows":
            os.startfile(folder)
        elif system == "Darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def open_seen_commanders_folder(self):
        import subprocess
        import platform
        folder = os.path.dirname(history_inst.json_file_path)
        if not folder or not os.path.isdir(folder):
            return
        system = platform.system()
        if system == "Windows":
            os.startfile(folder)
        elif system == "Darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def _destroy_window(self, widget):
        try:
            if widget is not None and widget.winfo_exists():
                widget.destroy()
        except tk.TclError:
            pass

    def _show_spelling_notice(self, owner, message, title=None):
        """Show one short spelling result above the window the commander is using."""
        if title is None:
            title = tl("Spelling changes")
        host = None
        for candidate in (
            owner,
            getattr(self, "options_popup", None),
            getattr(self, "window", None),
            getattr(self, "parent", None),
        ):
            try:
                if candidate is not None and candidate.winfo_exists():
                    host = candidate
                    break
            except tk.TclError:
                continue
        if host is None:
            return
        popup = tk.Toplevel(host)
        self._track_toplevel(popup)
        popup.title(title)
        popup.resizable(False, False)
        try:
            popup.transient(host)
        except tk.TclError:
            pass
        popup.bind("<Escape>", lambda _event: popup.destroy())
        popup.bind("<Return>", lambda _event: popup.destroy())
        tk.Label(
            popup,
            text=message,
            justify="left",
            wraplength=420,
        ).pack(padx=16, pady=(14, 8), anchor="w")
        theming.set_role(tk.Button(popup, text=tl("OK"), width=8, command=popup.destroy), "primary").pack(pady=(0, 14))
        popup.update_idletasks()
        try:
            popup.geometry("+%s+%s" % (host.winfo_rootx() + 80, host.winfo_rooty() + 80))
        except tk.TclError:
            pass
        self.apply_edmc_theme(popup)
        self._grab_when_viewable(popup)
        self._raise_in_front(popup, host)

    def show_spelling_changes(self, parent, planned):
        existing = getattr(self, "_spelling_changes_window", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass

        grouped = []
        by_change = {}
        for cmdr_id, old_name, new_name in planned or []:
            key = (old_name, new_name)
            ids = by_change.get(key)
            if ids is None:
                ids = []
                by_change[key] = ids
                grouped.append((old_name, new_name, ids))
            ids.append(str(cmdr_id))

        window = tk.Toplevel(parent)
        self._track_toplevel(window)
        self._spelling_changes_window = window
        window.title(tl("Spelling changes"))
        window.geometry("520x460")
        window.minsize(420, 280)
        window.bind("<Escape>", lambda _event: window.destroy())

        trust_var = tk.BooleanVar(value=bool(config.get_config("trust_spelling", False)))

        def instruction_text():
            if trust_var.get():
                return tl(
                    "Every suggestion starts selected. Uncheck any name you do not want. "
                    "Nothing is saved until the final confirmation."
                )
            return tl(
                "Check each name you want. Nothing is saved until the final confirmation. "
                "Close leaves every name unchanged."
            )

        status = tk.Label(
            window,
            text=instruction_text(),
            anchor="w",
            justify="left",
            wraplength=480,
        )

        body = tk.Frame(window)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(body, highlightthickness=0, bd=0)
        scroll = ThemedScrollbar(body, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        inner = tk.Frame(canvas)
        inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def fit_inner(event):
            canvas.itemconfigure(inner_id, width=event.width)
        def fit_scroll(_event):
            canvas.configure(scrollregion=canvas.bbox("all"))
        canvas.bind("<Configure>", fit_inner)
        inner.bind("<Configure>", fit_scroll)

        rows = []

        def add_review_row(old_name, new_name, ids):
            var = tk.BooleanVar(value=False)
            holder = tk.Frame(inner)
            holder.pack(fill="x", pady=2)
            size = 18
            box_canvas = tk.Canvas(
                holder, width=size, height=size, highlightthickness=0, bd=0, takefocus=0,
            )
            box_canvas.pack(side="left")
            label = tk.Label(holder, text=tl("{OLD} → {NEW}").format(OLD=old_name, NEW=new_name), anchor="w")
            label.pack(side="left", padx=(8, 0), fill="x", expand=True)
            box = box_canvas.create_rectangle(2, 2, size - 2, size - 2, width=2)
            tick = box_canvas.create_line(
                size * 0.26, size * 0.52,
                size * 0.44, size * 0.72,
                size * 0.76, size * 0.28,
                width=2, capstyle="round", joinstyle="round",
            )
            box_canvas._beep_check_items = (box, tick)
            row = {
                "var": var,
                "ids": ids,
                "old": old_name,
                "new": new_name,
                "enabled": True,
                "widgets": (holder, box_canvas, label),
            }

            def redraw():
                theming.paint_check(box_canvas, var.get())

            def toggle(_event=None):
                if not row["enabled"]:
                    return "break"
                var.set(not bool(var.get()))
                redraw()
                return "break"

            for widget in (box_canvas, label):
                widget.bind("<Button-1>", toggle)
            redraw()
            row["redraw"] = redraw
            rows.append(row)

        for old_name, new_name, ids in grouped:
            add_review_row(old_name, new_name, ids)

        def on_mousewheel(event):
            num = getattr(event, "num", None)
            if num == 4:
                canvas.yview_scroll(-1, "units")
            elif num == 5:
                canvas.yview_scroll(1, "units")
            else:
                delta = getattr(event, "delta", 0) or 0
                if delta:
                    canvas.yview_scroll(int(-delta / 120), "units")
            return "break"

        scroll_targets = [window, canvas, inner, scroll]
        for row in rows:
            scroll_targets.extend(row["widgets"])
        for widget in scroll_targets:
            widget.bind("<MouseWheel>", on_mousewheel, add="+")
            widget.bind("<Button-4>", on_mousewheel, add="+")
            widget.bind("<Button-5>", on_mousewheel, add="+")

        def set_verified(value):
            for row in rows:
                if not row["enabled"]:
                    continue
                row["var"].set(bool(value))
                row["redraw"]()

        if trust_var.get():
            set_verified(True)

        def open_final_confirmation():
            chosen = []
            for row in rows:
                if not row["enabled"] or not row["var"].get():
                    continue
                for cmdr_id in row["ids"]:
                    chosen.append((cmdr_id, row["old"], row["new"]))
            if not chosen:
                status.configure(text=tl("Select at least one name before the final confirmation."))
                self._show_spelling_notice(
                    window,
                    tl("Select at least one name before the final confirmation."),
                )
                return
            final = tk.Toplevel(window)
            self._track_toplevel(final)
            final.title(tl("Confirm spelling changes"))
            final.transient(window)
            final.resizable(False, False)
            final.bind("<Escape>", lambda _event: final.destroy())
            if trust_var.get():
                lead = tl("Trust journal spelling selected these suggestions without checking each name.")
            else:
                lead = tl("These are the names you selected.")
            tk.Label(
                final,
                text=tl(
                    "{LEAD}{CR}{CR}"
                    "Ready to save {COUNT} names. Nothing has been written yet.{CR}{CR}"
                    "Confirm writes them. Go Back leaves every name unchanged."
                ).format(LEAD=lead, COUNT=len(chosen)),
                justify="left",
                wraplength=420,
            ).pack(padx=16, pady=(14, 8), anchor="w")
            final_buttons = tk.Frame(final)
            final_buttons.pack(padx=16, pady=(0, 14), fill="x")

            def accept():
                applied = history_inst.apply_spelling_updates(chosen)
                if not applied:
                    status.configure(text=tl("None of the selected names could be saved."))

                    def show_failure():
                        self._destroy_window(final)
                        self._show_spelling_notice(
                            window,
                            tl("None of the selected names could be saved."),
                        )

                    window.after(0, show_failure)
                    return
                self.add_or_update_commander([
                    history_inst.seen_data[cmdr_id]
                    for cmdr_id, _old, _new in applied
                    if cmdr_id in history_inst.seen_data
                ])
                count = len(applied)
                if count == 1:
                    message = tl("Saved {COUNT} name.").format(COUNT=count)
                else:
                    message = tl("Saved {COUNT} names.").format(COUNT=count)

                def show_success():
                    warning = getattr(self, "_spelling_warning_window", None)
                    self._destroy_window(final)
                    self._destroy_window(window)
                    self._destroy_window(warning)
                    self._show_spelling_notice(parent, message, tl("Spelling saved"))

                try:
                    if parent is not None and parent.winfo_exists():
                        parent.after(0, show_success)
                        return
                except tk.TclError:
                    pass
                show_success()

            theming.set_role(tk.Button(final_buttons, text=tl("Confirm"), command=accept), "primary").pack(side="right")
            tk.Button(final_buttons, text=tl("Go Back"), command=final.destroy).pack(side="right", padx=(0, 8))
            final.update_idletasks()
            final.geometry("+%s+%s" % (window.winfo_rootx() + 60, window.winfo_rooty() + 60))
            final.focus_set()
            self.apply_edmc_theme(final)
            self._grab_when_viewable(final)
            self._raise_in_front(final, window)

        buttons = tk.Frame(window)
        tk.Button(buttons, text=tl("Verify all"), command=lambda: set_verified(True)).pack(side="left")
        tk.Button(buttons, text=tl("Clear"), command=lambda: set_verified(False)).pack(side="left", padx=(8, 0))
        theming.set_role(tk.Button(buttons, text=tl("Continue"), command=open_final_confirmation), "primary").pack(side="right")
        tk.Button(buttons, text=tl("Close"), command=window.destroy).pack(side="right", padx=(0, 8))

        # Pack the fixed rows before the expanding list so the buttons stay visible.
        buttons.pack(side="bottom", fill="x", padx=12, pady=(0, 12))
        status.pack(side="top", fill="x", padx=12, pady=(12, 6))
        body.pack(side="top", fill="both", expand=True, padx=12, pady=(0, 8))

        try:
            window.transient(parent)
            window.geometry("+%s+%s" % (parent.winfo_rootx() + 80, parent.winfo_rooty() + 80))
        except tk.TclError:
            pass
        self.apply_edmc_theme(window)
        self._raise_in_front(window, parent)

    def confirm_spelling_update(self, parent):
        from commander_history import edmc_journal_dir
        from commander_names import collect_journal_spellings, plan_spelling_updates

        dialog = tk.Toplevel(parent)
        self._track_toplevel(dialog)
        self._spelling_warning_window = dialog
        dialog.title(tl("Update name spelling"))
        dialog.transient(parent)

        def forget_warning(event, warning=dialog):
            if event.widget is not warning:
                return
            if getattr(self, "_spelling_warning_window", None) is warning:
                self._spelling_warning_window = None

        dialog.bind("<Destroy>", forget_warning)
        dialog.resizable(False, False)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

        message = tk.Label(
            dialog,
            text=tl(
                "This is experimental.{CR}{CR}"
                "Beep Beep can update a saved name when a ship scan, wing name, "
                "kill, or interdiction shows that same name with the capitalization "
                "and punctuation the commander used, such as Tishtech becoming "
                "TishTech. A typed chat line is not used. Unknown commanders stay "
                "unknown. A name is skipped when those logs disagree, or when two "
                "saved rows already spell it differently.{CR}{CR}"
                "Make a backup of seen_commanders.json before you continue.{CR}{CR}"
                "Confirm opens the list. Nothing is saved until the final confirmation."
            ),
            justify="left",
            wraplength=460,
        )
        message.pack(padx=16, pady=(14, 8), anchor="w")

        trust_row = tk.Frame(dialog)
        trust_row.pack(padx=11, pady=(0, 4), anchor="w", fill="x")
        self.add_checkbox(
            trust_row,
            0,
            tl("Trust journal spelling"),
            tk.BooleanVar(value=bool(config.get_config("trust_spelling", False))),
            attr="trust_spelling",
        )

        status = tk.Label(dialog, text="", justify="left", wraplength=460)
        status.pack(padx=16, pady=(0, 8), anchor="w")

        buttons = tk.Frame(dialog)
        buttons.pack(padx=16, pady=(0, 14), fill="x")

        def go_back():
            dialog.destroy()

        confirm_holder = {"button": None}

        def confirm():
            button = confirm_holder["button"]
            if button is not None:
                button.configure(state="disabled")
            journal_dir = edmc_journal_dir()
            if not journal_dir or not os.path.isdir(journal_dir):
                status.configure(text=tl("The Elite journal folder was not found."))
                if button is not None:
                    button.configure(state="normal")
                return
            snapshot = {}
            for cmdr_id, info in list(history_inst.seen_data.items()):
                if isinstance(info, dict):
                    snapshot[str(cmdr_id)] = {"name": info.get("name")}
            status.configure(text=tl("Reading journals..."))

            def work():
                try:
                    planned = plan_spelling_updates(snapshot, collect_journal_spellings(journal_dir))
                    error = None
                except Exception:
                    planned = []
                    error = tl("The journals could not be read.")

                def finish():
                    if not dialog.winfo_exists():
                        return
                    if error:
                        status.configure(text=error)
                        if button is not None:
                            button.configure(state="normal")
                        return
                    if not planned:
                        status.configure(text=tl("No saved names had a clearer spelling in the journals."))
                    else:
                        if bool(config.get_config("trust_spelling", False)):
                            status.configure(text=tl("Every suggestion is selected. Nothing is saved until the final confirmation."))
                        else:
                            status.configure(text=tl("Check the names you want. Nothing is saved until the final confirmation."))
                        dialog._beep_allow_grab = False
                        try:
                            dialog.grab_release()
                        except tk.TclError:
                            pass
                        try:
                            dialog.wm_attributes("-topmost", False)
                            dialog.lower()
                        except tk.TclError:
                            pass
                        self.show_spelling_changes(parent, planned)
                    if button is not None:
                        button.configure(state="disabled")

                try:
                    dialog.after(0, finish)
                except tk.TclError:
                    return

            threading.Thread(target=work, daemon=True).start()

        confirm_holder["button"] = theming.set_role(tk.Button(buttons, text=tl("Confirm"), command=confirm), "primary")
        confirm_holder["button"].pack(side="right")
        tk.Button(buttons, text=tl("Go Back"), command=go_back).pack(side="right", padx=(0, 8))

        dialog.update_idletasks()
        dialog.geometry("+%s+%s" % (
            parent.winfo_rootx() + 40,
            parent.winfo_rooty() + 40,
        ))
        self.apply_edmc_theme(dialog)
        self._grab_when_viewable(dialog)
        self._raise_in_front(dialog, parent)
    

    def add_checkbox(self, frame, row, text, var, *, target=None, attr=None, callback=None):
        def on_toggle():
            v = bool(var.get())
            if target and attr:
                setattr(target, attr, v)
            if attr:
                config.set_config(attr, v)
                config.save_config()
            if callback:
                try:
                    callback(v)
                except Exception:
                    pass

        holder = tk.Frame(frame)
        holder.grid(row=row, column=0, columnspan=2, padx=5, pady=(8, 2), sticky="w")

        size = 22
        canvas = tk.Canvas(holder, width=size, height=size,
                           highlightthickness=0, bd=0, takefocus=0)
        canvas.grid(row=0, column=0, sticky="")
        label = tk.Label(holder, text=text, justify="left", anchor="w")
        label.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self._follow_width(frame, label, 56)

        # The label's own colours until _theme_widget() applies EDMC's palette.
        # EDMC's Settings page shows these too, and stays unthemed.
        ink = label.cget("foreground")
        paper = label.cget("background")
        box = canvas.create_rectangle(3, 3, size - 3, size - 3, width=2,
                                      outline=ink, fill=paper)
        tick = canvas.create_line(
            size * 0.26, size * 0.52,
            size * 0.44, size * 0.72,
            size * 0.76, size * 0.28,
            width=3, capstyle="round", joinstyle="round", fill=ink,
        )
        canvas._beep_check_items = (box, tick)

        def redraw():
            theming.paint_check(canvas, var.get())

        def toggle(_event=None):
            var.set(not bool(var.get()))
            redraw()
            on_toggle()
            return "break"

        for widget in (canvas, label):
            widget.bind("<Button-1>", toggle)

        redraw()
        return row + 1
    

    def add_slider(self, frame, row, label, var, *, attr=None, from_=0, to=100, command=None):
        label = tk.Label(frame, text=label, justify="left", anchor="w", wraplength=220)
        label.grid(row=row, column=0, padx=5, pady=5, sticky="w")
        holder = tk.Frame(frame)
        holder.grid(row=row, column=1, padx=5, pady=5, sticky="w")
        tk.Label(holder, textvariable=var, width=4, anchor="e").pack(side="left", padx=(0, 8))
        slider = theming.set_role(tk.Scale(
            holder, from_=from_, to=to, orient=tk.HORIZONTAL, variable=var,
            showvalue=False, length=300, width=12, sliderlength=16,
        ), "slider")
        slider.pack(side="left")

        def on_change(*_):
            value = var.get()
            if attr:
                config.set_config(attr, value)
            if command:
                command(value)

        def on_save(_event):
            config.save_config()

        var.trace_add("write", on_change)
        slider.bind("<ButtonRelease-1>", on_save)
        return row + 1
    



    def add_section(self, frame, row, text):
        holder = tk.Frame(frame)
        holder.grid(row=row, column=0, columnspan=2, padx=5, pady=(6 if row == 0 else 20, 4), sticky="ew")
        label = tk.Label(holder, text=text.upper(), anchor="w", justify="left", font=look.fonts(frame)["heading"])
        theming.set_role(label, "heading").pack(side="left")
        theming.set_role(tk.Frame(holder, height=1), "rule").pack(side="left", fill="x", expand=True, padx=(10, 8))
        return row + 1

    def add_hint(self, frame, row, text, gap=0, indent=35):
        """Small print. The default indent lines up with a tick box's text."""
        label = theming.set_role(tk.Label(frame, text=text, anchor="w", justify="left"), "hint")
        label.grid(row=row, column=0, columnspan=2, padx=(indent, 8), pady=(gap, 4), sticky="ew")

        def update_wrap(event):
            width = event.width
            if width > 80:
                label.configure(wraplength=max(120, width - indent - 8))

        frame.bind("<Configure>", update_wrap, add="+")
        return row + 1

    def _backup_label(self, name):
        path = os.path.join(history_inst.backup_dir, name)
        try:
            when = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            when = tl("unknown time")
        return "%s    %s" % (when, tl(backup_list_kind(name)))

    def reload_seen_list(self):
        """Rebuild the Seen Commanders rows from memory. Used after a restore or import.

        Runs on the Tk thread, after the import dialog has closed. The history
        worker's updates are held until the new rows are in place, so they
        cannot draw into a tree that is being replaced.
        """
        window = getattr(self, "window", None)
        try:
            if not window or not window.winfo_exists():
                return
        except tk.TclError:
            return
        self._list_reloading = True
        try:
            job = getattr(self, "_header_layout_job", None)
            if job:
                try:
                    window.after_cancel(job)
                except Exception:
                    pass
            self._header_layout_job = None
            for attr in ("scrollbar", "tree", "header_frame"):
                widget = getattr(self, attr, None)
                if widget is not None:
                    try:
                        widget.destroy()
                    except Exception:
                        pass
                    setattr(self, attr, None)
            self.tree_items = {}
            self.widgets = {}
            self._row_order = None
            self.build_ui(window)
        finally:
            self._list_reloading = False
        self._flush_gui_pending()

    def backup_seen_now(self, parent):
        path = history_inst.backup_seen_commanders_now("")
        if path:
            self._show_spelling_notice(
                parent,
                tl("Saved a backup:{CR}{FILE}").format(FILE=os.path.basename(path)),
                tl("Backup saved"),
            )
        else:
            self._show_spelling_notice(
                parent,
                tl("The backup could not be written. See the EDMC log."),
                tl("Backup failed"),
            )

    def open_restore_dialog(self, parent):
        names = history_inst.list_backups()
        if not names:
            self._show_spelling_notice(
                parent,
                tl("There are no backups yet. Use Back up now first."),
                tl("Restore backup"),
            )
            return

        dialog = tk.Toplevel(parent)
        self._track_toplevel(dialog)
        dialog.title(tl("Restore seen commanders"))
        dialog.transient(parent)

        tk.Label(
            dialog,
            text=tl("Pick a backup. Your current list is backed up first, so this can be undone."),
            anchor="w", justify="left", wraplength=520,
        ).pack(fill="x", padx=12, pady=(12, 6))

        holder = tk.Frame(dialog)
        holder.pack(fill="both", expand=True, padx=12)
        listbox = tk.Listbox(holder, height=12, width=58, exportselection=False)
        bar = ThemedScrollbar(holder, command=listbox.yview)
        listbox.configure(yscrollcommand=bar.set)
        listbox.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        for name in names:
            listbox.insert("end", self._backup_label(name))
        listbox.selection_set(0)

        status = tk.Label(dialog, text="", anchor="w", justify="left")
        status.pack(fill="x", padx=12, pady=(6, 0))

        def do_restore():
            selected = listbox.curselection()
            if not selected:
                status.configure(text=tl("Select a backup first."))
                return
            name = names[selected[0]]
            try:
                count = history_inst.restore_backup(name)
            except (OSError, ValueError) as err:
                status.configure(text=tl("Restore failed: {ERROR}").format(ERROR=shown_error(err)))
                return
            dialog.destroy()
            self.reload_seen_list()
            self._show_spelling_notice(
                parent,
                tl("Restored {COUNT} commanders from {FILE}.").format(COUNT=count, FILE=name),
                tl("Restore done"),
            )

        buttons = tk.Frame(dialog)
        buttons.pack(fill="x", padx=12, pady=12)
        theming.set_role(tk.Button(buttons, text=tl("Restore"), command=do_restore), "primary").pack(side="right")
        tk.Button(buttons, text=tl("Cancel"), command=dialog.destroy).pack(side="right", padx=(0, 8))

        self.apply_edmc_theme(dialog)
        self._raise_in_front(dialog, parent)

    def import_seen_names(self, parent):
        path = self._ask_open_filename(
            parent,
            title=tl("Import commander names from another seen_commanders.json"),
            filetypes=[(tl("Seen commanders list"), "*.json"), (tl("All files"), "*.*")],
        )
        if not path:
            return
        try:
            plan = history_inst.plan_commander_import(path)
        except (OSError, ValueError, RecursionError) as err:
            self._show_spelling_notice(
                parent,
                tl("Import failed: {ERROR}").format(ERROR=shown_error(err)),
                tl("Import failed"),
            )
            return
        # The plan is only a preview. Cancel closes this dialog and writes nothing.
        self._confirm_import_plan(parent, plan)

    def _confirm_import_plan(self, parent, plan):
        dialog = tk.Toplevel(parent)
        self._track_toplevel(dialog)
        dialog.title(tl("Import commander names"))
        dialog.transient(parent)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

        summary = describe_import_plan(plan)
        summary += "\n\n" + tl(
            "Times, kills and seen counts in the file are ignored.{CR}"
            "Nothing is written until you choose Import. Cancel leaves your list untouched."
        )
        tk.Label(dialog, text=summary, anchor="w", justify="left", wraplength=560).pack(fill="x", padx=12, pady=(12, 6))

        lines = import_plan_lines(plan)
        holder = tk.Frame(dialog)
        holder.pack(fill="both", expand=True, padx=12)
        listbox = tk.Listbox(holder, height=12, width=64, exportselection=False)
        bar = ThemedScrollbar(holder, command=listbox.yview)
        listbox.configure(yscrollcommand=bar.set)
        listbox.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        if lines:
            for line in lines:
                listbox.insert("end", line)
        else:
            listbox.insert("end", tl("No names would be added or changed."))

        status = tk.Label(dialog, text="", anchor="w", justify="left")
        status.pack(fill="x", padx=12, pady=(6, 0))

        def do_import():
            try:
                counts = history_inst.apply_commander_import(plan)
            except (OSError, ValueError, RecursionError) as err:
                status.configure(text=tl("Import failed: {ERROR}").format(ERROR=shown_error(err)))
                return
            dialog.destroy()
            self.reload_seen_list()
            backup = counts.get("backup")
            if backup:
                backup_line = tl("Your list was backed up to {FILE}.").format(FILE=os.path.basename(backup))
            else:
                backup_line = tl("Nothing changed, so no backup was made.")
            message = tl(
                "Added {ADDED} commanders.{CR}"
                "Filled in {FILLED} unknown names.{CR}"
                "Kept {KEPT} names you already had.{CR}"
                "Skipped {SKIPPED} entries with no name.{CR}"
                "Rejected {INVALID} invalid rows.{CR}{CR}"
                "{BACKUP}"
            ).format(
                ADDED=counts.get("added", 0),
                FILLED=counts.get("filled", 0),
                KEPT=counts.get("kept", 0),
                SKIPPED=counts.get("skipped", 0),
                INVALID=counts.get("invalid", 0),
                BACKUP=backup_line,
            )
            self._show_spelling_notice(parent, message, tl("Import finished"))

        will_write = bool(plan.get("added") or plan.get("filled"))
        buttons = tk.Frame(dialog)
        buttons.pack(fill="x", padx=12, pady=12)
        if will_write:
            theming.set_role(tk.Button(buttons, text=tl("Import"), command=do_import), "primary").pack(side="right")
        tk.Button(buttons, text=tl("Cancel"), command=dialog.destroy).pack(side="right", padx=(0, 8))

        self.apply_edmc_theme(dialog)
        self._raise_in_front(dialog, parent)

    def _follow_width(self, frame, label, pad):
        """Wrap a label to the frame so a longer translation stays inside it."""
        def update_wrap(event, lbl=label, extra=pad):
            width = getattr(event, "width", 0) or 0
            if width > 80:
                lbl.configure(wraplength=max(120, width - extra))
        frame.bind("<Configure>", update_wrap, add="+")

    def _button_row(self, frame, row, buttons, gap=(2, 4)):
        holder = tk.Frame(frame)
        holder.grid(row=row, column=0, columnspan=2, padx=5, pady=gap, sticky="ew")
        widgets = [tk.Button(holder, text=text, command=command) for text, command in buttons]
        for index, button in enumerate(widgets):
            button.grid(row=0, column=index, padx=(0, 8), pady=(0, 4), sticky="w")

        def reflow(_event=None):
            width = holder.winfo_width()
            if width <= 1:
                return
            sizes = tuple(button.winfo_reqwidth() for button in widgets)
            signature = (width, sizes)
            if signature == getattr(holder, "_beep_reflow_sig", None):
                return
            holder._beep_reflow_sig = signature
            for button in widgets:
                button.grid_forget()
            used = 0
            grid_row = 0
            column = 0
            for button, req in zip(widgets, sizes):
                step = req + 8
                if column and used + step > width:
                    grid_row += 1
                    column = 0
                    used = 0
                button.grid(row=grid_row, column=column, padx=(0, 8), pady=(0, 4), sticky="w")
                used += step
                column += 1

        holder.bind("<Configure>", reflow)
        return row + 1

    def options_menu(self, parent):
        frame_container = parent
        frame_container.grid_rowconfigure(0, weight=1)
        frame_container.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(frame_container, highlightthickness=2)
        scrollbar = ThemedScrollbar(frame_container, command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        frame = tk.Frame(canvas)
        frame.columnconfigure(1, weight=1)
        canvas_window = canvas.create_window((0, 0), window=frame, anchor="nw")

        def on_canvas_configure(event):
            canvas.itemconfigure(canvas_window, width=event.width)
        canvas.bind("<Configure>", on_canvas_configure)

        def on_frame_configure(event):
            canvas.configure(scrollregion=canvas.bbox("all"))
        frame.bind("<Configure>", on_frame_configure)

        owner = frame.winfo_toplevel
        row = 0

        row = self.add_section(frame, row, tl("Sound"))
        row = self.add_slider(
            frame, row, tl("Alert volume (%)"),
            tk.IntVar(value=config.get_config("volume", 100)),
            from_=0, to=100, attr="volume",
        )
        row = self.add_slider(
            frame, row, tl("Multiple sounds"),
            tk.IntVar(value=config.get_config("sounds", 1)),
            from_=1, to=10, attr="sounds",
        )
        row = self.add_hint(frame, row, tl("Plays each commander 200 ms apart."), indent=5)
        row = self._button_row(frame, row, [
            (tl("Open sounds folder"), self.open_sounds_folder),
            (tl("Play"), lambda: beep_inst.play_sound(sound_inst.neutral)),
            (tl("Reload sounds"), sound_inst.reload),
        ])
        row = self.add_hint(frame, row, tl("WAV or MP3. A file with the same name in the sounds folder replaces a default."), indent=5)

        row = self.add_section(frame, row, tl("Alerts"))
        row = self.add_checkbox(
            frame, row, tl("Beep when a commander leaves"),
            tk.BooleanVar(value=config.get_config("beep_on_leave", False)),
            attr="beep_on_leave",
        )
        row = self.add_checkbox(
            frame, row, tl("Beep for wing members"),
            tk.BooleanVar(value=config.get_config("wing_notify", False)),
            attr="wing_notify",
        )
        row = self.add_checkbox(
            frame, row, tl("Announce arrivals in Modern Overlay"),
            tk.BooleanVar(value=config.get_config("overlay_announce", False)),
            attr="overlay_announce",
        )
        row = self.add_checkbox(
            frame, row, tl("Show interdiction cooldown in Modern Overlay"),
            tk.BooleanVar(value=bool(config.get_config("cooldown_timer", True))),
            attr="cooldown_timer",
            callback=self._on_cooldown_toggle,
        )
        row = self.add_hint(frame, row, tl("Shows FSD cooldown after an interdiction, then FSD ready when your drive is back."))
        row = self.add_checkbox(
            frame, row, tl("Show PvP kills, deaths and scans in Modern Overlay"),
            tk.BooleanVar(value=bool(config.get_config("pvp_overlay", False))),
            attr="pvp_overlay",
        )
        row = self.add_hint(frame, row, tl("EDMC Modern Overlay Required."))
        row = self.add_checkbox(
            frame, row, tl("Autofill on kill"),
            tk.BooleanVar(value=bool(config.get_config("autofill_on_kill", True))),
            attr="autofill_on_kill",
        )
        row = self.add_hint(frame, row, tl("A PvP kill names the one unknown commander from that visit."))

        row = self.add_section(frame, row, tl("Window"))
        try:
            seen_opacity = int(config.get_config("seen_window_opacity", 100))
        except (TypeError, ValueError):
            seen_opacity = 100
        seen_opacity = max(10, min(100, seen_opacity))
        row = self.add_slider(
            frame, row, tl("Opacity (%)"),
            tk.IntVar(value=seen_opacity),
            from_=10, to=100, attr="seen_window_opacity",
            command=self.apply_seen_opacity,
        )
        row = self.add_checkbox(
            frame, row, tl("Keep above the game"),
            tk.BooleanVar(value=bool(config.get_config("stay_on_top", False))),
            attr="stay_on_top",
            callback=self._on_topmost_toggle,
        )
        row = self.add_checkbox(
            frame, row, tl("Hide during DSS/FSS"),
            tk.BooleanVar(value=bool(config.get_config("hide_during_dss_fss", True))),
            attr="hide_during_dss_fss",
            callback=self._on_hide_during_scanner_toggle,
        )
        row = self.add_hint(
            frame, row,
            tl("Hides the Seen Commanders window while you use the surface scanner or FSS, then puts it back where it was."),
        )

        row = self.add_section(frame, row, tl("Seen commanders"))
        row = self._button_row(frame, row, [
            (tl("Open backups folder"), self.open_backups_folder),
            (tl("Back up now"), lambda: self.backup_seen_now(owner())),
            (tl("Restore backup..."), lambda: self.open_restore_dialog(owner())),
        ])
        row = self._button_row(frame, row, [
            (tl("Import names..."), lambda: self.import_seen_names(owner())),
            (tl("Update spelling"), lambda: self.confirm_spelling_update(owner())),
        ], gap=(0, 4))
        row = self.add_hint(frame, row, tl("Import adds names only, after a preview. Unknown entries are skipped and sounds become neutral."), indent=5)
        row = self.add_hint(frame, row, tl("Experimental spelling update. Copy seen_commanders.json first. The last confirm saves checked names."), indent=5)

        row = self.add_section(frame, row, tl("Debugging"))
        row = self.add_checkbox(
            frame, row, tl("Record session data for debugging"),
            tk.BooleanVar(value=bool(config.get_config("record_session", True))),
            attr="record_session",
        )
        row = self.add_hint(
            frame, row,
            tl("On by default. Writes a session file under recordings. Beeps stay the same. Chat text is not saved."),
        )
        row = self._button_row(frame, row, [
            (tl("Open recordings folder"), self.open_recordings_folder),
        ])

        help_state = {"open": False}
        help_frame = tk.Frame(frame)
        help_frame.columnconfigure(0, weight=1)
        help_frame.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        help_frame.grid_remove()

        def toggle_help():
            help_state["open"] = not help_state["open"]
            if help_state["open"]:
                help_frame.grid()
                help_button.configure(text=tl("Hide help"))
            else:
                help_frame.grid_remove()
                help_button.configure(text=tl("Show help"))

        help_button = tk.Button(frame, text=tl("Show help"), command=toggle_help)
        help_button.grid(row=row, column=0, columnspan=2, padx=5, pady=(14, 4), sticky="w")
        row += 2

        help_lines = [
            tl(
                "Sound files: put WAV or MP3 files in the sounds folder. Do not change the default folder. "
                "A file in the main sounds folder with the same name replaces a default (extension does not matter). "
                "The newest file for each name is used."
            ),
            tl("Reload sounds picks up added or replaced files without restarting EDMC."),
            tl("Beep when a commander leaves: a sound also plays when someone leaves while you are in Supercruise."),
            tl("Wing members: when off, no sounds play for wing members. This only affects wing alerts."),
            tl(
                "Modern Overlay: shows \"Commander <name> has jumped in\" at the centre of the screen. "
                "The name comes from Seen Commanders, so rename a commander there to change it."
            ),
            tl("Keep above the game: windowed and borderless only. On Linux, a focused fullscreen game can still cover this window."),
            tl("Hides the Seen Commanders window while you use the surface scanner or FSS, then puts it back where it was."),
            tl(
                "Startup: if EDMC starts while you are already in a group, commanders already present may trigger sounds in reverse. "
                "Wait about 5 seconds in an empty instance (Normal Space, Supercruise or Hyperspace) to reset this."
            ),
            tl(
                "Import: reads another player's seen_commanders.json and shows a preview first. "
                "Only commanders with a real name are added. Times, kills and seen counts are not copied, "
                "and names you already have are kept. Cancel writes nothing."
            ),
            tl("Restore: pick a backup from the list. Your current list is backed up first, so you can undo a restore."),
        ]
        help_row = 0
        for text in help_lines:
            help_row = self.add_hint(help_frame, help_row, text, indent=5)

        def _on_mousewheel(event):
            num = getattr(event, "num", None)
            if num == 4:
                canvas.yview_scroll(-1, "units")
            elif num == 5:
                canvas.yview_scroll(1, "units")
            else:
                delta = getattr(event, "delta", 0) or 0
                if delta:
                    canvas.yview_scroll(int(-delta / 120), "units")
            return "break"

        for _w in self._walk_widgets(frame_container):
            _w.bind("<MouseWheel>", _on_mousewheel, add="+")
            _w.bind("<Button-4>", _on_mousewheel, add="+")
            _w.bind("<Button-5>", _on_mousewheel, add="+")

        return frame_container

    
    
gui_inst = SeenCommandersGUI()

