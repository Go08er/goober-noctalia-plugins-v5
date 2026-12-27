# Hydra Update Examiner

Hydra Update Examiner (HUE) tells you if there is a NixOS update for you. If
not yet, it shows how close Hydra is to one. One click starts your own update,
clean-up or optimize command in a terminal.

## Plugin

| Field | Value |
| --- | --- |
| ID | `goober/hydra-update-examiner` |
| Entries | Bar widget `hydra`, panel `actions`, service `status` |

## Requirements

- Noctalia v5.0.0-beta.8 or later (plugin API 22). Older Noctalia versions get
  HUE 0.4.3.
- `xdg-open`, for opening Hydra in the browser.
- Tested on Noctalia 5.0.0-beta.8, 5.2.0 and 5.8.0, on Sway. Not tested on
  niri.

## What you see

**In the bar:** a small bar and how many builds are left, such as `15` or
`6.2k`. It shows the blockers first and switches to the other builds once they
have all passed. That can drop the bar back to its start even though the update
is closer. A download icon means an update is ready. A warning means a blocker
failed. A crossed-out cloud means HUE can't reach Hydra. Hover for details.
Left or right click opens the panel. Middle click opens the widget's settings.

**In the panel:**

- A title that answers the question: *Up to date*, *15 blockers to go*,
  *Blockers passed*, *Update ready*, *A blocker failed* or *Can't reach Hydra*.
  One line below it says more.
- Two bars. **Blocking** counts the builds that must all pass before the
  channel can move. **Non-blocking** counts everything else Hydra builds. For
  each new version of a channel, Hydra checks all builds again (about 160,000
  on NixOS unstable) and reuses nearly all results from the time before. By
  default a bar therefore stands for at most 5,000 builds and stays at its
  start while more are left (**Blocking**, with far fewer, still shows them
  all). Beside **Non-blocking** you see only how many are left; hover the
  widget in the bar for the full numbers. You can change 5,000 in **Builds per
  bar**, or set it above the total to show all builds and both numbers.
- Three buttons: **Update**, **Clean** and **Optimize**. Each one always works.
  Update is filled in when an update is ready.
- Three small buttons: check again, open Hydra in the browser, and settings.
- Tooltips have the details: the installed version, the last check, and what
  Clean would remove.

*Update ready* means the channel is newer than the newest NixOS version you
have installed. HUE reads that from
`/nix/var/nix/profiles/system/nixos-version`, so it is also right after a
rebuild without a restart.

## Usage

Add this repository as a Git source in Noctalia, then enable the plugin:

```bash
noctalia msg plugins source add goober-v5 git https://github.com/Go08er/goober-noctalia-plugins-v5
noctalia msg plugins enable goober/hydra-update-examiner
```

Or use **Settings** → **Plugins** → add source: choose **Git**, name it
`goober-v5`, and enter the URL above.

Then add `goober/hydra-update-examiner:hydra` to your bar with the widget
picker.

### Set your commands

Open the plugin's settings: the gear in the panel, or **Settings** →
**Plugins**. Set the commands for the three buttons:

| Setting | Default |
| --- | --- |
| Update command | empty |
| Clean command | `sudo nix-env -p /nix/var/nix/profiles/system --delete-generations +5 && sudo nix-collect-garbage` |
| Optimize command | `nix-store --optimise` |

A typical update command is `sudo nixos-rebuild switch --upgrade`. Until you
set one, **Update** opens the settings.

Type each command as you would in your terminal. With **Run commands in my
shell** on (the default), HUE runs it in your shell (bash, zsh or fish, else
bash), so your aliases and functions work. Off, `sh` runs it exactly as
written. If a command worked in 0.5.0 and doesn't now, turn the switch off.

A click opens a terminal. It shows the command and runs it only after you press
Enter. When the command ends, the result stays until you press Enter again.
To stop a command, press Ctrl+C, then close the window. A second click while
that terminal is open starts nothing.

HUE uses Noctalia's terminal. If none is found, set `TERMINAL` to the name of
yours.

## Settings

The plugin settings apply to every HUE widget:

| Setting | Default | What it does |
| --- | --- | --- |
| Channel | NixOS unstable | The channel to follow. See [Supported channels](#supported-channels). |
| Exact channel | empty | A channel name such as `nixos-26.05`, used when Channel is "Exact channel". |
| Refresh minutes | 60 | How often HUE asks Hydra, from 1 to 1440. |
| Nearly done at | 90 | Once this percentage of the round's last builds (up to **Builds per bar**, 500 or fewer left by default) is finished, the widget uses its "nearly done" color and glyph. From the same share of all builds on, HUE asks about the blockers more often. |
| Builds per bar | 5000 | How many builds a bar stands for at most, from 500 to 250,000. While more are left, it stays at its start. Set it above the total (about 160,000 for NixOS unstable) to show all builds. |
| Update, Clean, Optimize command | see above | What the three buttons run. |
| Run commands in my shell | on | Runs the three commands in your shell, so aliases work. Off: `sh` runs them as written. |

Each widget in the bar has its own settings. Middle-click it to open them:

| Setting | Default |
| --- | --- |
| Number: always, under the pointer, or never | always |
| Color, Color when nearly done, Color when an update is ready | `primary` |
| Color when a blocker failed | `error` |
| Glyph when an update is ready | `download` |
| Glyph when a blocker failed | `alert-circle` |
| Glyph, Glyph when nearly done | empty (no glyph) |

## Supported channels

| Channel | Hydra jobset | Gate job |
| --- | --- | --- |
| `nixos-unstable` | `nixos:unstable` | `tested` |
| `nixos-unstable-small` | `nixos:unstable-small` | `tested` |
| `nixos-stable` | Current supported `nixos-YY.MM` | `tested` |
| `nixos-stable-small` | Current supported `nixos-YY.MM-small` | `tested` |
| `nixos-YY.MM` | `nixos:release-YY.MM` | `tested` |
| `nixos-YY.MM-small` | `nixos:release-YY.MM-small` | `tested` |
| `nixpkgs-unstable` | `nixpkgs:unstable` | `unstable` |

The exact channel must be one of these names. It is not a Hydra URL.
`nixos-stable` means the newest May or November release. Until that release
exists, the one before it stands in.

## Commands for scripts

```bash
noctalia msg plugin goober/hydra-update-examiner:status all refresh
noctalia msg plugin goober/hydra-update-examiner:status all force-refresh
noctalia msg plugin goober/hydra-update-examiner:status all open
noctalia msg panel-toggle goober/hydra-update-examiner:actions
```

| Command | Does |
| --- | --- |
| `refresh` | Checks again now, like the check-again button. Ignored within 30 seconds of a check that succeeded. |
| `force-refresh` | The same, without the 30-second wait. |
| `open` | Opens the channel's evaluations on Hydra in the browser. |
| `panel-toggle` | Opens or closes the panel. |

## Limits you may notice

- After a failed check, for example at login before the network is up, HUE
  tries again in 2 minutes, then 4, 8, 16 and 32, then every hour (or at your
  interval, if that is longer). Check again works at once and doesn't lengthen
  the wait.
- An update shows at the next check after the channel moved, so at most one
  interval late.
- Until the "Nearly done at" share of builds is finished (90 % by default), the
  blockers' numbers can be up to 6 hours old. Fresher ones would cost Hydra
  180 KB each time.
- A release that doesn't exist (yet), for example a mistyped one, shows *No
  such channel*.
- When Hydra can't be reached, the last answer stays, with its time.
- Clean keeps the 5 newest versions and the running one. Boot menu entries of
  removed versions go with the next rebuild.
- On Noctalia 5.0.0-beta.8 the number in the bar has the normal text color.
- If your `~/.bashrc` ends the shell, or always replaces it with another one
  (`exec`), the command never runs, and HUE can still say *Done.* Turn off
  **Run commands in my shell**.
- If your `~/.bashrc` starts fish (the NixOS wiki's way), HUE still runs bash,
  so fish's aliases aren't found. Write `fish -ic 'my-alias'`. fish
  abbreviations don't work at all.
- With bash, a step after `;` can still start unseen when you close the
  window, mostly while a command waits for sudo's password. Press Ctrl+C
  first, or join the steps with `&&`.

## Moving from 0.4.3

- The readiness score, "Launched", "ERR" and the Documentation button are gone,
  and so is `noctalia msg plugin goober/hydra-update-examiner:actions all
  documentation`.
- Left click now opens the panel instead of checking again.
- The default colors and glyphs changed. Values you set yourself keep working.
- HUE no longer needs `bash`, `curl`, `jq` or the other helper commands. Only
  `xdg-open` is left.
- `~/.cache/hydra-update-examiner/` is no longer used and can be deleted.

From the v4 plugin: Noctalia can't carry the settings over. Set them again in
each widget's settings. `percentDisplayMode` is now the widget's Number setting;
the v4 color and icon keys are the widget's color and glyph settings.

## How it works

HUE asks `channels.nixos.org` and `hydra.nixos.org` over HTTPS from inside
Noctalia; it starts no programs. A full check is four requests and about
212 KB. Each request names the plugin and this repository in its User-Agent.
The last answer is kept in `state.json` in the plugin's data folder, so it shows
at once after a restart.

Tests, which never contact Hydra: `python3 tests/test_hydra.py`.

## Development note

The v5 port was prepared with OpenAI Codex. Nearly all changes since then,
versions 0.5.0 to 0.5.2 included, were made with Claude. It is available as a
standalone custom Git source and has not been submitted to an upstream Noctalia
catalog.

## License

MIT. See `LICENSE`.
