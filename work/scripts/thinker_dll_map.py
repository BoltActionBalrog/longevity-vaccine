r"""thinker_dll_map.py -- carry an offset inside one official thinker.dll over to another official build, by bytes.

WHY: every detour uimod.dll writes into thinker.dll is an offset into the PINNED build's image. A new Thinker
release moves almost all of them. The maintainer's toolchain is the same from release to release, so a function
whose source did not change compiles to the same bytes; only its address and the absolute / rel32 operands that
point elsewhere differ. This tool matches functions by those bytes and maps an offset to its counterpart, or says
plainly that the function holding it changed (then a person reads the disassembly; nothing is guessed).

Functions are cut at every E8 call target inside .text plus every function patch_setup installs (thinker_symbols),
so a region is [start, next start). A region's signature is its bytes with (a) every dword the .reloc table fixes up
and (b) the rel32 of every E8 / E9 masked. A region whose signature is unique in both builds is a sure match.

Data offsets (.data / .rdata / .bss) map through their code references: each reloc in an old matched region that
points at the old offset is read at the same place in the new region.

    py work\scripts\thinker_dll_map.py --old refs\thinker-release\v5.5\thinker.dll --new refs\thinker-release\v5.6\thinker.dll 0x23210 0xE456C ...
    py work\scripts\thinker_dll_map.py ... --json out.json 0x...      # machine-readable
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))


@dataclass
class Image:
    path: Path
    img: bytes
    base: int
    text_lo: int
    text_hi: int
    relocs: set[int]                      # RVAs of dwords the loader fixes up
    sections: list[tuple[str, int, int]]  # name, rva lo, rva hi
    starts: list[int] = field(default_factory=list)
    sig_at: dict[int, str] = field(default_factory=dict)   # region start -> signature
    by_sig: dict[str, list[int]] = field(default_factory=dict)
    masked: dict[int, bytes] = field(default_factory=dict)
    mtext: bytes = b""                    # the whole .text, masked the same way (window search)

    def section_of(self, rva: int) -> str:
        for n, lo, hi in self.sections:
            if lo <= rva < hi:
                return n
        return "?"

    def region(self, rva: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.starts, rva) - 1
        if i < 0:
            raise ValueError(f"0x{rva:X} before the first function")
        lo = self.starts[i]
        hi = self.starts[i + 1] if i + 1 < len(self.starts) else self.text_hi
        return lo, hi


def load(path: Path) -> Image:
    import pefile
    p = pefile.PE(str(path))
    img = bytes(p.get_memory_mapped_image())
    base = p.OPTIONAL_HEADER.ImageBase
    text = next(s for s in p.sections if s.Name.rstrip(b"\0") == b".text")
    relocs: set[int] = set()
    for blk in getattr(p, "DIRECTORY_ENTRY_BASERELOC", []):
        for e in blk.entries:
            if e.type == 3:   # HIGHLOW
                relocs.add(e.rva)
    secs = [(s.Name.rstrip(b"\0").decode(), s.VirtualAddress, s.VirtualAddress + max(s.Misc_VirtualSize, s.SizeOfRawData))
            for s in p.sections]
    im = Image(path, img, base, text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize, relocs, secs)
    _cut(im)
    return im


def _cut(im: Image) -> None:
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    md.skipdata = True
    starts = {im.text_lo}
    calls: list[tuple[int, int]] = []     # (rva of the rel32, size 4) for E8 / E9
    code = im.img[im.text_lo:im.text_hi]
    for ins in md.disasm(code, im.text_lo):
        b0 = ins.bytes[0]
        if b0 in (0xE8, 0xE9) and ins.size == 5:
            tgt = ins.address + 5 + struct.unpack("<i", ins.bytes[1:5])[0]
            calls.append((ins.address + 1, 4))
            if b0 == 0xE8 and im.text_lo <= tgt < im.text_hi:
                starts.add(tgt)
    # Functions patch_setup installs: their offsets are literal immediates next to the site's.
    import thinker_symbols as TS
    for off in TS.pairs_in_dll(im.path).values():
        if im.text_lo <= off < im.text_hi:
            starts.add(off)
    im.starts = sorted(starts)
    mask = bytearray(im.img)
    for r in im.relocs:
        mask[r:r + 4] = b"\xAA\xAA\xAA\xAA"
    for a, n in calls:
        mask[a:a + n] = b"\xBB" * n
    im.mtext = bytes(mask[im.text_lo:im.text_hi])
    for i, lo in enumerate(im.starts):
        hi = im.starts[i + 1] if i + 1 < len(im.starts) else im.text_hi
        body = bytes(mask[lo:hi]).rstrip(b"\x90")   # trailing alignment padding is layout, not code
        im.masked[lo] = body
        sig = hashlib.sha1(body).hexdigest()
        im.sig_at[lo] = sig
        im.by_sig.setdefault(sig, []).append(lo)


@dataclass
class Hit:
    old: int
    new: int | None
    how: str
    old_fn: int | None = None
    new_fn: int | None = None
    note: str = ""

    def as_dict(self) -> dict:
        h = lambda v: None if v is None else f"0x{v:X}"
        return {"old": h(self.old), "new": h(self.new), "how": self.how, "old_fn": h(self.old_fn), "new_fn": h(self.new_fn),
                "note": self.note}


def map_code(old: Image, new: Image, rva: int) -> Hit:
    lo, hi = old.region(rva)
    sig = old.sig_at[lo]
    o, n = old.by_sig.get(sig, []), new.by_sig.get(sig, [])
    if len(o) == 1 and len(n) == 1:
        return Hit(rva, n[0] + (rva - lo), "function bytes identical", lo, n[0])
    if not n:
        return Hit(rva, None, "function changed", lo, None, f"region 0x{lo:X}..0x{hi:X} has no byte-identical twin in the new build")
    return Hit(rva, None, "ambiguous", lo, None, f"signature shared: old {[hex(x) for x in o]} new {[hex(x) for x in n]}")


def map_window(old: Image, new: Image, rva: int, before: int = 12, after: int = 20) -> Hit:
    """The function changed: look for the site's own neighbourhood, masked, anywhere in the new .text. Grows the
    window until the match is unique; reports every candidate otherwise. A hit here is a CANDIDATE: the caller
    must still byte-check the instruction it patches (frame offsets inside a changed function may differ)."""
    lo, _ = old.region(rva)
    for b, a in ((before, after), (16, 32), (24, 48), (40, 80), (64, 128), (8, 12), (4, 8)):
        s0 = max(lo, rva - b) - old.text_lo
        w = old.mtext[s0:rva - old.text_lo + a]
        found, i = [], new.mtext.find(w)
        while i >= 0 and len(found) < 4:
            found.append(i)
            i = new.mtext.find(w, i + 1)
        if len(found) == 1:
            n = new.text_lo + found[0] + (rva - old.text_lo - s0)
            return Hit(rva, n, f"window match ({rva - old.text_lo - s0} before, {a} after)", lo, new.region(n)[0],
                       "function changed; CANDIDATE, byte-check the patched instruction")
    return Hit(rva, None, "function changed, no unique window", lo, None)


def map_data(old: Image, new: Image, rva: int) -> Hit:
    """A .data/.rdata/.bss offset: read it at the same spot in every sure-matched function that references it."""
    want = old.base + rva
    seen: dict[int, int] = {}
    for r in old.relocs:
        if not (old.text_lo <= r < old.text_hi):
            continue
        if struct.unpack_from("<I", old.img, r)[0] != want:
            continue
        h = map_code(old, new, r)
        if h.new is None:
            h = map_window(old, new, r)
        if h.new is None or h.new not in new.relocs:   # a window that lands off a fixed-up dword is no reference
            continue
        v = struct.unpack_from("<I", new.img, h.new)[0] - new.base
        seen[v] = seen.get(v, 0) + 1
    if len(seen) == 1:
        v, k = next(iter(seen.items()))
        return Hit(rva, v, f"data, {k} reference(s) in identical functions agree")
    if not seen:
        return Hit(rva, None, "data, no reference in an identical function")
    return Hit(rva, None, "data, references disagree", note=str({hex(a): c for a, c in seen.items()}))


def map_any(old: Image, new: Image, rva: int) -> Hit:
    if old.text_lo <= rva < old.text_hi:
        h = map_code(old, new, rva)
        return map_window(old, new, rva) if h.how == "function changed" else h
    h = map_data(old, new, rva)
    h.note = (h.note + f" [{old.section_of(rva)} -> {new.section_of(h.new) if h.new is not None else '-'}]").strip()
    return h


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--old", default=str(ROOT / "refs" / "thinker-release" / "v5.5" / "thinker.dll"))
    ap.add_argument("--new", default=str(ROOT / "refs" / "thinker-release" / "v5.6" / "thinker.dll"))
    ap.add_argument("--json", default=None)
    ap.add_argument("offsets", nargs="*")
    a = ap.parse_args(argv)
    old, new = load(Path(a.old)), load(Path(a.new))
    sure = sum(1 for s, l in old.by_sig.items() if len(l) == 1 and len(new.by_sig.get(s, [])) == 1)
    print(f"functions: old {len(old.starts)}, new {len(new.starts)}, byte-identical unique pairs {sure}", file=sys.stderr)
    hits = [map_any(old, new, int(x, 16)) for x in a.offsets]
    for h in hits:
        d = h.as_dict()
        print(f"{d['old']:>9} -> {str(d['new']):>9}  {d['how']}  fn {d['old_fn']}->{d['new_fn']} {d['note']}")
    if a.json:
        Path(a.json).write_text(json.dumps([h.as_dict() for h in hits], indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
