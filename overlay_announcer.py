import os
import sys
import textwrap
import threading
import time

from logutil import log
from beep_beep_config import config
from i18n import tl
import cooldown_timer as cooldown_state

ALERT_COLOR = "#13ec39"
# Arrival colors by tag (the sound chosen for a commander); "" is anyone else.
# Lines share one overlay message, which has one color, so a group takes the
# first color here that applies: foes, then strangers, then people you like.
TAG_COLORS = {
    "foe": "#ff3b3b",
    "": "#ff8c00",
    "ganker": "#4da6ff",
    "friend": "#13ec39",
}
ALERT_TTL = 3
ALERT_SIZE = "huge"
ALERT_X = 640
ALERT_Y = 192
ID_PREFIX = "beepbeep-connect-"
BATCH_ID = f"{ID_PREFIX}batch"
PLUGIN_NAME = "BeepBeep"

# The cooldown uses its own id prefix and its own Modern Overlay group, so the
# CMDR can position it independently of the connection announcements.
COOLDOWN_ID_PREFIX = "beepbeep-cooldown-"
COOLDOWN_ID = f"{COOLDOWN_ID_PREFIX}timer"
COOLDOWN_GROUP_NAME = "BeepBeep Cooldown"
COOLDOWN_TICK_SECONDS = 1.0
COOLDOWN_TTL = 2
COOLDOWN_COLOR = "#ff8c00"
READY_TTL = 5

# PvP kill/death banners get their own group so the CMDR can place them
# independently of arrivals and the cooldown banner.
PVP_ID_PREFIX = "beepbeep-kill-"
PVP_GROUP_NAME = "BeepBeep Kills"
PVP_TTL_SECONDS = 12
PVP_MAX_ACTIVE = 5
PVP_STACK_OFFSET_Y = 80
PVP_LINE_STEP = 28
PVP_WRAP_WIDTH = 40
PVP_KILL_COLOR = "#ff8c00"
PVP_DEATH_COLOR = "#ff3b3b"
PVP_SIZE = "large"
PVP_TICK_SECONDS = 1.0

WHOIS_ID_PREFIX = "beepbeep-whois-"
WHOIS_ID = f"{WHOIS_ID_PREFIX}result"
WHOIS_GROUP_NAME = "BeepBeep WhoIs"
WHOIS_TTL = 5

_lock = threading.Lock()
_initialised = False
_send = None
_define_group = None
_group_ready = False
_cooldown_group_ready = False
_pvp_group_ready = False
_whois_group_ready = False
_missing_logged = False

_cooldown_lock = threading.Lock()
_cooldown_timer = None
_cooldown_generation = 0

_pvp_lock = threading.Lock()
_pvp_entries = []
_pvp_seq = 0
_pvp_timer = None
_pvp_generation = 0

# Active announcement lines keyed by per-message id. Every announce call
# prunes expired lines and re-sends the survivors as ONE multi-line payload
# so Modern Overlay stacks them vertically instead of overlapping at x/y.
_active_lock = threading.Lock()
_active = {}

# Every send bumps the generation and arms a timer. If nothing newer is sent
# before the timer fires, the batch is cleared explicitly instead of relying
# on the overlay to age it out.
_generation = 0
_clear_timer = None


def _import_edmcoverlay():
    try:
        from EDMCOverlay import edmcoverlay
        return edmcoverlay
    except Exception:
        pass

    try:
        plugins_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        overlay_dir = os.path.join(plugins_dir, "ModernOverlay")
        if os.path.isdir(overlay_dir) and overlay_dir not in sys.path:
            sys.path.append(overlay_dir)
        from EDMCOverlay import edmcoverlay
        return edmcoverlay
    except Exception:
        pass

    try:
        from edmcoverlay import edmcoverlay
        return edmcoverlay
    except Exception:
        return None


def _ensure_imports() -> bool:
    global _initialised, _send, _define_group, _missing_logged
    if _initialised:
        return True

    with _lock:
        if _initialised:
            return True

        edmcoverlay = _import_edmcoverlay()
        if edmcoverlay is None:
            if not _missing_logged:
                _missing_logged = True
                log.info("Modern Overlay not found; connection announcements unavailable")
            return False

        send = getattr(edmcoverlay, "send_overlay_message", None)
        if send is None:
            return False

        _send = send
        try:
            from overlay_plugin import overlay_api
            _define_group = getattr(overlay_api, "define_plugin_group", None)
        except Exception:
            _define_group = None

        _initialised = True
        log.info("Modern Overlay connection announcements enabled")
        return True


def _ensure_group() -> None:
    global _group_ready
    if _group_ready or _define_group is None:
        return

    try:
        _define_group(
            plugin_name=PLUGIN_NAME,
            plugin_matching_prefixes=["beepbeep-"],
            plugin_group_name=tl("BeepBeep Connections"),
            plugin_group_prefixes=[ID_PREFIX],
            plugin_group_anchor="center",
            plugin_group_offset_x=0,
            plugin_group_offset_y=0,
            payload_justification="center",
            controller_preview_box_mode="last",
        )
        _group_ready = True
        log.info("Registered BeepBeep overlay group with Modern Overlay")
    except Exception as exc:
        log.info("Could not register BeepBeep overlay group yet: %s", exc)


def _ensure_cooldown_group() -> None:
    global _cooldown_group_ready
    if _cooldown_group_ready or _define_group is None:
        return

    try:
        _define_group(
            plugin_name=PLUGIN_NAME,
            plugin_matching_prefixes=["beepbeep-"],
            plugin_group_name=tl(COOLDOWN_GROUP_NAME),
            plugin_group_prefixes=[COOLDOWN_ID_PREFIX],
            plugin_group_anchor="top",
            plugin_group_offset_x=0,
            plugin_group_offset_y=60,
            payload_justification="center",
            controller_preview_box_mode="last",
        )
        _cooldown_group_ready = True
        log.info("Registered BeepBeep cooldown overlay group")
    except Exception as exc:
        log.info("Could not register BeepBeep cooldown overlay group yet: %s", exc)


def _ensure_pvp_group() -> None:
    global _pvp_group_ready
    if _pvp_group_ready or _define_group is None:
        return

    try:
        _define_group(
            plugin_name=PLUGIN_NAME,
            plugin_matching_prefixes=["beepbeep-"],
            plugin_group_name=tl(PVP_GROUP_NAME),
            plugin_group_prefixes=[PVP_ID_PREFIX],
            plugin_group_anchor="center",
            plugin_group_offset_x=0,
            plugin_group_offset_y=0,
            payload_justification="center",
            controller_preview_box_mode="last",
        )
        _pvp_group_ready = True
        log.info("Registered BeepBeep PvP kill overlay group")
    except Exception as exc:
        log.info("Could not register BeepBeep PvP kill overlay group yet: %s", exc)


def _ensure_whois_group() -> None:
    global _whois_group_ready
    if _whois_group_ready or _define_group is None:
        return

    try:
        _define_group(
            plugin_name=PLUGIN_NAME,
            plugin_matching_prefixes=["beepbeep-"],
            plugin_group_name=tl(WHOIS_GROUP_NAME),
            plugin_group_prefixes=[WHOIS_ID_PREFIX],
            plugin_group_anchor="center",
            plugin_group_offset_x=0,
            plugin_group_offset_y=120,
            payload_justification="center",
            controller_preview_box_mode="last",
        )
        _whois_group_ready = True
        log.info("Registered BeepBeep WhoIs overlay group")
    except Exception as exc:
        log.info("Could not register BeepBeep WhoIs overlay group yet: %s", exc)


def _tag(entry) -> str:
    """The friend, foe or ganker sound chosen for this commander, or an empty string."""
    sound = os.path.splitext(str(entry.get("sound") or "").strip().lower())[0]
    return sound if sound in TAG_COLORS else ""


def _count(entry, key) -> int:
    try:
        return int(entry.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _format_line(entry, named_later: bool = False) -> str:
    """One arrival line, or the follow-up once an unnamed arrival has a name."""
    raw_name = str(entry.get("name") or "").strip()
    tag = _tag(entry)
    if not raw_name or raw_name.lower() == "unknown":
        line = tl("A commander has jumped in")
    elif named_later:
        line = tl("That was {NAME}").format(NAME=raw_name)
    elif tag:
        # The label already says this is an arrival; keep the line short.
        line = raw_name
    else:
        line = tl("Commander {NAME} has jumped in").format(NAME=raw_name)
    if tag:
        line = f"{tl(tag.upper())}: {line}"
    facts = []
    seen = _count(entry, "seen_count")
    if seen > 1:
        facts.append(tl("seen {COUNT}x").format(COUNT=seen))
    kills = _count(entry, "kills")
    if kills > 0:
        facts.append(tl("killed {COUNT}x").format(COUNT=kills))
    return f"{line} - {', '.join(facts)}" if facts else line


def _merge_lines(lines) -> list[str]:
    """Several unnamed arrivals share one line with a count."""
    counts: dict[str, int] = {}
    for line in lines:
        counts[line] = counts.get(line, 0) + 1
    return [line if count == 1 else f"{line} (x{count})" for line, count in counts.items()]


def _batch_color(tags) -> str:
    for tag, color in TAG_COLORS.items():
        if tag in tags:
            return color
    return TAG_COLORS[""]


def _message_id(entry) -> str:
    cmdr_id = str(entry.get("commander_id") or "").strip()
    if cmdr_id:
        return f"{ID_PREFIX}{cmdr_id}"
    raw_name = str(entry.get("name") or "").strip()
    if raw_name and raw_name.lower() != "unknown":
        slug = "".join(ch if ch.isalnum() else "_" for ch in raw_name.lower())
        return f"{ID_PREFIX}{slug}"
    return f"{ID_PREFIX}unknown"


def _send_message(item_id: str, text: str, color: str = ALERT_COLOR) -> None:
    payload = {
        "event": "LegacyOverlay",
        "type": "message",
        "id": item_id,
        "plugin": PLUGIN_NAME,
        "text": text,
        "color": color,
        "size": ALERT_SIZE,
        "x": ALERT_X,
        "y": ALERT_Y,
        "ttl": ALERT_TTL,
    }
    try:
        _send(payload)
        log.info("Overlay announce sent: %s", text)
    except Exception:
        log.exception("Failed to send overlay connection announcement")


def _clear_payload(item_id: str) -> dict:
    return {
        "event": "LegacyOverlay",
        "type": "message",
        "id": item_id,
        "plugin": PLUGIN_NAME,
        "text": "",
        "ttl": 0,
    }


def _send_clear() -> None:
    """Send a LegacyOverlay clear (ttl 0 with the same id) for the batch."""
    if _send is None:
        return
    try:
        _send(_clear_payload(BATCH_ID))
    except Exception:
        log.exception("Failed to clear overlay connection announcement")


def _send_cooldown(text: str, ttl: int, color: str = COOLDOWN_COLOR) -> None:
    if _send is None:
        return
    try:
        _send({
            "event": "LegacyOverlay",
            "type": "message",
            "id": COOLDOWN_ID,
            "plugin": PLUGIN_NAME,
            "text": text,
            "color": color,
            "size": ALERT_SIZE,
            "x": ALERT_X,
            "y": ALERT_Y,
            "ttl": ttl,
        })
    except Exception:
        log.exception("Failed to send overlay cooldown")


def _clear_cooldown_message() -> None:
    if _send is None:
        return
    try:
        _send(_clear_payload(COOLDOWN_ID))
    except Exception:
        log.exception("Failed to clear overlay cooldown")


def _expire_batch(generation: int) -> None:
    with _active_lock:
        if generation != _generation:
            return
        _active.clear()
    _send_clear()


def announce_name_conflict(name: str, count: int) -> None:
    if not config.get_config("overlay_announce", False):
        return
    if not _ensure_imports():
        return
    _ensure_group()
    _send_message(
        f"{ID_PREFIX}name-conflict",
        tl("'{NAME}' matches {COUNT} commanders here").format(NAME=name, COUNT=count),
    )


def clear_connected() -> None:
    """Remove any connection announcement still on screen (jump, shutdown, stop)."""
    global _generation, _clear_timer
    with _active_lock:
        _generation += 1
        _active.clear()
        if _clear_timer is not None:
            _clear_timer.cancel()
            _clear_timer = None
    if _initialised:
        _send_clear()


def announce_named(entries) -> None:
    """Follow up on arrivals that were announced before their name was known."""
    announce_connected(entries, named_later=True)


def announce_connected(entries, named_later: bool = False) -> None:
    global _generation, _clear_timer
    if not entries:
        return
    if not config.get_config("overlay_announce", False):
        return
    if not _ensure_imports():
        return

    _ensure_group()

    now = time.monotonic()
    with _active_lock:
        expired = [key for key, item in _active.items() if item["expires"] <= now]
        for key in expired:
            del _active[key]

        for entry in entries:
            item_id = _message_id(entry)
            _active[item_id] = {
                "line": _format_line(entry, named_later),
                "tag": _tag(entry),
                "expires": now + ALERT_TTL,
            }

        # Oldest first, newest last, so the newest line sits at the bottom
        # of the multi-line block.
        text = "\n".join(_merge_lines(item["line"] for item in _active.values()))
        color = _batch_color({item["tag"] for item in _active.values()})

        if not text:
            return

        _generation += 1
        generation = _generation
        if _clear_timer is not None:
            _clear_timer.cancel()
        _clear_timer = threading.Timer(ALERT_TTL + 0.5, _expire_batch, args=(generation,))
        _clear_timer.daemon = True
        _clear_timer.start()

    _send_message(BATCH_ID, text, color)


def _cooldown_tick(generation: int) -> None:
    global _cooldown_timer
    if not cooldown_state.is_active():
        with _cooldown_lock:
            if generation != _cooldown_generation:
                return
        stop_cooldown()
        return
    with _cooldown_lock:
        # Sent under the lock, so a late refresh cannot replace "FSD ready".
        if generation != _cooldown_generation:
            return
        _send_cooldown(tl("FSD cooldown"), COOLDOWN_TTL)
        _cooldown_timer = threading.Timer(COOLDOWN_TICK_SECONDS, _cooldown_tick, args=(generation,))
        _cooldown_timer.daemon = True
        _cooldown_timer.start()


def start_cooldown() -> None:
    """Show a status-only FSD cooldown banner until the flag clears."""
    global _cooldown_generation, _cooldown_timer
    if not config.get_config("cooldown_timer", True):
        return
    if not config.get_config("overlay_announce", False):
        return
    if not _ensure_imports():
        return
    _ensure_cooldown_group()
    with _cooldown_lock:
        _cooldown_generation += 1
        generation = _cooldown_generation
        if _cooldown_timer is not None:
            _cooldown_timer.cancel()
            _cooldown_timer = None
    log.info("Overlay cooldown banner started")
    _cooldown_tick(generation)


def finish_cooldown() -> None:
    """The drive is ready: say so for a few seconds in place of the cooldown notice."""
    global _cooldown_generation, _cooldown_timer
    if not config.get_config("cooldown_timer", True) or not config.get_config("overlay_announce", False):
        return
    if not _ensure_imports():
        return
    with _cooldown_lock:
        _cooldown_generation += 1
        if _cooldown_timer is not None:
            _cooldown_timer.cancel()
            _cooldown_timer = None
        _send_cooldown(tl("FSD ready"), READY_TTL, ALERT_COLOR)
    log.info("Overlay FSD ready shown")


def stop_cooldown() -> None:
    """Cancel the ticker and remove the cooldown banner from the overlay."""
    global _cooldown_generation, _cooldown_timer
    with _cooldown_lock:
        _cooldown_generation += 1
        if _cooldown_timer is not None:
            _cooldown_timer.cancel()
            _cooldown_timer = None
    if _initialised:
        _clear_cooldown_message()
        log.info("Overlay cooldown banner cleared")


def _pvp_redraw(generation: int) -> None:
    global _pvp_timer
    with _pvp_lock:
        if generation != _pvp_generation:
            return
        now = time.time()
        _pvp_entries[:] = [entry for entry in _pvp_entries if entry["expire"] > now]
        entries = list(_pvp_entries)
    if not entries:
        with _pvp_lock:
            _pvp_timer = None
        return
    cursor_y = ALERT_Y + PVP_STACK_OFFSET_Y
    for entry in entries:
        try:
            _send({
                "event": "LegacyOverlay",
                "type": "message",
                "id": entry["id"],
                "plugin": PLUGIN_NAME,
                "text": entry["text"],
                "color": entry["color"],
                "size": PVP_SIZE,
                "x": ALERT_X,
                "y": cursor_y,
                "ttl": max(1, round(entry["expire"] - time.time())),
            })
        except Exception:
            log.exception("Failed to send PvP kill overlay")
        cursor_y += PVP_LINE_STEP
    with _pvp_lock:
        if generation != _pvp_generation:
            return
        _pvp_timer = threading.Timer(PVP_TICK_SECONDS, _pvp_redraw, args=(generation,))
        _pvp_timer.daemon = True
        _pvp_timer.start()


def ensure_pvp_group() -> None:
    """Register the kill group at startup so it can be positioned in !ovr."""
    if not _ensure_imports():
        return
    _ensure_pvp_group()


_COMBAT_RANKS = (
    "Harmless", "Mostly Harmless", "Novice", "Competent", "Expert",
    "Master", "Dangerous", "Deadly", "Elite",
    "Elite I", "Elite II", "Elite III", "Elite IV", "Elite V",
)


def _rank_name(rank) -> str:
    """PVPKill gives the rank as a number, Died gives it as text."""
    if isinstance(rank, int) and not isinstance(rank, bool):
        return _COMBAT_RANKS[rank] if 0 <= rank < len(_COMBAT_RANKS) else str(rank)
    return str(rank) if rank is not None else "?"


def announce_pvp_kill(kind, name, rank=None, ship=None, system=None) -> None:
    """Show a stacked kill or death banner from journal data only."""
    global _pvp_seq, _pvp_generation, _pvp_timer
    if not config.get_config("pvp_overlay", False):
        return
    if not isinstance(name, str) or not name.strip():
        return
    if not _ensure_imports():
        return
    _ensure_pvp_group()

    details = " - ".join(
        str(part).strip() for part in (ship, system)
        if isinstance(part, str) and part.strip()
    )
    template = (
        "KILL: CMDR {NAME} ({RANK}) - {DETAILS}"
        if kind == "kill"
        else "DEATH: CMDR {NAME} ({RANK}) - {DETAILS}"
    )
    text = tl(template).format(
        NAME=name.strip(),
        RANK=_rank_name(rank),
        DETAILS=details,
    ).rstrip(" -")
    text = textwrap.fill(
        " ".join(text.split()),
        width=PVP_WRAP_WIDTH,
        break_long_words=False,
        break_on_hyphens=False,
    )
    color = PVP_KILL_COLOR if kind == "kill" else PVP_DEATH_COLOR

    with _pvp_lock:
        _pvp_generation += 1
        generation = _pvp_generation
        if _pvp_timer is not None:
            _pvp_timer.cancel()
            _pvp_timer = None
        _pvp_seq += 1
        _pvp_entries.insert(0, {
            "id": f"{PVP_ID_PREFIX}{_pvp_seq}",
            "text": text,
            "color": color,
            "expire": time.time() + PVP_TTL_SECONDS,
        })
        overflow = _pvp_entries[PVP_MAX_ACTIVE:]
        del _pvp_entries[PVP_MAX_ACTIVE:]
    for entry in overflow:
        try:
            _send(_clear_payload(entry["id"]))
        except Exception:
            log.exception("Failed to clear an old PvP kill overlay")
    _pvp_redraw(generation)


def clear_pvp_kills() -> None:
    """Remove all kill/death banners (shutdown or manual reset)."""
    global _pvp_generation, _pvp_timer
    with _pvp_lock:
        _pvp_generation += 1
        if _pvp_timer is not None:
            _pvp_timer.cancel()
            _pvp_timer = None
        entries = list(_pvp_entries)
        _pvp_entries.clear()
    if _send is None:
        return
    for entry in entries:
        try:
            _send(_clear_payload(entry["id"]))
        except Exception:
            log.exception("Failed to clear PvP kill overlay")


def ensure_whois_group() -> None:
    """Register the WhoIs group at startup so it can be positioned in !ovr."""
    if not _ensure_imports():
        return
    _ensure_whois_group()


def announce_pvp_whois(kind, name, kills=0, deaths=0, combat_logger=False) -> None:
    """Show a short whois banner from a cached, rate-limited lookup."""
    if not config.get_config("pvp_overlay", False):
        return
    if not isinstance(name, str) or not name.strip():
        return
    if not _ensure_imports():
        return
    _ensure_whois_group()

    name = name.strip()
    if kind == "unknown":
        text = tl("CMDR {NAME} not known to Bot").format(NAME=name)
    else:
        combat = tl(" <COMBAT LOGGER>") if combat_logger else ""
        text = tl("CMDR {NAME} @ {KILLS} K / {DEATHS} D{COMBAT}").format(
            NAME=name, KILLS=kills, DEATHS=deaths, COMBAT=combat
        )
    try:
        _send({
            "event": "LegacyOverlay",
            "type": "message",
            "id": WHOIS_ID,
            "plugin": PLUGIN_NAME,
            "text": text,
            "color": ALERT_COLOR,
            "size": "large",
            "x": ALERT_X,
            "y": ALERT_Y + 120,
            "ttl": WHOIS_TTL,
        })
    except Exception:
        log.exception("Failed to send PvP WhoIs overlay")


def clear_pvp_whois() -> None:
    if _send is None:
        return
    try:
        _send(_clear_payload(WHOIS_ID))
    except Exception:
        log.exception("Failed to clear PvP WhoIs overlay")
