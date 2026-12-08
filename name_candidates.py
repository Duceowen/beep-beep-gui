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

Visits are counted only once they end (supercruise, jump, death, load), so a
commander who arrives late in the same instance is still included. Wing
names are not used: wingmates can be anywhere.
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


class NameCandidates:
    def __init__(self, path_fn):
        # path_fn returns the file path at call time, so tests can redirect it.
        self._path_fn = path_fn
        self._lock = threading.Lock()
        # key -> {"name": display, "visits": [[ids], ...], "last": unix time}
        self._names: dict[str, dict] = {}
        self._visit_names: dict[str, str] = {}
        self._visit_ids: set[str] = set()
        self._late_visit: list[str] | None = None
        self._closed_at = 0.0
        self._dirty = False

    # ----- recording a visit -------------------------------------------------

    def note_heard(self, kind: str, name, known_keys) -> None:
        """A journal line named a commander in this instance."""
        if kind not in EVIDENCE_KINDS or not isinstance(name, str) or is_unknown_name(name):
            return
        cleaned = name.strip()
        key = name_key(cleaned)
        if key in known_keys:
            return
        with self._lock:
            self._visit_names.setdefault(key, cleaned)

    def heard_this_visit(self, name) -> bool:
        """True when this name was already noted in the open visit (skip the lookup)."""
        if not isinstance(name, str):
            return False
        with self._lock:
            return name_key(name) in self._visit_names

    def note_present(self, unknown_ids, now: float | None = None, from_history: bool = False) -> None:
        """Unnamed commanders in the instance, or whose history row the game just
        updated (from_history). A commander the plugin keeps silent still
        counts, because the game listed them. Only history updates can belong
        to the visit that just ended."""
        if not unknown_ids:
            return
        moment = time.time() if now is None else now
        ids = {str(cid) for cid in unknown_ids}
        with self._lock:
            self._visit_ids.update(ids)
            late = self._late_visit if from_history else None
            if late is not None and moment - self._closed_at <= _LATE_IDS_SECONDS:
                added = sorted(ids - set(late))
                if added and len(late) + len(added) <= _MAX_IDS_PER_VISIT:
                    late.extend(added)
                    late.sort()
                    self._dirty = True

    def close_visit(self, now: float | None = None) -> bool:
        """The instance ended. Returns True when the visit added evidence."""
        moment = time.time() if now is None else now
        with self._lock:
            names = self._visit_names
            ids = self._visit_ids
            self._visit_names = {}
            self._visit_ids = set()
            self._late_visit = None
            if not names or not ids or len(ids) > _MAX_IDS_PER_VISIT:
                return False
            visit = sorted(ids)
            # The same list is shared by every name heard on this visit, so
            # late ids reach all of them.
            self._late_visit = visit
            self._closed_at = moment
            for key, display in names.items():
                entry = self._names.setdefault(key, {"name": display, "visits": [], "last": moment})
                entry["name"] = display
                entry["visits"].append(visit)
                entry["visits"] = entry["visits"][-_MAX_VISITS_PER_NAME:]
                entry["last"] = moment
            self._prune(moment)
            self._dirty = True
            return True

    def discard_visit(self) -> None:
        """Forget the open visit without counting it (e.g. a replayed journal)."""
        with self._lock:
            self._visit_names = {}
            self._visit_ids = set()

    # ----- inference ---------------------------------------------------------

    def infer(self, unknown_now, known_keys) -> list[tuple[str, str]]:
        """(id, name) pairs that are certain under the rule above.

        unknown_now: ids whose saved name is still unknown.
        known_keys: name keys already saved for some commander.
        Names are removed once they are saved, so they are never reused.
        """
        unknown = {str(cid) for cid in unknown_now}
        known = set(known_keys)
        result: list[tuple[str, str]] = []
        with self._lock:
            for key in [k for k in self._names if k in known]:
                self._names.pop(key, None)
                self._dirty = True
            for _ in range(_MAX_PASSES):
                owners: dict[str, set[str]] = {}
                for key, entry in self._names.items():
                    if key in known:
                        continue
                    remaining = None
                    for visit in entry["visits"]:
                        here = set(visit) & unknown
                        remaining = here if remaining is None else remaining & here
                        if not remaining:
                            break
                    if remaining and len(remaining) == 1:
                        owners[key] = remaining
                # One id claimed by two names is a contradiction: name neither.
                claims: dict[str, list[str]] = {}
                for key, ids in owners.items():
                    claims.setdefault(next(iter(ids)), []).append(key)
                progress = False
                for cid, keys in claims.items():
                    if len(keys) != 1:
                        continue
                    key = keys[0]
                    result.append((cid, self._names[key]["name"]))
                    unknown.discard(cid)
                    known.add(key)
                    self._names.pop(key, None)
                    self._dirty = True
                    progress = True
                if not progress:
                    break
        return result

    def candidates_for(self, cmdr_id, unknown_now, known_keys) -> list[str]:
        """Names that could still belong to this unnamed id, for display."""
        cid = str(cmdr_id)
        unknown = {str(c) for c in unknown_now}
        out = []
        with self._lock:
            for key, entry in self._names.items():
                if key in known_keys:
                    continue
                possible = True
                seen_with = False
                for visit in entry["visits"]:
                    here = set(visit) & unknown
                    if cid not in here:
                        possible = False
                        break
                    seen_with = True
                if possible and seen_with:
                    out.append(entry["name"])
        return sorted(out, key=str.casefold)

    def candidates_by_id(self, unknown_now, known_keys=()) -> dict[str, list[str]]:
        """Every unnamed id that some remembered name could still belong to, in one pass."""
        unknown = {str(c) for c in unknown_now}
        out: dict[str, list[str]] = {}
        with self._lock:
            for key, entry in self._names.items():
                if key in known_keys:
                    continue
                remaining = None
                for visit in entry["visits"]:
                    here = set(visit) & unknown
                    remaining = here if remaining is None else remaining & here
                    if not remaining:
                        break
                for cid in remaining or ():
                    out.setdefault(cid, []).append(entry["name"])
        for names in out.values():
            names.sort(key=str.casefold)
        return out

    def forget_id(self, cmdr_id) -> None:
        """A removed commander can no longer own a name."""
        cid = str(cmdr_id)
        with self._lock:
            for entry in self._names.values():
                entry["visits"] = [[c for c in visit if c != cid] for visit in entry["visits"]]
            self._visit_ids.discard(cid)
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
