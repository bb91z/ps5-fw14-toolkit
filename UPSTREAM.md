# What this toolkit is built on

Every payload this toolkit sends to a console comes from one of the projects below. This file says which exact version is used, where it comes from, and what was changed.

## Downloaded by `ps5.py fetch`, unchanged

`fetch` takes each file from its own project and refuses it unless its checksum is the one written here.

| Project | Version | Licence | File | sha256 |
|---|---|---|---|---|
| [MotoSquid/PS5-Kraken-Jailbreak](https://github.com/MotoSquid/PS5-Kraken-Jailbreak) | commit `71c59773905e209908323aa860603ddaeb72dee0` | MIT | the repository archive; all 49 files are checked one by one against `tools/pins/kraken-71c5977.sha256` | per file |
| [ItsJokerZz/nexHEN](https://github.com/ItsJokerZz/nexHEN) | v1.10 | GPL-3.0 | `nexHEN-PS5.elf` | `7ca88ac3bb30e45476188df820c33b652bb245baf06f8c910ea5a714c26e131b` |
| [drakmor/ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus) | 1.7beta13 | GPL-3.0 | `ShadowMountPlus_1.7beta13.zip` | `14091b0d8b5cf50b25fe150f6f2735636f769dd9d2513408829121692fa9a14c` |
| [Swordpdf/PS5SX2](https://github.com/Swordpdf/PS5SX2) | 2.62 (tag `vk-285-355`) | GPL-3.0 | `PS5SX2-vk-285-355.zip` | `ebd1eec529c7ea2fe846c880e7f2edcd189efc22d8b1318f226a4cc047d8eab5` |
| [KongaTime/Kong3](https://github.com/KongaTime/Kong3) | 1.0.0-beta3 | see its `licenses` folder | `PS5_RPCS3Title-v1.0.0-beta3.zip` | `8081b9128ca24760ba16be315476f5e9300f26a765f063f2b7ff5335f07cb2a4` |

From the Kraken host only the page server is used, started with `--auto-jailbreak --no-auto-hen`. The HEN and the kstuff that it bundles are never sent.

## Made from an official file on your computer

**`tools/emu14/shadowmountplus-1.7beta13-kit14.elf`** (sha256 `80d44beb6cd5b4d9082a9aa5c62e594091d8a029b3082936025e338843f5f0bd`). `fetch` makes it with `tools/emu14/make_retail14_patch.py` from the official `shadowmountplus.elf` (sha256 `726728b27aa1954e6bc1bf5a7559da0c5c7981abc890cb517c219700ceab37cb`). One byte changes, at file offset `0x244AC4`: the kit field of the payload's own "14.00" row goes from 0 (Retail) to 2 (TestKit).

Why: on a console jailbroken this way, the system's "is this a TestKit" check answers yes. ShadowMountPlus 1.7beta13 has a 14.00 row for Retail only, finds no row for "TestKit 14.00" and installs no hooks (`no offsets for kit=TestKit firmware=0x14000039`). The addresses of the retail row are the right ones; the change only makes the payload use them. The same change as source code is proposed upstream in [ShadowMountPlus pull request 263](https://github.com/drakmor/ShadowMountPlus/pull/263). When a release contains it, this step is no longer needed.

## Rebuilt here and stored in this repository

These three files do not exist in any upstream release. Each is built from unchanged upstream source; only the toolchain differs. The source of each is the upstream repository at the version named.

| File | sha256 | Built from |
|---|---|---|
| `tools/kstuff14-up/payloads/kstuff-ng643-8aadb4e-5b9f4e43.elf` | `5b9f4e4398534f062c82df79cc2364dd8814c112d5f95fe347f1c174d876ec99` | [kstuff-ng](https://github.com/EchoStretch/kstuff-ng) (GPL-3.0): the branch [`mja00/kstuff-ng` `feat/14.00-no-tf`](https://github.com/mja00/kstuff-ng/tree/feat/14.00-no-tf) at commit `8823d23`, plus commit `8aadb4e` of [`ng643/kstuff-ng` `pr/no-tf-mprotect`](https://github.com/ng643/kstuff-ng/tree/pr/no-tf-mprotect). No changes of our own. |
| `tools/tailscale14/tailscale-0.7.6-fw14.elf` | `4a54576c9817edd4ce57de4995c59a959da4a8258474b41ffe9b3e516306b97d` | [holdmysocks/ps5-tailscale](https://github.com/holdmysocks/ps5-tailscale) v0.7.6 (GPL-3.0), same code, built with [ps5-payload-sdk](https://github.com/ps5-payload-dev/sdk) v0.50 and Go 1.27.1 carrying the project's own Go patch. Built without the home-screen icon. |
| `tools/emu14-build/ps5sx2/out/PS5SXHelper-no-data-mount-fw14.elf` | `d44eb36388d1ccf2fc512b35858934aa15f5f38559b4f0fe592fc3325873b138` | The helper of [Swordpdf/PS5SX2](https://github.com/Swordpdf/PS5SX2) 2.62 (commit `6ca7271`, GPL-3.0), target "no data mount", same code, built with ps5-payload-sdk v0.50. |

Why they had to be rebuilt: a payload built with ps5-payload-sdk older than v0.45 has no entry for firmware 14.00 in its table of kernel addresses and exits without a word on a 14.00 console. The official `tailscale-0.7.6.elf` and the official PS5SX2 helper were built with older versions of the SDK.

## The scripts

Everything under `tools/` that ends in `.py`, `ps5.py` and `tests/` were written for this toolkit.

- `tools/kstuff14-up/run_kstuff.py`: the boot command. It starts the retry tool, waits for the jailbreak, sends kstuff, waits until kstuff says it is ready, sends nexHEN, and saves the console's log. It refuses to send a file whose checksum is not the one in `run_kstuff-ng643-nexhen.json`.
- `tools/mac-auto-retry/`: the macOS retry tool. It runs the Kraken page server, reads its log, and after a clean miss closes and reopens User's Guide by key presses in the chiaki-ng window. It sends nothing to the console itself.
- `tools/tailscale14/send_tailscale.py`, `tools/emu14/send_shadowmount.py`: send one payload once and watch for its answer.
- `tools/emu14/copy_*.py`, `ps5sx2_tiles.py`, `make_kong3_tile.py`: file copies over nexHEN's FTP server. They never delete, and they skip files that are already there.

## Not here, on purpose

No games, no PS2 BIOS, no PS3 system software file, no keys, no Sony firmware, and no pointers to any of them.
