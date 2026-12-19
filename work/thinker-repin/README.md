# Re-pinning uimod.dll to a new Thinker Mod release

uimod.dll patches about 60 places inside thinker.dll. Each one is an image offset of ONE official build, and each one
is byte-checked when the game starts. `work\scripts\thinker_resolve.py` finds all of them again in a new official
build, offline, so a re-pin becomes one run plus a review.

The pin model at run time does not change. uimod.dll still accepts only the exact pinned build (PE stamp +
SizeOfImage) and keeps its byte checks at every site. The resolver only produces and checks the table that gets
pinned; nothing is resolved at run time.

The pinned build's table IS uimod.dll's source of thinker.dll offsets (owner 2026-11-28, after the 5.6 merge):
`work\scripts\thinker_pin_header.py` turns `thinker_sites_v<X.Y>.json` into `src\uimod\src\thinker_pin.h`, and
`thinkeraivis.cpp` / `thinkertext.cpp` read every offset, byte check, detour length and witness from it. They hold
no thinker.dll offset of their own, and `work\tests\test_thinker_pin_header.py` fails if one comes back. What the
header does not carry is code: the frame operands a naked stub reads and the instructions it replays are the stub's
own asm, held equal to the table by that test.

## Files here

| file | what |
|---|---|
| `thinker_sites_v5.5.json` / `.md` | the table and review report for the official 5.5 (MD5 `5af21362`) |
| `thinker_sites_v5.6.json` / `.md` | the same for the official 5.6 (MD5 `b9f70fa7`), with the changes in kind from 5.5 |
| `thinker_sites_v5.6.1.json` / `.md` | the same for the official 5.6.1 (MD5 `a002cc7c`), with the changes in kind from 5.6 |
| `..\scripts\thinker_pin_header.py` | the table of the pinned version -> `src\uimod\src\thinker_pin.h` (`--write`; without it, a check) |
| `HOOK-CONVERSION.md` | which mid-function sites could become entry hooks or run-time lookups, ranked by how much re-pin risk each removes (not in the public source) |
| `AUDIT-LOG.md` | the nine antagonistic audit rounds, every finding and what became of it (not in the public source) |

Both tables reproduce the hand-found tables exactly (`work\tests\thinker_pin_truth.json`, parsed from uimod.dll's
sources: master for 5.5, `feat/thinker-5.6-pin` for 5.6). `work\tests\test_thinker_resolve.py` holds that.

## A re-pin, step by step

1. Put the new official release beside the others: `refs\thinker-release\vX.Y\thinker.dll`, and its source at the
   same tag (`refs\thinker` checked out at the tag, or a copy such as `refs\thinker-pr\_vXY\src`).
2. Run the resolver, comparing with the current pin:

   ```
   py work\scripts\thinker_resolve.py --dll refs\thinker-release\vX.Y\thinker.dll --src <source>\src --rulings v5.6 --prev work\thinker-repin\thinker_sites_v5.6.json --out work\thinker-repin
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
   - **Changes in kind from the previous pin**: a key on one build only, a detour length, a stub's frame operand, a
     witness that is now different bytes. Each one means the C++ (a naked stub, a detour length, a check) changes too,
     not just an offset.
   - **Sites**: per site, the anchor, the second check and the bytes found.
4. Groups the owner has stood down for a pinned build are listed in `RULINGS` in the resolver. Their sites are still
   searched and reported ("STOOD DOWN"), but never enter the table. A new stand-down is the owner's call; add it to
   `RULINGS` with the date and the reason.
5. Pin the new build: bump the Thinker version, stamp and image size in `work\scripts\version.py` and
   `src\uimod\src\version.h` (test_version_sync holds them together), then write the header from the new table:

   ```
   py work\scripts\thinker_pin_header.py --write
   ```

   `thinker_pin.h` static_asserts that it belongs to the build version.h pins, so a header and a pin of two builds do
   not compile. No offset is copied by hand. A change in kind from step 3 still means a person changes the C++: a
   naked stub whose frame operand or replayed instruction moved (test_thinker_pin_header.py fails until the stub
   equals the table), a pattern that now has a relocated byte (the generator refuses it), a site the C++ does not
   name yet.
6. Build uimod Release and Debug and run the tests. To keep the new table's ground truth independent of the header,
   add the new build to `REFS` / `BUILDS` in `work\scripts\thinker_pin_truth.py` only once its values have been
   checked against the disassembly by hand (its sources then parse through the header, so that fixture entry
   records what was reviewed rather than proving it).

## How a site is found

Each site has one recipe in `thinker_resolve.py`. A recipe uses the most durable anchor that works, in this order:

1. **install**: the Thinker function that `patch_setup` installs at a FIXED engine address. The DLL itself holds the
   pair (`write_call` / `write_jump` immediates, or the inlined `mov byte [site], E9`). Example: order_veh is what
   Thinker jumps engine `0x5947C0` to.
2. **cell**: the `.data` / `.rdata` dword that holds a fixed engine address (Thinker's `Fx x = (Fx)0x5DCEA0;`), and
   the calls through it.
3. **string / data**: a unique string ("WILLYFREE"), or a `.data` array by its default text (`label_pop_size` is
   initialised to "Pop: %d / %d / %d / %d").
4. **call graph**: callers and callees among anchored functions, told apart by the engine globals they read.
   Example: stack_search is the callee of combat_move that walks Vehs and calls both at_war and has_pact.
5. **derived**: found from a found instruction. An argument's reaching definition on the control-flow graph, a frame
   slot read from a found instruction, the instruction after a found call.

No whole-function byte pattern is used. A function prologue is never an anchor. A prologue is only a checked
property: it is what uimod's entry detour copies.

Besides offsets, the table carries what the C++ hard-codes around each site, so a change in kind cannot pass as a
moved number: detour lengths (`aivis.len.*`, the shortest valid one; the comparison accepts any length the
resolver measured as valid), the offset of a relocated immediate inside a detour (`aivis.imm.*`), and the exact
instruction each mid-function stub replays (`aivis.replay.*`).

Every item then passes a SECOND check of a different kind:

- a second route to the same address (four engine sites install the same mod_battle_fight_2);
- the release source naming the function Thinker installs there (`patch.cpp`);
- behaviour: at_war and has_pact are found by emulating every small Factions leaf in Unicorn against a fake table;
- data flow on every control-flow path: the register a stub forwards is not written between the witness and the call;
- a property of what was found: the arguments of a call are the constants the source passes, a cache global is
  written only by that function, an epilogue undoes the entry frame.

Values that are readings of a checked item (its bytes, a resume offset, an alias such as `kOrderVeh = fn.order_veh`)
inherit that item's check, and the report says so.
