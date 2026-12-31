# BeepBeep — EDMarketConnector plugin

**Originally by [Rhaged](https://github.com/rhagedx86/beep-beep-gui).** He is the original author of this plugin. If you enjoy it and want to support his work, you can buy him a coffee here: [Ko-fi](https://ko-fi.com/rhaged)

**[Download the latest release](https://github.com/Duceowen/beep-beep-gui/releases/latest/download/beep-beep-gui.zip)**

Plays a sound when commanders appear around you in Elite Dangerous. Optional stay-on-top Seen Commanders list, Modern Overlay announcements, and PvP helpers.

[All releases](https://github.com/Duceowen/beep-beep-gui/releases)

<img width="774" height="883" alt="Seen Commanders window" src="https://github.com/user-attachments/assets/1bc5a035-abfc-4027-9945-03c47ee6473a" />

## Install or update

1. Close EDMC.
2. Download the zip above.
3. Unzip it and copy the `beep-beep-gui` folder into your EDMC plugins directory:
   - Windows: `%LOCALAPPDATA%\EDMarketConnector\plugins`
4. If you already have the plugin, copy the new files **over** the existing folder.
5. **Never overwrite** `sounds\` (including `sounds\default`) or `seen_commanders.json`. Those are your custom sounds and commander list. Leave `beep_marks.jsonl` alone too.
6. Start EDMC.

## Features

- Sounds when commanders arrive, with mute and per-commander sound choices
- Seen Commanders pop-out: stay on top, opacity, presence ("Now") list
- **Hide during DSS/FSS** (on by default): the pop-out hides while you use the surface scanner or FSS, then returns to the same place without taking focus. Turn it off in Options if you want the list to stay up
- Hide from mouse (Windows): click-through while on foot, with Auto / Hidden / Shown
- Modern Overlay connection announcements and optional leave beeps
- FSD cooldown notice after an interdiction, then "FSD ready" when your drive is back
- Optional PvP overlay / whois lookup
- Session recording for troubleshooting (chat text is not saved)

## Changelog

### 1.1.48

**New look**

- The row in the EDMC window has a title, a **Seen Commanders** button, a mute button, and small links for "Hide from mouse" and Options. Clicking the title opens the list too
- The Seen Commanders list and the Options window have matching headers and headings. Everything still follows your EDMC theme

**Beeps**

- Slow loading screens no longer cause a second beep for the same commander, or beeps for people you are leaving behind
- Arrivals are judged by the game's own contact times: after dropping from supercruise, after dying, and when someone follows you into supercruise
- Scanning a commander before the game lists them no longer hides their arrival

**Kills, names and overlay**

- A damaged kill count file is set aside and the last good copy is used, instead of starting again from zero
- Closing a commander's window without editing the name no longer undoes a name found while it was open
- Several unnamed arrivals share one overlay line with a count, and PvP kills show the rank's name instead of a number
- One failed refresh no longer stops the list from updating

### 1.1.47

- Kills now count for commanders whose name was saved with a backtick or curly quote instead of the game's apostrophe (Na`Qan and Na'Qan). Kills already recorded show up after the update
- The same goes for matching arrivals and naming commanders
- Checking names against your journals now offers the game's apostrophe

### 1.1.46

**Cooldown notice**

- The overlay shows "FSD cooldown" after an interdiction, then "FSD ready" when the game says your own drive is back
- Killing the target, or the target jumping away, no longer clears it early
- The two cooldown options are now one: "Show interdiction cooldown in Modern Overlay". It still needs "Announce arrivals in Modern Overlay" on. If you had either cooldown option off, it stays off

**Overlay announcements**

- Arrivals are labelled and coloured by the sound you gave them: foe red, ganker blue, friend green, anyone else orange
- They also show how often you have seen and killed that commander
- When someone announced without a name gets one, the overlay follows up with "That was ..."

**Naming unknown commanders**

- Automatic naming is faster, and can name several unknowns by elimination
- One window to name several unknown commanders at once, with the possible names listed

**Seen Commanders list and windows**

- Colours come from your EDMC theme and follow it when you change it
- Commanders here now are bold, in your theme's highlight colour
- Columns fit their text at any EDMC text size, and names that do not fit end in "…". Saved column widths reset once
- Narrower Seen and Kills columns leave more room for names
- Bigger scrollbar handle on long lists
- The new naming and announcement texts are translated in all 14 languages

**Fixes**

- A failed whois lookup no longer shows as 0 kills / 0 deaths
- Automatic backups keep the 10 newest plus the first of each day for 14 days, so a busy day no longer pushes out older ones

### 1.1.41

- No more announcements of supercruise-only contacts as you drop out (the cause of extra beeps and overlay-only announcements)
- Your own interdiction target no longer beeps on the drop; a target that got away beeps once when listed with you back in supercruise
- No beep for the people you leave behind as you enter supercruise
- Unknown commanders are named from names seen across visits (scans, local chat, interdictions, kills); the list shows "could be" names with a button for each
- Your unnamed interdiction target is named from the row the game updates right after the drop, and others seen with them follow by elimination
- Much faster: the history file is read once per write, the seen list redraws about 4x faster, and the worker does far less work per tick
- Slow-tick, slow-poll and slow-journal warnings in the log for troubleshooting
- Settings are saved atomically, and a missing or removed history file no longer breaks updates

### 1.1.40

- Hide the Seen Commanders window during DSS (GuiFocus 9) and FSS (GuiFocus 10). Restores the previous position and stay-on-top state without taking focus. Options checkbox, on by default
- README and release zip names cleaned up so the download link above always points at the latest build

### 1.1.39

- After a failed or escaped interdiction, dropping out of supercruise no longer beeps the old instance
- Going back into supercruise after an interdiction drop no longer silences people from the previous supercruise instance
- Hyperspace jumps hold arrivals until FSDJump, so commanders are not announced in witchspace

### 1.1.38

- Cooldown status, PvP overlays, whois lookup, and earlier beep-timing fixes

Older notes are on the [Releases](https://github.com/Duceowen/beep-beep-gui/releases) page.

## Credits

Originally written by [Rhaged](https://github.com/rhagedx86/beep-beep-gui). Support his work on [Ko-fi](https://ko-fi.com/rhaged).

Credit goes to the other BeepBeep implementations, which provided the initial inspiration and general concept.

CMDR Kiranos tested Beep Beep on Linux and reported the bugs found there.

## License

Distributed under the **GNU General Public License v3** (or later). No warranty is provided. For full license details, see [GNU GPL v3](https://www.gnu.org/licenses/gpl-3.0.html).

This is a fork of [rhagedx86/beep-beep-gui](https://github.com/rhagedx86/beep-beep-gui).
