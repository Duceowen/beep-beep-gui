"""Pair commander names with unnamed history ids across instance visits.

The journal names commanders (scans, local chat, interdictions, PvP kills)
but never gives their id. CommanderHistory gives ids but never names. When
several unnamed commanders share an instance, a name heard there cannot be
paired with one of them on the spot.

A commander you scan or hear in local chat is in your instance. So the owner
of a name is one of the commanders present on every visit where that name
was heard. Narrowed to ids whose saved name is still unknown, a single
remaining id is the owner. A second visit with a different crowd, or naming
the others by any means (kill, wing, typing the name), leaves one id.

The open visit counts too, once the game has had time to list everyone who
was there when the name was heard (SETTLE_SECONDS). CommanderHistory stamps
each row with the time you met that commander, so an id stamped after a name
was heard cannot own it. That rules out later arrivals, where the visit alone
could not. Checked by replaying 566 recorded sessions: the owner of a scanned
name was stamped no later than 2 s after the scan in 95% of cases.

Naming anyone, by hand included, narrows the rest at once. Wing names are not
used: wingmates can be anywhere.
"""

import json
import os
import threading
import time

from commander_names import is_unknown_name, name_key

# Evidence that puts the named commander in your instance.
EVIDENCE_KINDS = frozenset(("scan", "chat", "interdiction", "pvp"))
_MAX_VISITS_PER_NAME = 8
_MAX_IDS_PER_VISIT = 40
_MAX_NAMES = 2000
_KEEP_SECONDS = 60 * 24 * 3600
_MAX_PASSES = 10
# The game can write a history update a few seconds after you leave. Ids
# updated this soon after a visit closed are added to it too. A larger set
# only makes a match less likely, never wrong.
_LATE_IDS_SECONDS = 15.0
# The game writes a row 5 to 7 s after its stamp. Wait that long after a name
# is heard, so everyone who was here by then is listed.
SETTLE_SECONDS = 7.0
# How much later than the name a row's stamp may be and still own the name.
_STAMP_SLACK_SECONDS = 3.0
# Someone who left this long before the name was heard still counts as here.
_LEFT_SLACK_SECONDS = 2.0
# Someone not listed as here still counts when you met them this shortly before.
_FRESH_STAMP_SECONDS = 60.0


def fill_by_elimination(options: dict, chosen: dict) -> dict:
    """Names that follow from the ones already chosen, for the naming window.

    options: id -> names it could have. chosen: id -> name picked or typed.
    A name is filled in only when it fits one open row and that row has no
    other name left. Returns id -> name for the rows that follow.
    """
    filled: dict[str, str] = {}
    while True:
        taken = {name_key(name) for name in [*chosen.values(), *filled.values()]}
        left = {
            cid: [name for name in names if name_key(name) not in taken]
            for cid, names in options.items()
            if cid not in chosen and cid not in filled
        }
        fits: dict[str, int] = {}
        for names in left.values():
            for name in names:
                fits[name_key(name)] = fits.get(name_key(name), 0) + 1
        found = next(
            ((cid, names[0]) for cid, names in left.items() if len(names) == 1 and fits[name_key(names[0])] == 1),
            None,
        )
        # Without a choice this is only a guess the solver has not confirmed.
        if found is None or not chosen:
            return filled
        filled[found[0]] = found[1]


class NameCandidates:
    def __init__(self, path_fn):
        # path_fn returns the file path at call time, so tests can redirect it.
        self._path_fn = path_fn
        self._lock = threading.Lock()
        # key -> {"name": display, "visits": [[ids], ...], "last": unix time}
        self._names: dict[str, dict] = {}
        # Open visit. key -> {"name", "t": game time heard, "at": clock time heard}
        self._visit_names: dict[str, dict] = {}
        # id -> game time you met them, or None when they were here already.
        self._visit_ids: dict[str, float | None] = {}
        # id -> clock time they left, or None while they are shown here.
        self._here: dict[str, float | None] = {}
        # (latest stamp that still fits, saved id list) per name of the last visit.
        self._late_visit: list[tuple[float, list[str]]] | None = None
        # Clock time the open visit is next worth solving, or None.
        self._solve_at: float | None = None
        self._closed_at = 0.0
        self._dirty = False

    # ----- recording a visit -------------------------------------------------

    def note_heard(self, kind: str, name, known_keys, heard_at: float | None = None, now: float | None = None) -> None:
        """A journal line named a commander in this instance.

        heard_at is the journal timestamp, the same clock as the history stamps."""
        if kind not in EVIDENCE_KINDS or not isinstance(name, str) or is_unknown_name(name):
            return
        cleaned = name.strip()
        key = name_key(cleaned)
        if key in known_keys:
            return
        moment = time.time() if now is None else now
        with self._lock:
            if key not in self._visit_names:
                self._visit_names[key] = {
                    "name": cleaned, "t": moment if heard_at is None else heard_at, "at": moment,
                }
                self._solve_by(moment + SETTLE_SECONDS)

    def _solve_by(self, moment: float) -> None:
        self._solve_at = moment if self._solve_at is None else min(self._solve_at, moment)

    def _visit_changed(self, moment: float) -> None:
        if self._visit_names:
            self._solve_by(moment)

    def solve_due(self, now: float | None = None) -> bool:
        """True when the open visit changed, or a name has settled."""
        moment = time.time() if now is None else now
        with self._lock:
            return self._solve_at is not None and moment >= self._solve_at

    def heard_this_visit(self, name) -> bool:
        """True when this name was already noted in the open visit (skip the lookup)."""
        if not isinstance(name, str):
            return False
        with self._lock:
            return name_key(name) in self._visit_names

    def set_here(self, unknown_ids, now: float | None = None) -> None:
        """The unnamed commanders shown in the instance right now."""
        moment = time.time() if now is None else now
        ids = {str(cid) for cid in unknown_ids}
        with self._lock:
            for cid in ids:
                if self._here.get(cid, 0.0) is not None:
                    self._here[cid] = None
                    self._visit_changed(moment)
                self._visit_ids.setdefault(cid, None)
            for cid, left in list(self._here.items()):
                if left is None and cid not in ids:
                    self._here[cid] = moment
                    self._visit_changed(moment)

    def met_at(self, cmdr_id) -> float | None:
        """Game time you met this unnamed commander on the open visit."""
        with self._lock:
            return self._visit_ids.get(str(cmdr_id))

    def note_present(self, unknown_ids, now: float | None = None, from_history: bool = False, stamps=None) -> None:
        """Unnamed commanders in the instance, or whose history row the game just
        updated (from_history). A commander the plugin keeps silent still
        counts, because the game listed them. Only history updates can belong
        to the visit that just ended. stamps maps an id to the time in its row."""
        if not unknown_ids:
            return
        moment = time.time() if now is None else now
        ids = {str(cid) for cid in unknown_ids}
        with self._lock:
            for cid in ids:
                if cid not in self._visit_ids:
                    self._visit_ids[cid] = (stamps or {}).get(cid)
                    self._visit_changed(moment)
            late = self._late_visit if from_history else None
            if late is not None and moment - self._closed_at <= _LATE_IDS_SECONDS:
                for limit, visit in late:
                    added = sorted(
                        cid for cid in ids - set(visit)
                        if (stamps or {}).get(cid) is None or stamps[cid] <= limit
                    )
                    if added and len(visit) + len(added) <= _MAX_IDS_PER_VISIT:
                        visit.extend(added)
                        visit.sort()
                        self._dirty = True

    def close_visit(self, now: float | None = None) -> bool:
        """The instance ended. Returns True when the visit added evidence."""
        moment = time.time() if now is None else now
        with self._lock:
            names = self._visit_names
            ids = self._visit_ids
            self._visit_names = {}
            self._visit_ids = {}
            self._here = {}
            self._solve_at = None
            self._late_visit = None
            if not names or not ids:
                return False
            saved = []
            for key, heard in names.items():
                visit = sorted(cid for cid, stamp in ids.items() if self._stamp_fits(stamp, heard))
                if not visit or len(visit) > _MAX_IDS_PER_VISIT:
                    continue
                saved.append((heard["t"] + _STAMP_SLACK_SECONDS, visit))
                display = heard["name"]
                entry = self._names.setdefault(key, {"name": display, "visits": [], "last": moment})
                entry["name"] = display
                entry["visits"].append(visit)
                entry["visits"] = entry["visits"][-_MAX_VISITS_PER_NAME:]
                entry["last"] = moment
            if not saved:
                return False
            self._late_visit = saved
            self._closed_at = moment
            self._prune(moment)
            self._dirty = True
            return True

    def discard_visit(self) -> None:
        """Forget the open visit without counting it (e.g. a replayed journal)."""
        with self._lock:
            self._visit_names = {}
            self._visit_ids = {}
            self._here = {}
            self._solve_at = None

    # ----- inference ---------------------------------------------------------

    @staticmethod
    def _stamp_fits(stamp, heard) -> bool:
        return stamp is None or stamp <= heard["t"] + _STAMP_SLACK_SECONDS

    def _live_owners(self, heard, unknown: set[str]) -> set[str]:
        """Unnamed ids of the open visit that could own a name heard in it."""
        fits = {
            cid for cid, stamp in self._visit_ids.items()
            if cid in unknown and self._stamp_fits(stamp, heard)
        }
        here = {
            cid for cid in fits
            if (
                (self._here[cid] is None or self._here[cid] >= heard["at"] - _LEFT_SLACK_SECONDS)
                if cid in self._here
                # Just met, and not on the list yet.
                else (self._visit_ids[cid] or 0.0) >= heard["t"] - _FRESH_STAMP_SECONDS
            )
        }
        # Rows the plugin keeps off the list only matter when nobody listed fits.
        return here or fits

    def _owner_sets(self, unknown: set[str], known) -> dict[str, tuple[set[str], str]]:
        """key -> (ids that fit every visit where the name was heard, display name)."""
        found = {}
        for key in {**self._visit_names, **self._names}:
            if key in known:
                continue
            heard = self._visit_names.get(key)
            entry = self._names.get(key)
            remaining = None if heard is None else self._live_owners(heard, unknown)
            for visit in entry["visits"] if entry else ():
                here = set(visit) & unknown
                remaining = here if remaining is None else remaining & here
                if not remaining:
                    break
            if remaining:
                found[key] = (remaining, (heard or entry)["name"])
        return found

    def infer(self, unknown_now, known_keys, now: float | None = None) -> list[tuple[str, str]]:
        """(id, name) pairs that are certain under the rule above.

        unknown_now: ids whose saved name is still unknown.
        known_keys: name keys already saved for some commander.
        Names are removed once they are saved, so they are never reused.
        """
        unknown = {str(cid) for cid in unknown_now}
        known = set(known_keys)
        moment = time.time() if now is None else now
        result: list[tuple[str, str]] = []
        with self._lock:
            for store in (self._names, self._visit_names):
                for key in [k for k in store if k in known]:
                    store.pop(key, None)
                    self._dirty = self._dirty or store is self._names
            self._solve_at = None
            for _ in range(_MAX_PASSES):
                owners = self._owner_sets(unknown, known)
                # One id claimed by two names is a contradiction: name neither.
                claims: dict[str, list[str]] = {}
                for key, (ids, _display) in owners.items():
                    if len(ids) == 1:
                        claims.setdefault(next(iter(ids)), []).append(key)
                progress = False
                for cid, keys in claims.items():
                    if len(keys) != 1:
                        continue
                    key = keys[0]
                    heard = self._visit_names.get(key)
                    # Rows can still be on their way for a name just heard, and
                    # for the visit that just ended.
                    ready = heard["at"] if heard is not None else self._closed_at
                    if moment < ready + SETTLE_SECONDS:
                        self._solve_by(ready + SETTLE_SECONDS)
                        continue
                    result.append((cid, owners[key][1]))
                    unknown.discard(cid)
                    known.add(key)
                    self._names.pop(key, None)
                    self._visit_names.pop(key, None)
                    self._dirty = True
                    progress = True
                if not progress:
                    break
        return result

    def candidates_for(self, cmdr_id, unknown_now, known_keys) -> list[str]:
        """Names that could still belong to this unnamed id, for display."""
        return self.candidates_by_id(unknown_now, known_keys).get(str(cmdr_id), [])

    def candidates_by_id(self, unknown_now, known_keys=()) -> dict[str, list[str]]:
        """Every unnamed id that some remembered name could still belong to, in one pass."""
        unknown = {str(c) for c in unknown_now}
        out: dict[str, list[str]] = {}
        with self._lock:
            live = set(self._visit_names)
            owners = self._owner_sets(unknown, known_keys)
            # Names heard on this visit first, then the ones that fit fewest people.
            for key, (ids, display) in sorted(
                owners.items(), key=lambda item: (item[0] not in live, len(item[1][0]), item[0])
            ):
                for cid in ids:
                    out.setdefault(cid, []).append(display)
        return out

    def forget_id(self, cmdr_id) -> None:
        """A removed commander can no longer own a name."""
        cid = str(cmdr_id)
        with self._lock:
            for entry in self._names.values():
                entry["visits"] = [[c for c in visit if c != cid] for visit in entry["visits"]]
            self._visit_ids.pop(cid, None)
            self._here.pop(cid, None)
            self._dirty = True

    # ----- persistence -------------------------------------------------------

    def _prune(self, now: float) -> None:
        for key in [k for k, e in self._names.items() if now - e.get("last", now) > _KEEP_SECONDS]:
            self._names.pop(key, None)
        if len(self._names) > _MAX_NAMES:
            newest = sorted(self._names.items(), key=lambda item: item[1].get("last", 0), reverse=True)
            self._names = dict(newest[:_MAX_NAMES])

    def load(self) -> None:
        path = self._path_fn()
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        names = data.get("names") if isinstance(data, dict) else None
        if not isinstance(names, dict):
            return
        cleaned = {}
        for key, entry in names.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            display = entry.get("name")
            visits = entry.get("visits")
            if not isinstance(display, str) or is_unknown_name(display) or not isinstance(visits, list):
                continue
            good = [
                [str(c) for c in visit if isinstance(c, (str, int)) and str(c).isdigit()]
                for visit in visits
                if isinstance(visit, list)
            ]
            good = [visit for visit in good if visit][-_MAX_VISITS_PER_NAME:]
            if not good:
                continue
            try:
                last = float(entry.get("last", 0))
            except (TypeError, ValueError):
                last = 0.0
            cleaned[name_key(display)] = {"name": display.strip(), "visits": good, "last": last}
        with self._lock:
            self._names = cleaned
            self._prune(time.time())

    def save(self, force: bool = False) -> None:
        with self._lock:
            if not self._dirty and not force:
                return
            payload = {"version": 1, "names": self._names}
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            self._dirty = False
        path = self._path_fn()
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(tmp, path)
        except OSError:
            with self._lock:
                self._dirty = True
