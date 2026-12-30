# Longevity Vaccine

**Alpha Centauri, made for modern PCs. Get it at [longevitymods.com](https://longevitymods.com/).**

Longevity Vaccine is a free mod for *Sid Meier's Alpha Centauri: Alien Crossfire*.

- **The interface scales to your screen, up to 4K.** Every menu, popup and line of text fits your resolution and keeps the original look.
- **Fixes the Windows 11 new-game freeze** and other crashes.
- **Fullscreen, borderless or windowed.** Switch from the in-game preferences tab.
- **Movies play inside the game.** Optional HD cinematics upscaled by Z2k Retro ([YouTube](https://www.youtube.com/@Z2KRetroGaming), [YouTube](https://www.youtube.com/@Z2kRetroVideo)).
- **Optional HD leader portraits** by Turovetsky ([YouTube](https://www.youtube.com/@Turovetsky), [X](https://x.com/turovetsky)), or drop in your own portrait images.
- **Smooth map scrolling** at high resolutions.
- **Fixes gameplay bugs.** The AI can no longer see cloaked units, etc.
- **Modern-style mouse controls** (optional)
- **Self-updater** (optional)
- **Multiplayer supported**

See the [full changelog](work/CHANGELOG.md).

## Install

You need *Sid Meier's Alpha Centauri Planetary Pack* from GOG, on Windows 7+.

1. Download the zip from [longevitymods.com](https://longevitymods.com/) or the [latest release](../../releases/latest).
2. Extract the whole zip.
3. Run `INSTALL.bat`.
4. Play with `terranx_PRACX.exe` or the "SMACX Longevity" shortcut. The GOG Galaxy shortcut does NOT work.

**Thinker Mod 5.6.2** is supported. Install into your Thinker folder and start `thinker.exe` as usual; the installer sets that folder up for you. It keeps your original `terranx.exe` and puts it back when you uninstall. No Thinker yet? Longevity's installer offers to install the right version for you, or you can get it from Thinker's own releases.

The installer can also install Thinker Mod 5.6.2 for you, update an older Thinker to it, or put back missing Thinker files. Your previous Thinker is kept in `LongevityMods\backups`, and files you changed are left alone. When you uninstall, it asks whether to remove the Thinker Mod it installed too.

The HD cinematics and HD portraits are optional: tick them in the installer's list. Uninstalling removes them.

Other mods and the base game without Alien Crossfire are not supported.

**To uninstall**, double-click `UNINSTALL.bat` in the download (in 1.0.0, run `INSTALL.bat --uninstall` from a command prompt).

## Report a bug

[Open an issue](../../issues). Say what you were doing, your resolution, and whether you use Thinker. Attach `uimod.log` from the game folder. For install or update problems, also attach the `LongevityMods\logs` folder.

---

## For developers

This is the source the mod is built from. Each `v<version>` tag points at the exact source of that release. `SOURCE-MANIFEST.json` lists every file with its SHA-256.

### Layout

| Path | What |
|------|------|
| `src/uimod/` | The in-game DLL in C++: rendering hooks, display modes, movie player, update checker, preferences. |
| `work/patches/patches.yaml` | The binary patches to `terranx.exe`, grouped by screen or feature. |
| `work/scripts/` | The patcher, the installer, the thunk assemblers, the scaling laws, packaging and reverse-engineering tools. |
| `work/tests/` | The regression suite. |
| `work/symbols/terranx.h` | The symbol map of the game binary. |
| `work/video-upscale/` | The pipeline that made the 1.0.0 HD Cinematics (the current pack is Z2k Retro's). |
| `work/scripts/PROBES.md` | Which Frida scripts only observe and which write to the game. Read the writers. Don't run them. |
| `docs/skills/` | How the scaling work is done. |
| `docs/notes/` | Engineering notes and history. A `[[name]]` link means `docs/notes/name.md` (an underscore reads as a hyphen), except the skill names, which are `docs/skills/`. Start at `docs/notes/README.md`. |
| `work/CHANGELOG.md` | The player changelog. |

### Scaling rules

Every scaled value is `vanilla × g/16`. `g` is the runtime scale from the screen size, and 16 is native 1024×768.

1. Every change must look right and not crash at any resolution. At `g <= 16` the game behaves exactly like vanilla.
2. Scale uniformly. Never stretch the 4:3 layout on one axis. The only exception is a sprite drawn over a background the game already stretches.
3. Measure vanilla values from the unpatched game. Never eyeball them.
4. `work/scripts/scaling_laws.py` is the source of truth. Hooks and thunks are ports of it, and a test fails if they disagree.
5. Regenerate dither and scanlines at device density. Never resample them.
6. Measure the engine. Don't model it.
7. Never hardcode the game path or exe name. `work/scripts/config.py` resolves both.

### Build and test

- Some launchers, Frida probes and the Ghidra-side analysis scripts (the `work/scripts/*.py` that set `PROJECT_LOCATION`, plus a few assembler output paths) still hardcode the maintainer's checkout folder `D:\SmacxUi`. Edit the constant at the top of the file to point at yours. The patcher, the installer, the DLL build and the test suite do not depend on it.
- Install 64-bit Python 3.12 as a full install at `tools/python`, not a venv. Then run `pip install capstone keystone-engine unicorn pefile pyyaml pillow numpy scipy pytest pytest-xdist cryptography frida-tools pyghidra==3.1.0`. The pyghidra version must match Ghidra's. The tests and the pre-commit hook run under `py` (the Python launcher), so install the same packages into that Python too, or run them with `tools\python\python.exe -m pytest`.
- Copy `work/game-path.txt.example` to `work/game-path.txt` and point it at a PRACX GOG install. The patcher expects MD5 `2d0b1438` and keeps a `.bak`. If the PRACX executable there is not named `terranx.exe`, put its name in `work/game-exe.txt` (or set `SMACX_EXE_NAME`); without it the tests look for `terranx.exe.bak`: where that is missing, the tests that need it skip; where it is another build's backup, they fail.
- Optional: Ghidra 12.1 at `tools/ghidra_12.1_PUBLIC` and JDK 21 at `tools/jdk-21.0.11+10` for decompiling.
- Optional: Node.js for the JavaScript scaling tests, and PowerShell 7 for `work/run-<WxH>.bat`.
- Once per clone, run `git config core.hooksPath .githooks`.

Build the DLL with `src/uimod/build.bat Release`. It expects Visual Studio 2022 Community, Win32. For another edition, edit `build.bat` and `tools/run-build-ffmpeg-slim.bat`, and set `VCVARS32` for the C++ test harness.

The DLL links a slim ffmpeg that is already in the repository, in `src/uimod/third_party/ffmpeg`: the five DLLs, the headers and the import libraries. `work/tests/test_ffmpeg_vendored.py` pins the DLLs by hash. To rebuild it yourself:

1. Put the FFmpeg 8.1 source (https://ffmpeg.org/releases/ffmpeg-8.1.tar.xz) at `tools/ffmpeg-8.1` and MSYS2 at `tools/msys64`. Put `nasm` on PATH.
2. Run `tools/run-build-ffmpeg-slim.bat`. It writes `tools/ffmpeg-slim`.
3. Copy `include` to `src/uimod/third_party/ffmpeg/include`. Copy `lib/*` and `bin/*.lib` to `src/uimod/third_party/ffmpeg/lib`. Copy the five DLLs in `bin` to `src/uimod/third_party/ffmpeg/bin`, and update the hashes in `test_ffmpeg_vendored.py`.

Run the tests:

```
cd work\tests
py -m pytest -q              # whole suite, in parallel: work/tests/xdist_sched.py picks the worker count (-n N overrides it)
py -m pytest -k scaling -q   # scaling-law sweep only
```

A run that starts more than one worker first takes one lock for the whole machine, a file under `%ProgramData%\SmacxUi` (the temp folder if that can't be opened), so only one parallel run, `src/uimod/build.bat` or release gate of this repository uses the CPU at a time, at most 8 workers, from any checkout. A second run prints `[run lock]` lines naming the holder every minute while it waits, and gives up after 90 minutes. A serial run (`-n 0`, or a light targeted run) takes no lock and never waits; `py work\scripts\run_lock.py status` says who holds it.

The tests never launch the game or change a real install: they read the game's `.bak` and art files, read-only. A test whose input is not here (the game install, `refs/`) skips. `LONGEVITY_REQUIRE_E2E=1` turns the skips of the shared guards (`need_local` in `conftest.py`, and `work/tests/local_inputs.py`) into failures; a few modules still skip on their own. The installer's Thinker tests also need `LONGEVITY_REFS` set to your `refs` folder (see below).

### Build the installer

```
py work\scripts\trace_imports.py
py work\scripts\build_runtime.py --verify
py work\scripts\fetch_python38.py           # Windows 7 and 8 interpreter; needs the Windows SDK's UCRT redistributable folder (Windows Kits\10\Redist\10.0.*\ucrt), see THIRD_PARTY.md
py work\scripts\release.py --out dist\release
```

`release.py` runs a short test gate, then writes the installer zip and its `manifest.json` to `dist\release\<version>`. Extract the zip and run its `INSTALL.bat` to install your build (on a copy of the game, not your main install). The installer's end-to-end tests skip until `work/build/runtime` exists.

The manifest is left unsigned. An installer accepts only manifests signed by the key in `work/scripts/manifest.py`, so players' installs trust the project key alone, and `release.py --sign-key` refuses any other key. That manifest could not update an install anyway: it offers the version you just installed, and its download links point at this repository's GitHub releases.

To try a real self-update, install your build on a copy of the game with update checks on, then run:

```
py work\scripts\dev_test_manifest.py base-real
```

It needs `work/build/runtime` and a built `uimod.dll`. It packs this checkout as version 9.9.9 into `work\build\lvtest\base-real`, writes a manifest that offers that archive at a `file:` link, and signs it with the test key, `bytes(range(32))`. It then prints how to start the game with `LONGEVITY_TRUST_KEY` set to the test key's public half and `--lv-manifest` pointing at the manifest. The game offers the update, and "Quit and update" downloads, checks and installs it. `test_the_base_real_dev_scenario_really_self_updates` in `work/tests/test_install_e2e.py` runs the same update through the installed updater (`LongevityMods\updater\scripts\run-install.bat --update --manifest <manifest>`). Afterwards, run your build's `INSTALL.bat` again to go back to the real version. The script's other scenarios (`base`, `pack`, `both` and the rest in its header) show the prompt each is named for (or none) and install nothing.

`LONGEVITY_TRUST_KEY` counts only for a manifest read from a local file. A manifest from the update service is always checked against the project key. To sign with a key of your own, make one with `py work\scripts\sign_manifest.py --keygen <a path outside the checkout>`, sign with `--key <that path> --manifest <manifest.json>`, and set `LONGEVITY_TRUST_KEY` to the public key it prints. Ignore `--keygen`'s advice to put that key in `PUBLIC_KEY_HEX`: a build that carries it trusts your key and no longer the project's.

### What the installer changes

It writes to the game folder: the patched exe with a `.bak`, `uimod.dll`, the ffmpeg DLLs and a `LongevityMods` folder. It also copies PRACX's missing icon art into the game's `Icons.pcx` (keeping `Icons.pcx.longevity.bak`), adds the mod's notes to two Datalinks text files (`helpx.txt`, `conceptsx.txt`; uninstalling takes them out again), and under Wine or Proton moves GOG's DDrawCompat `ddraw.dll` aside to `ddraw.dll.longevity.bak`. If you ask it to install, update or repair Thinker Mod, it downloads the pinned release from the author's GitHub, checks every file's hash, and keeps the Thinker files it replaces in `LongevityMods\backups`. It adds a desktop shortcut if you say yes. If the game folder isn't writable, it caches downloads in `%LOCALAPPDATA%\LongevityVaccine`. Every download is HTTPS and checked against a signed manifest. The DLL's only network traffic is the multiplayer home-network fix (`src/uimod/src/lanjoin.cpp`): during TCP/IP multiplayer it asks your router over UPnP on the local network and test-connects to the other PC. Single player never loads Winsock, and `DirectPlayLanFix=0` under `[UIMod]` turns the fix off.

### Not in this repo

- Release publishing tools. `release.py` and `sign_manifest.py` are here. No key is. The operator half is private: `release_all.py`, `publish.py`, `publish_source.py`, `dev_candidate.py`, `sync_notes.py`, `notes_public_edits.py`, their launchers (`run-release.bat`, `run-publish.bat`, `run-publish-source.bat`) and their tests (`test_release_all.py`, `test_publish.py`, `test_publish_source.py`, `test_dev_candidate.py`, `test_split_pack_publish.py`, `test_sync_notes.py`). Code here that names them says what they do.
- Most analysis scratch and game disassembly dumps. Tests that need them skip.
- The maintainer's working files: the project rules (`CLAUDE.md`), the work log (`ACTION_ITEMS.md`), check lists and briefs under `work/briefs` (such as `IN-GAME-CHECKS-5.6.md`), and the Thinker re-pin's audit log and hook-conversion study (`work/thinker-repin/AUDIT-LOG.md`, `HOOK-CONVERSION.md`). Comments that cite them by name point at private files.
- Reference screenshots of the unpatched game (`refs/pristine/`): capture your own at the resolution you measure. Tests that read them skip.
- Thinker and PRACX source under `refs/`: clone Thinker to `refs/thinker` and check out the pinned tag (`git -C refs/thinker checkout v5.6.2`; keep the tags, `work/scripts/gen_thinker_data.py` reads them), and PRACX to `refs/pracx`. Some Thinker tests also read the extracted official releases (5.5, 5.6, 5.6.1 and 5.6.2, from its GitHub releases) at `refs/thinker-release/v5.5`, `v5.6`, `v5.6.1` and `v5.6.2`, and the re-pin tests read each release's source at `refs/thinker-pr/_v55/src`, `_v56/src`, `_v561/src` and `_v562/src` (a checkout of the matching tag). The installer's Thinker tests run only with `LONGEVITY_REFS` set to that `refs` folder, which also holds the pinned zip as `thinker-release/thinker-5.6.2.zip`. Tests that need any of these skip without them; a Thinker tree that is there but is not the pinned release's source fails the run.
- The HD portrait images (Turovetsky's pack; its terms are in `THIRD_PARTY.md`). The pipeline that packs them is here.
- The HD cinematics (Z2k Retro's pack; its terms are in `THIRD_PARTY.md`). `work/scripts/hash_hd_pack.py` and `release.py` check and pack them.
- The private working notes that `docs/notes/README.md` describes as withheld; the engineering notes are all here.

### Contributing

Issues and pull requests are welcome. Releases are built from a private tree, so a merged change reaches players in the next release. Please follow the scaling rules.

## Licence

Copyright (C) 2026 Longevity Mods. Free software under the GNU GPL, version 3 or later, with no warranty. See `LICENSE`. Third-party components are listed in `THIRD_PARTY.md`.

Longevity Vaccine is not affiliated with Firaxis Games, 2K, Take-Two Interactive, Electronic Arts or GOG. You need a copy of the game. Thanks to the PRACX and Thinker projects.
