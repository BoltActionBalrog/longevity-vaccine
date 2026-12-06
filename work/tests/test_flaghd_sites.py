"""uimod's HD unit markers (src/uimod/src/flaghd.cpp), against the pristine and the patched exe: the two draws in
veh_draw are the calls it retargets, load_units' four cuts are the ones its table describes, and no patch site
overlaps any of them."""
from __future__ import annotations

import pathlib
import re
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import pefile  # noqa: E402

import apply_patches as ap  # noqa: E402
import config  # noqa: E402

BAK = config.terranx_bak(required=False)
pytestmark = pytest.mark.skipif(not BAK or not pathlib.Path(BAK).exists(), reason="pristine exe not available")

SRC_DIR = ROOT.parent / "src" / "uimod" / "src"
OBJECTHD = (SRC_DIR / "objecthd.cpp").read_text(encoding="utf-8")
FLAG = (SRC_DIR / "flaghd.cpp").read_text(encoding="utf-8")

EXTRACT2, BLIT_CORE, SILHOUETTE = 0x5E39A0, 0x5E4B9A, 0x5E3E50
SHADOW_SITE, MARKER_SITE = 0x559AE6, 0x559B52
CUTS = [0x45401B, 0x454060, 0x454144, 0x454186]            # UNITS.PCX plain / hatched, FLAGS.PCX plain / hatched


@pytest.fixture(scope="module")
def pe():
    return pefile.PE(str(BAK), fast_load=True)


@pytest.fixture(scope="module")
def baked(baked_exe):
    return pefile.PE(str(baked_exe), fast_load=True)


def rd(pe, va, n):
    return pe.get_data(va - pe.OPTIONAL_HEADER.ImageBase, n)


def target(pe, site):
    b = rd(pe, site, 5)
    return site + 5 + struct.unpack("<i", b[1:])[0] if b[0] == 0xE8 else None


@pytest.mark.parametrize("which", ["pristine", "patched"])
def test_every_site_is_the_call_flaghd_expects(pe, baked, which):
    img = pe if which == "pristine" else baked
    assert target(img, SHADOW_SITE) == SILHOUETTE and target(img, MARKER_SITE) == BLIT_CORE
    assert [target(img, s) for s in CUTS] == [EXTRACT2] * 4


def test_the_cut_rects(pe):
    assert rd(pe, 0x454008, 5) == b"\x68" + struct.pack("<I", 0x2BC)      # y of the plain row in UNITS.PCX
    assert rd(pe, 0x45404E - 2, 2) == b"\x6a\x17"                          # w = 23
    assert struct.pack("<I", 0x2DB) in rd(pe, 0x454048, 12)
    assert rd(pe, 0x454130, 6) == b"\x6a\x1e\x6a\x17\x6a\x01"              # h 30, w 23, y 1 (FLAGS.PCX, alien)
    assert rd(pe, 0x454173, 6) == b"\x6a\x1e\x6a\x17\x6a\x20"              # y 0x20


def test_source_matches():
    got = [int(v, 16) for v in re.search(r"kCutSites\[\] = \{([^}]*)\}", FLAG).group(1).split(",")]
    assert got == CUTS
    for name, v in (("kShadowSite", SHADOW_SITE), ("kMarkerSite", MARKER_SITE), ("kVA_Extract2", EXTRACT2),
                    ("kVA_BlitCore", BLIT_CORE), ("kVA_Silhouette", SILHOUETTE)):
        assert int(re.search(r"\b" + name + r"\s*=\s*(0x[0-9A-Fa-f]+)", FLAG).group(1), 16) == v, name
    for name in ("kVA_SpriteClose", "kVA_BufferCtor", "kVA_BufferInit", "kVA_ScaleNum", "kVA_ScaleDen", "kVA_DrawMap",
                 "kVA_StatusWinRedraw", "kVA_StatusWin", "kVA_GraphicWinRedraw", "kVA_BaseWin"):
        pat = r"\b" + name + r"\s*=\s*(0x[0-9A-Fa-f]+)"
        assert int(re.search(pat, FLAG).group(1), 16) == int(re.search(pat, OBJECTHD).group(1), 16), name
    assert "PrefsTabInstalled()" in FLAG


def test_no_patch_site_overlaps_a_hooked_call():
    sites, _g, _c, _sym = ap.load_patches(pathlib.Path(ap.DEFAULT_PATCHES))
    span = {s["id"]: s.get("length") or len(s.get("original_bytes", "").split()) or 5 for s in sites}
    assert [(s["id"], hex(o)) for s in sites for o in [SHADOW_SITE, MARKER_SITE] + CUTS
            if s["virtual_addr"] < o + 5 and o < s["virtual_addr"] + span[s["id"]]] == []
