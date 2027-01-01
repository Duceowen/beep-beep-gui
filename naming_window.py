# -*- coding: utf-8 -*-
"""One window for naming every unnamed commander in the instance.

Click or type a name for one of them and the names left over for the others
narrow down with it. Nothing is written until Save. The window stays current:
new unnamed arrivals get a row, and a row the plugin names itself is locked.
"""
import tkinter as tk

import theming
from beep_beep import sound_inst
from commander_history import history_inst
from commander_names import is_unknown_name, name_key
from i18n import tl
from name_candidates import fill_by_elimination

_REFRESH_MS = 1000
_MAX_BUTTONS = 6
_MAX_ROWS = 12


def met_text(seconds) -> str:
    if seconds is None:
        return tl("Here now")
    if seconds < 60:
        return tl("Met just now")
    if seconds < 3600:
        return tl("Met {COUNT} min ago").format(COUNT=seconds // 60)
    return tl("Met over an hour ago")


class _Row:
    def __init__(self, cmdr_id):
        self.cmdr_id = cmdr_id
        self.options: list[str] = []
        self.shown: list[str] | None = None
        self.filled = False  # the name in the box came from elimination
        self.done = False    # named elsewhere since the window opened


class NamingWindow:
    def __init__(self, gui, focus_id=None):
        self.gui = gui
        self.rows: dict[str, _Row] = {}
        self._setting = False
        self._job = None
        self.window = win = tk.Toplevel(gui.window)
        win.withdraw()
        gui._track_toplevel(win)
        win.title(tl("Name commanders"))
        win.transient(gui.window)
        win.bind("<Escape>", lambda _e: win.destroy())
        win.bind("<Destroy>", self._closed)

        self.body = tk.Frame(win)
        self.body.grid(row=0, column=0, padx=14, pady=(8, 0), sticky="nsew")
        self.message = tk.Label(win, text="", anchor="w")
        self.message.grid(row=1, column=0, padx=14, pady=(6, 0), sticky="ew")
        theming.set_role(tk.Button(win, text=tl("Save"), width=10, command=self.save), "primary").grid(
            row=2, column=0, padx=14, pady=(2, 12), sticky="e",
        )

        ids = history_inst.unnamed_here()
        focus_id = None if focus_id is None else str(focus_id)
        if focus_id in ids:
            ids.remove(focus_id)
            ids.insert(0, focus_id)
        for cmdr_id in ids[:_MAX_ROWS]:
            self._add_row(cmdr_id)
        self._load_options()
        self._recompute()
        gui._apply_topmost(win)
        gui.apply_edmc_theme(win)
        self._job = win.after(_REFRESH_MS, self._refresh)

    def _closed(self, event):
        if event.widget is not self.window:
            return
        if self._job is not None:
            try:
                self.window.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def show(self, x, y):
        win = self.window
        self.gui._move_popup(win, x, y)
        win.deiconify()
        raise_in_front = getattr(self.gui, "_raise_in_front", None)
        if callable(raise_in_front):
            raise_in_front(win, self.gui.window)
        else:
            win.lift()
        win.after(80, self.focus_next)

    # -- rows ---------------------------------------------------------------

    def _add_row(self, cmdr_id):
        row = _Row(cmdr_id)
        line = len(self.rows) * 3
        if line:
            theming.set_role(tk.Frame(self.body, height=1), "rule").grid(
                row=line - 1, column=0, columnspan=3, pady=(8, 2), sticky="ew",
            )
        info = history_inst.seen_data.get(cmdr_id)
        sound = str((info or {}).get("sound") or "neutral")
        row.met = tk.Label(self.body, text=met_text(history_inst.seconds_since_met(cmdr_id)), anchor="w")
        theming.set_role(row.met, "hint").grid(row=line, column=0, padx=(0, 12), pady=(6, 0), sticky="w")
        row.name = tk.StringVar(master=self.window)
        row.entry = tk.Entry(self.body, textvariable=row.name, width=26, exportselection=False)
        row.entry.grid(row=line, column=1, pady=(6, 0), sticky="w")
        row.sound = tk.StringVar(master=self.window, value=sound.capitalize())
        row.sound_menu = tk.OptionMenu(
            self.body, row.sound, *([s.capitalize() for s in sound_inst.sound_files] or [sound.capitalize()])
        )
        row.sound_menu.configure(width=10, anchor="w")
        row.sound_menu.grid(row=line, column=2, padx=(8, 0), pady=(6, 0), sticky="w")
        row.picks = tk.Frame(self.body)
        row.picks.grid(row=line + 1, column=1, columnspan=2, pady=(3, 0), sticky="w")
        row.name.trace_add("write", lambda *_a, r=row: self._typed(r))
        for key in ("<Return>", "<KP_Enter>"):
            row.entry.bind(key, self._enter)
        self.rows[cmdr_id] = row

    def _typed(self, row):
        if self._setting:
            return
        row.filled = False
        self._recompute()

    def pick(self, cmdr_id, name):
        self.rows[cmdr_id].name.set(name)
        self.focus_next()

    def _open_rows(self):
        return [row for row in self.rows.values() if not row.done]

    def _load_options(self):
        for row in self._open_rows():
            row.options = history_inst.candidate_names(row.cmdr_id)

    def _recompute(self):
        """Refill the rows that follow from the names chosen so far."""
        chosen = {
            cid: row.name.get().strip() for cid, row in self.rows.items()
            if not row.filled and row.name.get().strip()
        }
        filled = fill_by_elimination({row.cmdr_id: row.options for row in self._open_rows()}, chosen)
        self._setting = True
        try:
            for row in self._open_rows():
                if row.cmdr_id in chosen:
                    continue
                name = filled.get(row.cmdr_id, "")
                row.filled = bool(name)
                if row.name.get() != name:
                    row.name.set(name)
        finally:
            self._setting = False
        self.message.configure(text="")
        self._draw_buttons()

    def _draw_buttons(self):
        used = {cid: name_key(row.name.get()) for cid, row in self.rows.items() if row.name.get().strip()}
        changed = False
        for cid, row in self.rows.items():
            taken = {key for other, key in used.items() if other != cid}
            show = [] if row.done else [n for n in row.options if name_key(n) not in taken][:_MAX_BUTTONS]
            if show == row.shown:
                continue
            row.shown = show
            changed = True
            for button in row.picks.winfo_children():
                button.destroy()
            for index, name in enumerate(show):
                tk.Button(
                    row.picks, text=name, command=lambda c=cid, n=name: self.pick(c, n),
                ).grid(row=index // 3, column=index % 3, padx=(0, 4), pady=2, sticky="w")
            if not show:
                # An empty frame keeps its old height without this.
                row.picks.configure(height=1)
        if changed and self._job is not None:
            self.gui.apply_edmc_theme(self.window)

    def _refresh(self):
        self._job = None
        try:
            # Keep the row being typed in where it is: new arrivals go last.
            for cmdr_id in history_inst.unnamed_here():
                if cmdr_id not in self.rows and len(self.rows) < _MAX_ROWS:
                    self._add_row(cmdr_id)
            before = [(row.options, row.done) for row in self.rows.values()]
            for row in self._open_rows():
                row.met.configure(text=met_text(history_inst.seconds_since_met(row.cmdr_id)))
                info = history_inst.seen_data.get(row.cmdr_id)
                saved = info.get("name") if isinstance(info, dict) else None
                if saved and not is_unknown_name(saved):
                    row.done = True
                    self._setting = True
                    try:
                        row.name.set(saved)
                    finally:
                        self._setting = False
                    row.filled = False
                    row.entry.configure(state="disabled")
                    row.sound_menu.configure(state="disabled")
            self._load_options()
            if before != [(row.options, row.done) for row in self.rows.values()]:
                self._job = "drawing"  # lets _draw_buttons theme what it adds
                self._recompute()
        finally:
            self._job = self.window.after(_REFRESH_MS, self._refresh)

    # -- keys and saving ------------------------------------------------------

    def focus_next(self):
        """Put the cursor in the first box still empty. False when none is."""
        for row in self._open_rows():
            if not row.name.get().strip():
                try:
                    row.entry.focus_set()
                except tk.TclError:
                    pass
                return True
        return False

    def _enter(self, event):
        """Enter goes to the next empty box, and saves from the last one.

        On an empty box it saves too, so the ones you do not know can stay unnamed."""
        if not event.widget.get().strip() or not self.focus_next():
            self.save()
        return "break"

    def save(self):
        names = [(row, row.name.get().strip()) for row in self._open_rows()]
        names = [(row, name) for row, name in names if name and not is_unknown_name(name)]
        keys = [name_key(name) for _row, name in names]
        if len(set(keys)) != len(keys):
            self.message.configure(text=tl("Two rows have the same name."))
            return
        entries = []
        for row, name in names:
            info = history_inst.seen_data.get(row.cmdr_id)
            if not isinstance(info, dict):
                continue
            if row.filled and not is_unknown_name(info.get("name")):
                continue  # named by the plugin a moment ago
            entries.append((row.cmdr_id, name, row.sound.get().lower()))
        if entries:
            self.gui.save_commanders(entries)
        self.window.destroy()
