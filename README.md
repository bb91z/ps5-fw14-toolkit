# PS5 firmware 14.00 toolkit

One launcher, `ps5.py`, that brings a PS5 on firmware **14.00** up from a computer on the same home network: jailbreak, kstuff, nexHEN, then ShadowMountPlus, Tailscale and the PS2 and PS3 emulators. It collects the commands and the small fixes that were needed to make existing community projects work together on 14.00.

> **Read this first.** This is hobby software for your own console. It has been run on **one** console only (see [What was tested](#what-was-tested)). The jailbreak it uses is described by its authors as early alpha/beta. You can lose data or have to reinstall the system software. Nothing here contains games, BIOS files, keys or Sony firmware, and nothing here helps you get them.

## What it does

| Command | What happens |
|---|---|
| `ps5.py setup` | Asks for the console's address and this computer's address, then fetches the official files |
| `ps5.py boot` | Every boot: jailbreak (Kraken), then kstuff, then nexHEN, one after the other |
| `ps5.py shadowmount` | Loads ShadowMountPlus, which puts homebrew folders on the home screen |
| `ps5.py tailscale` | Loads Tailscale, for Remote Play from outside your home |
| `ps5.py ps2-install`, `ps2-files`, `ps2-tiles` | PS5SX2 (PS2 emulator): install it, copy your own BIOS and games, switch its home-screen game tiles |
| `ps5.py kong3-install`, `kong3-game`, `kong3-tile` | Kong3 (PS3 emulator): install it, copy your own game, make a home-screen tile for one game |
| `ps5.py exploit` | Only the jailbreak page server, for manual retries |
| `ps5.py status` | Which files are in place, and which services answer on the console |

Every command passes its extra options to the script it starts. Add `--help` after a command to see them.

## What was tested

| | |
|---|---|
| Console | One retail PS5, model CFI-1000, firmware 14.00 |
| Computer | A Mac (Apple silicon), Python 3.14 |
| Works there, as seen on the console | Jailbreak + kstuff + nexHEN from one command; a homebrew package starts; Tailscale with Remote Play from outside; ShadowMountPlus registers titles; Kong3 opens; PS5SX2 opens and lists a game |
| Seen only in the console's log | Kong3 started a PS3 game and drew frames after the first compile |
| Written, checked only against local stand-in servers | The `ps5.py` launcher itself; the PS5SX2 game-tile switch; the Kong3 game-tile maker |
| Never run | Anything on Windows or Linux; firmware 14.10; any other console |

What that means for you:

- **Firmware.** Only 14.00. The upstream jailbreak supports 14.00 and 14.10, and the kstuff branch says 14.00 to 14.10, but 14.10 was not run with this toolkit, and the ShadowMountPlus change here is for the 14.00 row only.
- **Console model.** None of the upstream projects lists models. The addresses these tools use depend on the firmware, so another model on 14.00 is expected to behave the same, but nobody has checked that with this toolkit.
- **Windows and Linux.** The launcher and the scripts use only Python's standard library and avoid system-specific calls where they can. They have not been run on Windows or Linux. The automatic retry is macOS only.
- **The jailbreak misses often.** That is normal for this exploit: its own instructions say several tries may be needed and that a first-try success is not guaranteed.

## What you need

- A PS5 on firmware 14.00 and a computer on the same home network.
- Python 3.8 or newer. Nothing else to install.
- Administrator rights on the computer while the jailbreak runs: its page server listens on UDP 53 and TCP 443.
- For automatic retries (macOS only): [chiaki-ng](https://github.com/chiaki-ng/chiaki-ng) with a Remote Play stream to the console open, and the Accessibility permission for your terminal app.

## First time

```
git clone https://github.com/bb91z/ps5-fw14-toolkit.git
cd ps5-fw14-toolkit
python3 ps5.py setup
```

`setup` asks for two addresses and saves them in `config.json`, which stays on your computer:

- the console's address: on the PS5 under Settings > Network > View Connection Status;
- this computer's address on the same network.

It then downloads three official files from their own projects and checks each against a pinned checksum: the Kraken jailbreak host, nexHEN v1.10 and ShadowMountPlus 1.7beta13. The emulators are separate and bigger: `python3 ps5.py fetch ps2`, `python3 ps5.py fetch ps3`.

On Windows use `py ps5.py ...` or `python ps5.py ...` in place of `python3 ps5.py ...`.

### Point the PS5 at your computer

On the PS5: Settings > Network > Settings > Set Up Internet Connection > your network > Options > Advanced Settings > DNS Settings > Manual. Set the primary DNS to this computer's address and the secondary to `0.0.0.0`. Set DNS back to Automatic when you no longer want the jailbreak page.

## Every boot

Start from a console that was turned fully off from the menu and turned on again. Then, in this order:

```
python3 ps5.py boot
python3 ps5.py shadowmount
python3 ps5.py tailscale
```

The last two are optional. Each is sent once per boot.

### `boot` on a Mac with chiaki-ng (automatic retries)

1. Open chiaki-ng and start the stream to the console. Leave the stream window visible, not in full screen.
2. Run `python3 ps5.py boot`. It asks for the Mac password once (the page server needs ports 53 and 443).
3. When it says it is ready, open User's Guide on the console once: Settings > Guide & Tips, Health & Safety, and Other Information > User's Guide.
4. After each miss the tool closes and reopens User's Guide by itself, by pressing Backspace (Circle) and Return (Cross) in the chiaki-ng window. These are chiaki-ng's default keyboard keys. Do not use the keyboard for something else meanwhile.
5. After the jailbreak it sends kstuff, waits for it, then sends nexHEN.

If the exploit reports a stuck state (`errno 35`), the tool stops and asks for a normal power cycle from the PS menu. Reopening the guide does not clear that state.

### `boot` on Windows, Linux, or a Mac without chiaki-ng (manual retries)

Use two terminal windows.

1. Window 1: `python3 ps5.py exploit`. On macOS and Linux it runs under `sudo`; on Windows open the terminal as Administrator.
2. On the console open User's Guide. An attempt starts by itself. After a miss, close the guide (Circle) and open it again.
3. Window 2: `python3 ps5.py boot` (on a Mac add `--manual`). It waits up to 30 minutes for the console's payload loader, then sends kstuff and nexHEN.
4. When it is done, stop window 1 with Ctrl-C.

### Rules that kept this console healthy

- One kstuff per boot, and nexHEN is never sent twice in the same boot. Do not use "Update nexHEN" in its menu.
- Always turn the console off from the menu. No Rest Mode and no pulling the plug while nexHEN is loaded.
- `ps5.py exploit` starts the Kraken host with `--no-auto-hen`. The HEN bundled with Kraken is a different one (AniketosHEN); its own project reports a console left in Safe Mode after a power cycle. This toolkit loads nexHEN and never the bundled one.
- Do not send the official `tailscale-0.7.6.elf` or the official PS5SX2 helper to a 14.00 console. They were built with an older payload SDK that does not know 14.00 and exit without a word. The rebuilt files in this repository replace them.
- If the console misbehaves: restart it; then Safe Mode > Clear Cache and Rebuild Database. Do not update the system software over the internet. The last step is reinstalling the same 14.00 from a USB file.

### What stays on the console

- kstuff (this branch) changes the console's application database when it loads: it sets `appDrmType` from 1 to 5 for installed titles and adds triggers that do the same for new ones.
- nexHEN keeps its settings in `/data/nexHEN/`, Tailscale in `/data/tailscale/`, ShadowMountPlus in `/data/shadowmount/`.
- Emulators and their tiles live under `/data/homebrew/`, PS5SX2's data under `/data/PCSX2/`.

## Tailscale

`python3 ps5.py tailscale` sends a rebuild of [ps5-tailscale](https://github.com/holdmysocks/ps5-tailscale) 0.7.6 that knows 14.00. Its status page answers on port 8090 of the console; log in there, set a password for the page, and keep the tailnet to your own devices. While Tailscale is on, every open service on the console is reachable from your tailnet, including the file server (2121, no password) and ShadowMountPlus (10101, no password).

For Remote Play from outside, use the console's tailnet address in chiaki-ng.

## Emulators

Load ShadowMountPlus first (`ps5.py shadowmount`). It watches `/data/homebrew` and puts each folder there on the home screen.

### PS2: PS5SX2

```
python3 ps5.py fetch ps2
python3 ps5.py ps2-install
python3 ps5.py ps2-files --bios /path/to/your-bios.bin --game /path/to/your-game.iso
```

- `ps2-install` copies PS5SX2 2.62 with a helper that was rebuilt for 14.00. It leaves out the installer payload and sets switches that turn off the disc-drive extras, the update check and log upload.
- The BIOS file and the games are your own: a dump of your PS2 and of discs you own. `.iso`, `.chd`, `.cso` and `.zso` are accepted.
- Home-screen game tiles are off after this install. `python3 ps5.py ps2-tiles on` switches them on. The helper reads that switch only when it starts, so turn the console fully off, boot again, and open PS5SX2. Then: a game's options > Game options > Home screen tile.

### PS3: Kong3

```
python3 ps5.py fetch ps3
python3 ps5.py kong3-install --pup /path/to/PS3UPDAT.PUP
python3 ps5.py kong3-game --game "/path/to/the folder that holds PS3_GAME"
```

- `PS3UPDAT.PUP` is Sony's PS3 system software file. Kong3 installs it at its first start.
- The first start of a game compiles it. For one game on the test console the log shows about 20 minutes before the first frame.

### A home-screen tile for one PS3 game (experimental)

```
python3 ps5.py kong3-tile --game "/path/to/the folder that holds PS3_GAME" --pup /path/to/PS3UPDAT.PUP
python3 ps5.py kong3-tile --console-game "Folder name in Kong3's games folder"
python3 ps5.py kong3-tile --list
```

Kong3 has no tile feature of its own, but the released app starts a game directly when its folder holds a text file with the game's path. So each tile is a full copy of Kong3 under its own title ID (`PPSA99600` and up) with that file, the game, its name and its picture. Costs: every tile carries its own emulator copy, PS3 system software, saves and settings, and compiles the game again. `--console-game` moves a game that is already in Kong3's own folder. The picture is taken from the game on macOS; elsewhere the tile keeps Kong3's picture. There is no remove command yet, and this has not been run on a console.

## What is in this repository

- `ps5.py`: the launcher.
- `tools/`: the scripts it starts, three rebuilt payload files, and the checksums of the files it downloads.
- `tests/`: checks that run without a console.
- [UPSTREAM.md](UPSTREAM.md): every project this builds on, the exact versions, what was changed, and how the rebuilt files were made.

Files that `fetch` downloads are not stored in the repository, and neither is `config.json`. The console's log that `boot` saves under `tools/kstuff14-up/logs/` can hold details of your console and account: keep it to yourself.

## Checks without a console

```
python3 tests/run_all.py
python3 tests/run_all.py --all
```

The first runs the quick checks; `--all` adds the 92 checks of the boot script, which take several minutes. They use stand-in servers on `127.0.0.1` and made-up files. The checks of the copy scripts need the emulator files from `fetch`.

## Credits and licence

All the real work is in the projects this toolkit drives: [PS5-Kraken-Jailbreak](https://github.com/MotoSquid/PS5-Kraken-Jailbreak), [kstuff-ng](https://github.com/EchoStretch/kstuff-ng) with the 14.00 work of [mja00](https://github.com/mja00/kstuff-ng/tree/feat/14.00-no-tf) and [ng643](https://github.com/ng643/kstuff-ng/tree/pr/no-tf-mprotect), [nexHEN](https://github.com/ItsJokerZz/nexHEN), [ps5-payload-sdk](https://github.com/ps5-payload-dev/sdk), [ps5-tailscale](https://github.com/holdmysocks/ps5-tailscale), [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus), [PS5SX2](https://github.com/Swordpdf/PS5SX2), [Kong3](https://github.com/KongaTime/Kong3) and [chiaki-ng](https://github.com/chiaki-ng/chiaki-ng). Thank you to their authors.

This repository is licensed under the GNU General Public License v3.0; see [LICENSE](LICENSE). The scripts were written with the help of an AI assistant.
