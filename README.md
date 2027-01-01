# Beep Beep

**Originally by [Rhaged](https://github.com/rhagedx86/beep-beep-gui).** He is the original author of this plugin. If you enjoy it, you can buy him a coffee: [Ko-fi](https://ko-fi.com/rhaged)

**[Download the latest release](https://github.com/Duceowen/beep-beep-gui/releases/latest/download/beep-beep-gui.zip)**

Plays a sound when commanders show up near you in Elite Dangerous, and remembers who you have met. A plugin for [EDMC](https://github.com/EDCD/EDMarketConnector).

![Seen Commanders list](https://raw.githubusercontent.com/Duceowen/beep-beep-gui/release/docs/list.png)

*Made-up commanders.*

## Install

1. **[Download the zip](https://github.com/Duceowen/beep-beep-gui/releases/latest/download/beep-beep-gui.zip)** and open it.
2. In EDMC, go to **File > Settings > Plugins** and click **Open** to see your plugins folder.
3. Drag the `beep-beep-gui` folder from the zip into it. Updating? Do the same and let it replace the files.
4. Restart EDMC.

Your sounds and commander list are not in the zip, so an update leaves them alone.

After that, Beep Beep checks GitHub when EDMC starts and offers a newer release if one is out. It asks before installing, then closes EDMC so you can start it again. A failed check stays quiet and does not interrupt the plugin.

Want everything at once? Get the **[EDMC Megapack](https://github.com/Duceowen/EDMC-Megapack)**: this plugin and four more in one download.

## What you get

- **Sounds** for friend, foe and neutral, or your own sound for one commander
- **Seen Commanders**: a list of who you have met, how often, and your PvP kills on them
- **Stays out of the way**: hides while you scan (DSS/FSS), and can let mouse clicks through on foot (Windows)
- **On-screen messages** for arrivals, PvP kills and your FSD cooldown, if you have [Modern Overlay](https://github.com/SweetJonnySauce/EDMCModernOverlay)
- 14 languages

## Using it

- **Seen Commanders** in the EDMC window opens the list. The speaker mutes it.
- **Double-click a commander** to change their name or sound. Right-click for more.
- **Options** has volume, alerts, opacity, and backups of your list.
- **Your own sounds**: Options > **Open sounds folder**, drop in WAV or MP3 files, then **Reload sounds**.

## What's new

### 1.1.50

- The update check reads this plugin's own version, so 1.1.49 no longer offers itself as an update when another plugin has already loaded a module named version

### 1.1.49

- When EDMC starts, Beep Beep checks GitHub for a newer release, asks before installing, and leaves your sounds and commander list in place
- Options, confirmations, file dialogs, and other plugin pop-ups stay in front of Seen Commanders while that list is kept above the game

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

[Older changes](https://github.com/Duceowen/beep-beep-gui/blob/release/CHANGELOG.md)

## Credits and license

Originally written by [Rhaged](https://github.com/rhagedx86/beep-beep-gui). Thanks to the other BeepBeep versions for the idea, and to CMDR Kiranos for testing on Linux.

[GNU GPL v3](LICENSE) or later, the same as Rhaged's original. No warranty.
