# Re-pinning uimod.dll to a new Thinker Mod release

uimod.dll patches inside thinker.dll at places that are image offsets of ONE official build, each byte-checked when
the game starts. The pinned build's table holds everything the C++ needs to know about that build: 127 keys for
5.6.2 (offsets, lists of call sites, the bytes a check expects, detour lengths, the instruction a stub replays and
the frame operands it reads). `work\scripts\thinker_resolve.py` finds all of them again in a new official build,
offline, so a re-pin becomes one run plus a review.

The pin model at run time does not change. uimod.dll still accepts only the exact pinned build (PE stamp +
SizeOfImage) and keeps its byte checks at every site. The resolver only produces and checks the table that gets
pinned; nothing is resolved at run time.

The pinned build's table IS uimod.dll's source of thinker.dll offsets (owner 2026-11-28, after the 5.6 merge):
`work\scripts\thinker_pin_header.py` turns `thinker_sites_v<X.Y>.json` into `src\uimod\src\thinker_pin.h`, and
`thinkeraivis.cpp`, `thinkertext.cpp` and `thinkerport.cpp` read every offset, byte check, detour length and witness
from it (namespaces `aivis`, `text` and, from 5.6.2, `ports`). They hold no thinker.dll offset of their own, and
`work\tests\test_thinker_pin_header.py` fails if one comes back. What the header does not carry is code: the frame
operands a naked stub reads and the instructions it replays are the stub's own asm, held equal to the table by that
test.

## Files here, and the tools

| file | what |
|---|---|
| `thinker_sites_v5.5.json` / `.md` | the table and review report for the official 5.5 (MD5 `5af21362`) |
| `thinker_sites_v5.6.json` / `.md` | the same for the official 5.6 (MD5 `b9f70fa7`), with the changes in kind from 5.5 |
| `thinker_sites_v5.6.1.json` / `.md` | the same for the official 5.6.1 (MD5 `a002cc7c`), with the changes in kind from 5.6 |
| `thinker_sites_v5.6.2.json` / `.md` | the same for the official 5.6.2 (MD5 `6c3ef390`), the current pin, with the changes in kind from 5.6.1 |
| `HOOK-CONVERSION.md` | which mid-function sites could become entry hooks or run-time lookups, ranked by how much re-pin risk each removes (not in the public source) |
| `AUDIT-LOG.md` | the nine antagonistic audit rounds, every finding and what became of it (not in the public source) |

A table file holds `build` (the DLL's identity and the rulings applied), `table` (what gets pinned), `stood_down`
and, apart from those, `game_files_read`: which files of the game folder the run read, with their MD5s. It is `[]`
on every build pinned so far (see "What a re-pin reads"). A run filtered to some groups (`resolve(groups=...)`, which
the tests use) is no table: `write`, `report_md` and `table_doc` all refuse it.

| tool | what it writes | check without writing |
|---|---|---|
| `work\scripts\thinker_resolve.py` | `thinker_sites_v<X.Y>.json` / `.md` into `--out` | point `--out` at another folder and compare |
| `work\scripts\thinker_source_pin.py` | nothing: it holds `TAG` / `COMMIT` / `DIGEST` of Thinker's source, and `RELEASES`, a digest per release copy the resolver reads | run it with no argument (the clone), or with a copy's `src` folder |
| `work\scripts\thinker_pin_header.py --write` | `src\uimod\src\thinker_pin.h`, from the pinned version's table | run it without `--write` |
| `work\scripts\gen_thinker_sites.py` | `src\uimod\src\thinker_sites.h`, the run-time patch table uimod applies to the exe under Thinker | `--check` |
| `work\scripts\thinker_pin_truth.py --write` | `work\tests\thinker_pin_truth.json`, the fixture (each build's table parsed from uimod's sources at the commit `REFS` names) | `--show vX.Y` prints one build's |
| `work\tests\thinker_pin_trace.py --write` | `work\tests\thinker_pin_trace_v<X.Y>.txt`, the golden trace (what uimod's Thinker half does to the official DLL, recorded from the fixture's ref) | run it without `--write`: it prints the trace |

The 5.5 and 5.6 tables reproduce the hand-found tables exactly (`work\tests\thinker_pin_truth.json`, parsed from
uimod.dll's sources at the two commits `REFS` in `work\scripts\thinker_pin_truth.py` names, from the private history).
`work\tests\test_thinker_resolve.py` holds that. 5.6.1 is the first pin made from the resolver's table, 5.6.2 the
second: there is no hand-found table to compare such a pin with, so its values were checked against the disassembly
before its fixture entry was added (step 6), and its tests measure the DLL directly (`test_thinker_aivis_sites.py`,
`test_artillery_101.py`, `test_thinker_route_exec.py`, `test_thinker_port_exec.py`).

## A re-pin, step by step

The commands below are written for cmd or PowerShell, from the repo's root. Git Bash drops the backslashes of an
unquoted path: write `/` there.

1. Put the new official release beside the others, and its source at the same tag in TWO places (the second and
   third lines below):
   - `refs\thinker-release\vX.Y\thinker.dll` (the whole release zip unpacked there);
   - the tree the resolver and its tests read, a copy of the tag's `src` folder: `refs\thinker-pr\_vXY\src`
     (`BUILDS` in `work\tests\test_thinker_resolve.py` names it; add the new build there and to `PREV`). It is pinned
     like the clone: `RELEASES` in `thinker_source_pin.py` (step 5). For a release that is not listed yet the resolver
     says that it takes the source as it is; a listed one whose files differ is refused;
   - the clone `refs\thinker`, moved to the tag. The conflict checker (`thinker_overlap.py`), `gen_thinker_sites.py`
     and the site tests of uimod's hooks read THIS tree, and the tests refuse it when it is not the pinned one:

     ```
     git -C refs\thinker fetch --tags
     git -C refs\thinker checkout vX.Y
     ```

     From here until step 5 moves the source pin, EVERY test run ends with "THIS RUN FAILS: Thinker's source is not
     the pinned one" and exit code 1, whatever it ran, and so does the pre-commit hook: the check is made once per run
     on the clone and on each release copy that is there AND listed in `RELEASES` (`thinker_source_pin.py`). The new
     release's copy is not listed until step 5, so until then nothing checks it: it is whatever was unpacked there.

     The check runs when pytest loads `work\tests\conftest.py` before the session starts: run the tests from
     `work\tests`, or name `work\tests` (or a file in it) from the root. A bare `py -m pytest` from the root finds that
     conftest only while collecting; pytest then refuses its plugins and the run stops at collection with exit code 2,
     having run nothing (`test_a_run_from_the_repo_root_gets_the_check_or_runs_nothing`).
2. Run the resolver, comparing with the current pin:

   ```
   py work\scripts\thinker_resolve.py --dll refs\thinker-release\vX.Y\thinker.dll --src refs\thinker-pr\_vXY\src --rulings v5.6.2 --prev work\thinker-repin\thinker_sites_v5.6.2.json --out work\thinker-repin
   ```

   Exit code 0 writes `thinker_sites_vX.Y.json` and `.md` (X.Y is the source's MOD_VERSION, which every
   "Thinker Mod v..." string in the DLL must match). Any failure writes only the `.md`, with one line per site that
   failed and why. This build's old table is removed BEFORE the run, so a failure or a crash never leaves one behind,
   and a table that belongs to another DLL (another MD5) is never overwritten: the run refuses instead.

   `--rulings` is required for a build that is not already pinned: it names whose stand-downs the new build inherits.
   Every inherited stand-down is marked INHERITED in the report, for the owner to confirm. A pinned build picks its
   own rulings by MD5.
3. Read the `.md`, top first:
   - **Failures**: a site whose anchor is gone, no longer unique, or whose second check no longer holds. Someone reads
     the disassembly and the source; nothing is guessed. Fix the recipe (or the C++), never the table.
   - **Game files read**: `none`, the files and MD5s the run measured on, or `REFUSED` with what was looked at and
     what is accepted (see "What a re-pin reads").
   - **Changes in kind from the previous pin**: a key on one build only, a detour length, a stub's frame operand, a
     witness that is now different bytes. Each one means the C++ (a naked stub, a detour length, a check) changes too,
     not just an offset. One more kind is a change to READ, whatever the census says: the release source of Thinker's
     Path_find, Path_move and Path_zoc_path, of the MAP members their occupancy tests are spelled with (veh_who,
     anything_at, veh_owner) or of the bits they test, since the previous pin (`aivis.route` source: ...; the run also
     prints it as READ BEFORE PINNING). The census counts the occupancy tests; it does not read what each one means,
     and it is not extended further (the stopping rule, 2026-12-21). The same holds for the counter-battery guard of
     fixes 2 and 3 (`aivis.fix2 / aivis.fix3` source: ...): action_destroy, allow_defend_arty, stack_fix, veh_skip,
     at_war, veh_wake, veh_top, mod_battle_fight, mod_battle_fight_2 up to its attacker reveal, and path.h's scan
     tables -- their hooks rely on what that code means, which no check reads.
   - **Sites**: per site, the anchor, the second check and the bytes found.

   Then read the release's own source diff for every function uimod hooks, whatever the report says:

   ```
   git -C refs\thinker diff v5.6.2 vX.Y -- src
   ```

   The resolver compares what it was taught to measure; a site can resolve with every check passing while the code
   AROUND it means something else now. 5.6.1 is the example: its counter-battery call in action_destroy resolved
   cleanly, but the function no longer skipped the firer before reaching it and no longer bounded the offset it
   passes, and uimod's wrapper at that call relied on both. Both were found only by reading the diff and the
   disassembly. (The owner then stood that wrapper down for 5.6.1, 2026-12-05, "It risks future compatibility": uimod
   has nothing inside action_destroy any more.) A property the C++ relies on and no recipe measures needs a recipe,
   not just a C++ fix.
4. Groups the owner has stood down for a pinned build are listed in `RULINGS` in the resolver. Their sites are still
   searched and reported ("STOOD DOWN"), but never enter the table. A new stand-down is the owner's call; add it to
   `RULINGS` with the date and the reason. A stand-down carried over from the previous pin gets its own line in the
   new build's entry: carry it only when the Thinker code it rests on is unchanged in the new release, list every
   carried one for the owner to confirm for the new build, and record the confirmation in the entry (5.6.1: both
   confirmed 2026-12-05; 5.6.2: all five confirmed 2026-12-20). A group uimod first hooks on the new build is named
   in `GROUP_SINCE` (and, for a new namespace of the header, in `NS_SINCE` in `thinker_pin_header.py`), so the older
   builds' tables stay what they were.
5. Pin the new build. Four things move together, and the tests hold each to the others:
   - **The version.** Bump the Thinker version, tag, stamp and image size in `work\scripts\version.py` and
     `src\uimod\src\version.h` (`test_version_sync.py` holds them together).
   - **The source pin.** `TAG`, `COMMIT` and `DIGEST` in `work\scripts\thinker_source_pin.py`, and the new release's
     line in `RELEASES`: the tag is version.py's, and the others are git's, read from the clone without this repo's own
     hashing:

     ```
     git -C refs\thinker rev-list -n 1 vX.Y
     py work\scripts\thinker_source_pin.py --from-git vX.Y
     py work\scripts\thinker_source_pin.py
     ```

     The first prints the tag's commit. The second prints the digest to store (the SHA-256 of `git ls-tree`'s blob
     ids for the files in `READ`: every `src\*.cpp` and `src\*.h`, and `docs\thinker.ini`, whose defaults the
     conflict checker prints beside a gated write), and a second one for `RELEASES` (`src\*.cpp` and `src\*.h` alone:
     what the resolver reads). The third must then say `OK: the pinned source` for the clone on disk, and with the
     copy's folder as its argument `OK: the pinned copy of vX.Y`. A tool or test that starts reading another file of
     the clone adds it to `READ`, and the digest moves. With the clone on another tag every test run fails (step 1);
     a test that reads the clone also takes the shared `thinker_clone` fixture (`work\tests\conftest.py`), and then
     fails by name with the pin's message instead of reporting collisions that are not there.
   - **The guarded sources.** Each source guard of the resolver (`SOURCE_GUARDS`) records, for every pin that holds
     its group, a digest of each release-source body its hooks rely on, which the next re-pin's report compares with:
     the route guard in `ROUTE_SOURCE_PINNED` (`route_source()`: the route functions, zoc_move and zoc_sea, the MAP
     members they test and the bits; `test_the_route_source_of_every_pin_that_holds_the_route_group_is_recorded`), and
     the counter-battery guard of fixes 2 and 3 in `ARTY_SOURCE_PINNED` (`arty_source()`: action_destroy,
     allow_defend_arty, stack_fix, veh_skip, at_war, veh_wake, veh_top, mod_battle_fight_2 up to its attacker reveal,
     and path.h's scan tables; `test_the_arty_source_of_the_pin_is_recorded`). Each test fails until the new build's
     line is there. A body that changed is a change in kind: a person reads the release's diff of it (step 3).
   - **`thinker_pin.h`**, from the new table:

     ```
     py work\scripts\thinker_pin_header.py --write
     ```

     It static_asserts that it belongs to the build version.h pins, so a header and a pin of two builds do not
     compile. No offset is copied by hand. A change in kind from step 3 still means a person changes the C++: a naked
     stub whose frame operand or replayed instruction moved (test_thinker_pin_header.py fails until the stub equals
     the table), a pattern that now has a relocated byte (the generator refuses it), a site the C++ does not name yet.
   - **`thinker_sites.h`**, the patch table uimod applies to the exe AFTER Thinker has patched it. It is generated
     from `patches.yaml`, Thinker's source in the clone (where Thinker writes inside each of our spans, and what)
     and a bake of our patch set onto the clean game exe (for the bytes of the thunks it chains), so a release that
     moves one of Thinker's writes moves it:

     ```
     py work\scripts\gen_thinker_sites.py
     py work\scripts\gen_thinker_sites.py --check
     ```

     `test_thinker_sites_header.py` fails while the checked-in header is stale. A NEW collision between a Thinker
     write and one of our sites is not something a generator settles: the conflict tests fail on it, and what to do
     at that site is the owner's decision.
6. Build uimod Release and Debug, run the tests, and record the pin. The record is TWO commits, in this order,
   because the fixture and the golden trace are read out of a commit (`git show <ref>:...`) and a commit cannot name
   itself.

   ```
   src\uimod\build.bat Release
   src\uimod\build.bat Debug
   cd work\tests
   py -m pytest test_thinker_resolve.py test_thinker_route_resolve.py test_thinker_pin_header.py test_thinker_source_pin.py test_thinker_sites_header.py test_version_sync.py -q
   ```

   - **First commit**: the new table and report, `thinker_pin.h`, `thinker_sites.h`, the version files, the source
     pin, the rulings and every C++ change. The fixture and the golden have no entry for the new build yet, so at
     this commit the tests that read them (in `test_thinker_pin_header.py`, `test_thinker_pin_exec.py` and the
     fixture comparisons of `test_thinker_resolve.py`) do not pass for it; everything else must.
   - **The check.** To keep the new table's ground truth independent of the header, the build is added to the
     fixture only once its values have been checked against the disassembly by someone other than the resolver. Its
     sources parse through the header, so that fixture entry records what was reviewed rather than proving it.
   - **Second commit**: point `REFS` in `work\scripts\thinker_pin_truth.py` at the first commit (and add the DLL's
     MD5 to `BUILDS`), then regenerate the fixture and re-record the golden trace from that ref. The previous pin's
     golden file is deleted in the same commit. Then the whole suite:

     ```
     py work\scripts\thinker_pin_truth.py --write
     py work\tests\thinker_pin_trace.py --write
     cd work\tests
     py -m pytest
     ```

   A later commit that changes a table value, or what the pinned sources compare, copy or write inside thinker.dll,
   repeats the second commit: `REFS` moves to it and both files are recorded again (the same tests fail until they
   are).

   What was checked, per pin (`REFS` carries the commits):
   - 5.6.1: its values, with the three keys added last (kSpotLoc, kSiteZocReveal, kSiteRollReveal), against the
     disassembly, 2026-12-06.
   - 5.6.2: the 73 values of the first 5.6.2 pin against the disassembly, 2026-12-20; and all 33 values new with the
     joined retarget -- the route-finder group's 24 and the ports namespace's 9 -- independently disassembled by the
     review of the joined branch, 2026-12-20. No value of 5.6.2 is still owed a check.

   The 5.6.2 values are also read a second way by a test: `work\tests\thinker_plain.py` reads 60
   of the 127 from the DLL's bytes with pefile and capstone alone, sharing nothing with the resolver, and names the
   67 it does not reach and why. It is written for one build (`BUILD`), and
   `test_the_second_reading_is_of_the_pinned_build` fails on a new pin until the reading is taken over to it, or
   until that test says the new pin's values have only the resolver's.

## What a re-pin reads

A run normally reads two things: the release's `thinker.dll` and its source tree. Neither `patches.yaml` nor the
uimod sources are read, so the same DLL and source give the same table whatever state our own patch set is in (a
test watches every file a 5.6.2 run opens). The
game folder is not read either: no build pinned so far (5.5, 5.6, 5.6.1, 5.6.2) reads it, and 5.6.2 re-pins to the
identical table with an empty game folder (`test_an_official_build_resolves_without_reading_the_game_folder`,
`test_5_6_2_re_pins_to_the_same_table_with_an_empty_game_folder`). Such a run says so: `game_files_read` is `[]`
and the report's "Game files read" line says `none`.

One rule needs two files of the game folder. It is consulted only when a release installs one of its own path ports
(`PORTS` in the resolver: Path_move, Path_sensors) at SOME of that port's engine call sites and not at the others,
with the binary and `patch.cpp` agreeing about which. The resolver then has to know whether each site left out sits
in engine code that still runs. It measures that with the conflict checker's bypass pass (`thinker_overlap.py`) on
the release's source, the clean game exe and PRACX's DLL: a site counts as dead only inside an engine function the
release replaces unconditionally and that PRACX's DLL does not hold the entry of.

Where the files are looked for:

- the game folder is `SMACX_GAME_DIR`, else `work\game-path.txt`, else autodetection;
- the clean exe is `<exe name>.bak` in it, where the exe name is `SMACX_EXE_NAME`, else `work\game-exe.txt`, else
  `terranx.exe` (`py work\scripts\config.py` prints what is configured);
- PRACX's DLL is `prax.dll.bak` (the original our installer keeps), else `prax.dll`.

What is accepted is decided by the bytes, never by the name. A file that is not the clean one changes the answer and
nothing else would show it, so both are taken by MD5 only (`CLEAN_EXE_MD5` / `CLEAN_PRACX_MD5` in
`thinker_overlap.py`, held equal to `patches.yaml` by a test):

- the clean exe: `2d0b1438eb73f98519134d7a4f6bc054` (the PRACX-patched GOG exe, the base our patch set bakes onto)
  or `cc659f53cb6fa0eaaddccd0a54176647` (the un-modded GOG exe). The two differ in 39 bytes, none in `.text`, and give
  the measurement the same input (two tests hold that for the pinned build), so either is accepted and no other;
- PRACX's DLL: `89a0037b705278f6ead8526ea2dc734d`, as shipped. The `prax.dll` our installer has patched is refused.

When the rule IS consulted, a missing file or another file is a failure of the run, on the port, with no table: the
message names each file looked at with its MD5 (or that it is absent) and the accepted MD5s. The MD5s that were
used go into the table file (`game_files_read`) and the report, and the measurement's cache is keyed on them. When
the rule is not consulted, the files are not opened and their absence changes nothing.

So the day a pinned build does consult the rule, its table can be re-made only beside the accepted game files, and the
tests that resolve every pinned build again (`test_generated_files_are_current`, `test_every_site_found_and_checked`
and most of `test_thinker_resolve.py`) FAIL on a machine without them; they do not skip. The report of such a run says
`REFUSED` and names the files.

## How a site is found

Each site has one recipe in `thinker_resolve.py`. A recipe uses the most durable anchor that works, in this order:

1. **install**: the Thinker function that `patch_setup` installs at a FIXED engine address. The DLL itself holds the
   pair (`write_call` / `write_jump` immediates, or the inlined `mov byte [site], E9`). Example: order_veh is what
   Thinker jumps engine `0x5947C0` to. The ports namespace (5.6.2 on) is found this way: Thinker's own
   Console_human_turn, Console_veh_turn and MapWin_set_center are what it jumps the engine's entries `0x514050`,
   `0x513B90` and `0x46B1F0` to. One port is installed by writing an engine vtable slot instead of code, and is
   found from that store: Thinker's BaseWin_on_status is the function `patch_setup` stores into the engine's slot
   `0x66A3B8`, right after its check that the slot holds the engine's handler `0x41DAD0`.
2. **cell**: the `.data` / `.rdata` dword that holds a fixed engine address (Thinker's `Fx x = (Fx)0x5DCEA0;`), and
   the calls through it. The two slide pointers of the ports namespace are such cells, each with ONE user in the
   whole DLL, a call inside BaseWin_on_status.
3. **string / data**: a unique string ("WILLYFREE"), or a `.data` array by its default text (`label_pop_size` is
   initialised to "Pop: %d / %d / %d / %d").
4. **call graph**: callers and callees among anchored functions, told apart by the engine globals they read.
   Example: stack_search is the callee of combat_move that walks Vehs and calls both at_war and has_pact.
5. **derived**: found from a found instruction. An argument's reaching definition on the control-flow graph, a frame
   slot read from a found instruction, the instruction after a found call.

The recipes keep to two conventions, for a reviewer of a new one to hold: no whole-function byte pattern is used, and
a function prologue is never an anchor. A prologue is only a checked property: it is what uimod's entry detour copies.
(No test reads this off the recipes.)

Besides offsets, the table carries what the C++ hard-codes around each site, so a change in kind cannot pass as a
moved number: detour lengths (`aivis.len.*`, the shortest valid one; the comparison accepts any length the
resolver measured as valid), the offset of a relocated immediate inside a detour (`aivis.imm.*`), the exact
instruction each mid-function stub replays (`aivis.replay.*`) and the frame operands it reads (`aivis.Stub*T`).

Every item then passes a SECOND check of a different kind:

- a second route to the same address (four engine sites install the same mod_battle_fight_2);
- the release source naming the function Thinker installs there (`patch.cpp`);
- behaviour: at_war and has_pact are found by emulating every small Factions leaf in Unicorn against a fake table;
- data flow on every control-flow path: the register a stub forwards is not written between the witness and the call;
- a property of what was found: the arguments of a call are the constants the source passes, a cache global is
  written only by that function, an epilogue undoes the entry frame;
- a census: the binary holds as many of something as the release source spells, so nothing was missed. The
  route-finder group (`aivis.route`, 5.6.2 on) rests on one. uimod replaces the tests of "a unit stands on this
  tile" in Thinker's own Path_find and Path_move, so the resolver reads EVERY access to a tile's items (the field at
  +8 of a pointer) in both functions, fail-closed: each is a test of a constant mask (its bits are read), a load
  whose every use is followed to its masks, or an exception shown to be no tile (the function's own stack arguments,
  a row of an engine table, a pointer). Only a dword load whose every use is as the base register of a memory access
  is a pointer; a byte load never is, and neither is a value added to a table's address (`[value + table]` is the
  table indexed by it). A tile pointer moved by a constant is placed where it then points (`lea r, [tile + 4]` and a
  test at `[r + 4]` is a test of byte 8); one the census cannot place (moved by a variable, stored or passed on after
  it was moved) fails the group. Anything else fails the group too, and the number of unit-bit tests found must be
  the number the release source spells. Not seen: a pointer the function never reads at +8 itself and only moves by a
  variable, or loads back from memory other than its own frame. The reads that are no unit-bit test are listed in the report, each with
  what it is. A release that adds, removes or respells an occupancy test therefore fails
  here instead of resolving with a test left unhooked. A tile register that merely changed is no failure: it is
  flagged as a change in kind, and the stub's asm is rewritten by hand (step 5).

What the census does not see, besides the pointer above (the docstring of `_unit_bit_tests` holds the full list):
constants whose sum wraps past 2**32 are placed where the plain sum says, not where the address wraps to; a frame slot
the items value is stored in is read as a whole dword at its own place, so a read of it at another alignment has its
mask taken as if aligned; and the items value is followed with the callee liveness the final review found three ways
past (a stack argument stored through esp in an ebp frame, a slot read back through a frame address taken below it, a
callee that passes ecx on). Those three are left as limits (owner, 2026-12-21): a strict rule refuses the official
5.6.2, an existing test hidden that way leaves the count short of the source's, and a new one needs a change to the
source the stopping rule flags for a person to read (ROUTE_SOURCE: the route functions, zoc_move and zoc_sea from the
same file, the MAP members they test with, and the bits). A frame slot reached through esp is placed by its
displacement alone, with no account of esp's moves before it. In an ebp frame, a slot reached through esp is not matched with
the same slot reached through ebp. Forms whose operands do not show what
they read (string instructions, xlatb, a bit test of memory by a register, cmpxchg's destination) fail the group.

Values that are readings of a checked item (its bytes, a resume offset, an alias such as `kOrderVeh = fn.order_veh`)
inherit that item's check, and the report says so.
