"""The picker tests FAIL when a faction-picker entry wrapper stops doing one of its jobs: thinker_pick_mutants.py, run.

test_faction_active_exit.py closes thirteen build-side sites that never run under Thinker 5.6.2 on the strength of
test_scaling_thinker_picker_e2e.py. Until 2026-12-20 the tie was textual (the test asks `.ran("<wrapper>")`), and a
wrapper that runs but no longer does its work would have passed it. Here each job of each of the five wrappers is
taken out of the BAKED image, one at a time, inside the emulator -- never on disk -- and the test the census names
has to fail, with the words that belong to that job. The closed entries point at these mutants by key, and the census
refuses an entry whose mutant, or whose runner below, is gone.

  * test_the_picker_test_fails_without_this_job      the booted baked image + the pinned thinker.dll, g = 25: the
        e2e test itself (the function, called with the mutated image) raises its own assertion.
  * test_the_gate_test_fails_without_this_gate       the gates Thinker's build never puts to the test, the ways out
        and the plumbing, on the baked image mapped flat: the gate test of test_scaling_thinker_picker.py raises,
        and passes on the same image before the change and after it is undone.
        Both read the failure: it has to say the mutant's own words (the value it saw included), it may hold no
        other mutant's, and with any other mutant's words expected in their place it is refused (`_died_its_own_death`).
  * test_every_job_of_every_wrapper_has_its_mutant   the list against the assembler's own source.
  * test_the_gate_tests_fail_without_this_compare    every compare / test of a wrapper (no job of its own: the jump
        behind it is) taken out, the wrapper entered once with ZF clear and once with ZF set: a gate test fails both
        times. A NOPed compare leaves its jump reading the flags the wrapper was entered with, and one entry state
        passes where the other does not (t_tpw_dlginit's latch compare passed every gate test while flat_emu left
        the previous run's flags in place).

The mutated image is the worker's SHARED picker image (thinker_pick_emu.shared_picker): the instruction is written
with TPicker.patch (the write, and Unicorn's translated blocks of it dropped) and the image is restored before and
after -- the restore's own test (test_scaling_shared_image_restore_is_complete) covers code written this way.

Not in the pre-commit sweep (no "scaling" in a name here): the full suite runs it.
COST (py timing_report.py): ~3 s for a worker's boot, then ~2.3 s per e2e mutant -- Thinker's own build of the
picker, which every one of them needs before anything can be compared; the e2e test is asked to stop at the step
that found the difference -- and ~6 s for the one control that runs all five steps. ~75 s serial for the module,
well under a second of it the flat ones. It splits per test: every xdist chunk pays one boot.
"""
from __future__ import annotations

import collections
import inspect
import itertools
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

pytest.importorskip("unicorn", reason="unicorn absent")
pytest.importorskip("keystone", reason="keystone absent -- the wrappers cannot be laid out")
pytest.importorskip("capstone", reason="capstone absent -- the wrappers cannot be laid out")

import test_scaling_thinker_picker as GATES  # noqa: E402
import test_scaling_thinker_picker_e2e as PICKER  # noqa: E402
import thinker_overlap as TO  # noqa: E402
import thinker_pick_emu as T  # noqa: E402
import thinker_pick_mutants as M  # noqa: E402
from flat_emu import SCRATCH, ZF_CLEAR, ZF_SET, Flat  # noqa: E402


@pytest.fixture(scope="session")
def dll(need_local) -> str:
    return str(need_local(TO.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)"))


@pytest.fixture(scope="module", autouse=True)
def _free_the_shared_image():
    yield
    T.release()


@pytest.fixture(scope="module")
def s2v(patches_path) -> dict:
    import apply_patches as ap
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    return ap.build_symbol_table(symbols, caves)


@pytest.fixture
def picker(baked_exe, dll):
    """The worker's shared picker image, restored -- and restored again when the test is over (it wrote code)."""
    yield T.shared_picker(baked_exe, dll)
    T.shared_picker(baked_exe, dll)


@pytest.fixture(scope="module")
def flat(baked_exe) -> Flat:
    """The baked image mapped flat: this module's own copy (the gate tests' fixture, with what `flat_btn` adds)."""
    f = Flat(baked_exe)
    f.w32(SCRATCH + 0x100, 0x0BADF00D)
    return f


def _picker_test(p):
    PICKER.test_scaling_thinker_built_picker_is_the_shipped_picker(p, M.G, fail_fast=True)


def _died_its_own_death(key: str, said: str, table: dict):
    """`said` is mutant `key`'s failure and nobody else's: its own words are in it, no other mutant's are, and the
    expectation of ANY other mutant put in place of its own is refused."""
    assert M.verdict(key, said, table) == [], said
    for other, m in table.items():
        if other != key:
            assert M.verdict(key, said, {key: table[key]._replace(dies=m.dies)}), f"{key} would pass as {other}:\n{said}"


def test_no_two_mutants_share_an_expectation():
    """Each mutant of each list is told by words of its own; and `verdict`, on a failure made up here, refuses a
    mutant whose words are missing or are also another's."""
    for table in (M.E2E, M.FLAT):
        by = {}
        for key, m in table.items():
            assert m.dies and all(d.strip() for d in m.dies), key
            assert frozenset(m.dies) not in by, f"{key} and {by.get(frozenset(m.dies))} expect the same failure: {m.dies}"
            by[frozenset(m.dies)] = key
    two = {"a": M.E2E["attach.pitch"]._replace(dies=("pitch: got 1",)), "b": M.E2E["attach.gap"]._replace(dies=("gap: got 2",))}
    assert M.verdict("a", "pitch: got 1", two) == M.verdict("b", "x, gap: got 2", two) == []
    assert len(M.verdict("a", "gap: got 2", two)) == 2 and len(M.verdict("a", "pitch: got 1, gap: got 2", two)) == 1
    assert len(M.verdict("b", "the emulator stopped", two)) == 1


def test_what_counts_as_a_job(s2v):
    """`jobs` reads every instruction but arithmetic on registers, compares, saves and the scaling helper: the kinds
    it once passed over are in it, and an instruction of a kind no wrapper has is a job until it is accounted for."""
    text = {w: [t for t, _n in M.jobs(w, s2v)] for w in M.WRAPPERS}
    names = M._NAMES
    assert [w for w in M.WRAPPERS if "jmp chain" in text[w]] == ["t_tpw_gwinit", "t_tpw_button"]
    leaves = {"t_tpw_gwinit": ["thunk_basewin_gwinit"], "t_tpw_button": ["BASEBUTTON_RESUME", "thunk_factionwin_button"],
              "t_tpw_dlginit": ["DLGINIT_RESUME"], "t_tpw_attach": ["ATTACH_RESUME"], "t_tpw_menu": ["MENURUN_RESUME"]}
    for w, to in leaves.items():
        assert [t for t in text[w] if t.startswith("push ") and "ptr" not in t] == [f"push {names[n]}" for n in to]
        assert text[w].count("ret") == len(to)
    assert text["t_tpw_menu"].count("push dword ptr [esp + 0xc]") == 3 and text["t_tpw_menu"].count("ret 0xc") == 1
    assert text["t_tpw_dlginit"].count(f"mov edx, {names['g_faction_scratch_rect']}") == 1
    for line in ("mov byte ptr [ecx], 1", "or dword ptr [ecx + 4], 1", "xchg eax, dword ptr [ecx]", "add dword ptr [esp], 4",
                 "rep movsd dword ptr es:[edi], dword ptr [esi]", "jmp eax", "loop chain", "add esp, 4", "fstp dword ptr [esp]"):
        assert not M.NOT_A_JOB.fullmatch(line), line
    for line in ("cmp eax, 6", "test eax, eax", "mov eax, dword ptr [esp + 4]", "sub edx, eax", "div ecx", "push edx", "popad"):
        assert M.NOT_A_JOB.fullmatch(line), line


def test_every_job_of_every_wrapper_has_its_mutant(s2v, baked_exe):
    """The list, against the assembler: every instruction of every wrapper that decides or does something (`jobs`:
    all but register arithmetic, compares, saves and the scaling helper's calls) is broken by a mutant or stands in
    NOT_MUTATED with its reason -- and nothing in either list names an instruction the wrapper does not have. Every mutant changes bytes the baked exe really holds."""
    import pefile
    pe = pefile.PE(str(baked_exe), fast_load=True)
    image = pe.get_memory_mapped_image()
    base = pe.OPTIONAL_HEADER.ImageBase
    assert set(M.WRAPPERS) == set(T.WRAPPERS) == {n for n in s2v if n.startswith("t_tpw_")}
    for w in M.WRAPPERS:
        va, baked, _ins = M.layout(w, s2v)
        assert image[va - base:va - base + len(baked)] == baked, f"{w}: the baked exe does not hold the assembler's bytes"
        jobs, acc = M.jobs(w, s2v), M.accounted(w)
        assert jobs and len(set(jobs)) == len(jobs)
        assert [j for j in jobs if j not in acc] == [], f"{w}: jobs no mutant breaks and NOT_MUTATED does not explain"
        assert [a for a in acc if a not in jobs] == [], f"{w}: mutants / reasons for instructions that are not jobs of it"
        assert M.mutants_of(w), w
    seen = {}
    for key, m in {**M.E2E, **M.FLAT}.items():
        va, old, new = M.patch_of(m, s2v)
        assert image[va - base:va - base + len(old)] == old
        what = (va, new, getattr(m, "at", None))
        assert what not in seen, f"{key} is {seen.get(what)} again"
        seen[what] = key
    assert not set(M.E2E) & set(M.FLAT)
    assert {m.at for m in M.E2E.values()} == {"start", "rebuild"} and all(m.dies and all(m.dies) for m in M.E2E.values())
    # the three rebuild mutants are the three jobs the list's rebuild repeats (see the module text: rebuildA / B)
    assert {k: (m.wrapper, m.line) for k, m in M.E2E.items() if m.at == "rebuild"} == {
        "rebuild.list": ("t_tpw_dlginit", M.E2E["dlginit.repoint"].line),
        "rebuild.pitch": ("t_tpw_attach", M.E2E["attach.pitch"].line),
        "rebuild.gap": ("t_tpw_attach", M.E2E["attach.gap"].line)}
    assert M.E2E_TEST == f"{pathlib.Path(PICKER.__file__).name}::{PICKER.test_scaling_thinker_built_picker_is_the_shipped_picker.__name__}"
    assert M.FLAT_MODULE == pathlib.Path(GATES.__file__).name
    assert {M.RUNNER_E2E, M.RUNNER_FLAT} == {f"{pathlib.Path(__file__).name}::{f.__name__}" for f in (
        test_the_picker_test_fails_without_this_job, test_the_gate_test_fails_without_this_gate)}


def test_the_picker_test_passes_when_the_same_bytes_are_written(picker, s2v):
    """The control. Every mutant's site is written with the bytes it already holds -- the same write, the same
    dropped blocks -- and the picker test passes, all five steps: what fails below is the missing job, not the act
    of writing code into a booted image."""
    for m in M.E2E.values():
        va, old, _new = M.patch_of(m, s2v)
        assert bytes(picker.e.uc.mem_read(va, len(old))) == old
        picker.patch(va, old)
    PICKER.test_scaling_thinker_built_picker_is_the_shipped_picker(picker, M.G)


@pytest.mark.parametrize("key", sorted(M.E2E))
def test_the_picker_test_fails_without_this_job(picker, s2v, key):
    m = M.E2E[key]
    p = picker
    va, old, new = M.patch_of(m, s2v)
    assert bytes(p.e.uc.mem_read(va, len(old))) == old, "the image holds the wrapper as baked"
    if m.at == "start":
        p.patch(va, new)
    else:                                      # Thinker's build is clean; the job is gone when its list rebuild begins
        click, built = p.click, []

        def rebuild(button_id):
            if not built:
                built.append(p.patch(va, new))
            return click(button_id)
        p.click = rebuild                      # (an instance attribute: the restore takes it away again)
    with pytest.raises(AssertionError) as failed:
        _picker_test(p)
    said = str(failed.value)
    _died_its_own_death(key, said, M.E2E)
    if m.at == "rebuild":
        assert built, "the rebuild was reached: the build before it passed its own step, clean"


@pytest.mark.parametrize("key", sorted(M.FLAT))
def test_the_gate_test_fails_without_this_gate(flat, s2v, key):
    m = M.FLAT[key]
    test = getattr(GATES, m.test)
    have = {"flat": flat, "flat_btn": flat, "loaded": {"s2v": s2v}}
    names = list(inspect.signature(test).parameters)
    fixtures = [have[n] for n in names if n in have]
    assert names[:len(fixtures)] == [n for n in names if n in have]
    assert m.args and all(len(a) == len(names) - len(fixtures) for a in m.args)
    va, old, new = M.patch_of(m, s2v)

    def write(blob):
        flat.mu.mem_write(va, blob)
        flat.mu.ctl_remove_cache(va, va + len(blob))
    assert bytes(flat.mu.mem_read(va, len(old))) == old
    for args in m.args:
        test(*fixtures, *args)                 # as baked: the gate test passes
    write(new)
    try:
        for args in m.args:
            with pytest.raises(AssertionError) as failed:       # its own assertion: an emulator fault is no proof
                test(*fixtures, *args)
            said = str(failed.value)
            assert failed.traceback[-1].path == pathlib.Path(GATES.__file__), f"{key}: failed outside the gate tests:\n{said}"
            _died_its_own_death(key, said, M.FLAT)
    finally:
        write(old)
    for args in m.args:
        test(*fixtures, *args)                 # and passes again once the gate is back


# ---------------------------------------------------------------- the compares
#: the gate tests that read the image's BYTES rather than run them: a NOPed instruction fails them by its bytes alone,
#: which says nothing about what it does. Every other gate test on the flat image is a behaviour case below.
_READS_BYTES = ("test_scaling_baked_bytes_are_the_templates", "test_scaling_menu_head_knows_the_submenu_thunks_own_call",
                "test_scaling_entry_sites_and_displaced_bytes")
_CASE_GS = (0, 16, 17, 22, 25, 40)          # an unset scale, both sides of the native gate, the approved resolutions
_ZF, _SF, _CF, _OF = 0x40, 0x80, 0x01, 0x800
#: the conditional jumps of the wrappers, as the CPU decides them (a new kind fails the test until it is added)
_TAKEN = {"je": lambda f: bool(f & _ZF), "jne": lambda f: not f & _ZF,
          "jle": lambda f: bool(f & _ZF) or bool(f & _SF) != bool(f & _OF),
          "ja": lambda f: not f & _CF and not f & _ZF}


def _gate_cases(flat, s2v) -> list:
    """Every run of the baked image the gate tests make, as (test name, its parameters, a call): each test of GATES
    that takes the flat image, at each of its parameters (`g` cut down to _CASE_GS)."""
    have = {"flat": flat, "flat_btn": flat, "loaded": {"s2v": s2v}}
    out = []
    for name, test in vars(GATES).items():
        if not name.startswith("test_") or not callable(test) or name in _READS_BYTES:
            continue
        params = list(inspect.signature(test).parameters)
        if not {"flat", "flat_btn"} & set(params):
            continue
        fixtures = {p: have[p] for p in params if p in have}
        axes = []
        for mark in getattr(test, "pytestmark", []):
            if mark.name == "parametrize":
                names = [n.strip() for n in mark.args[0].split(",")]
                values = [v if len(names) > 1 else (v,) for v in mark.args[1]]
                if names == ["g"]:
                    values = [v for v in values if v[0] in _CASE_GS]
                axes.append([dict(zip(names, v)) for v in values])
        covered = {n for axis in axes for n in axis[0]}
        assert set(params) == set(fixtures) | covered, \
            f"{name}: arguments neither a known fixture nor parametrized -- add it here, or to _READS_BYTES"
        for combo in itertools.product(*axes):
            args = {k: v for d in combo for k, v in d.items()}
            out.append((name, args, lambda t=test, fx=fixtures, a=args: t(**fx, **a)))
    return out


def _first_failure(cases):
    """(test name, parameters, what it said) of the first case that fails by an assertion of the gate tests, or of
    the first that fails any other way (tagged as such); None when every case passes."""
    fault = None
    for name, args, call in cases:
        try:
            call()
        except AssertionError as e:
            tb = e.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            if pathlib.Path(tb.tb_frame.f_code.co_filename) == pathlib.Path(GATES.__file__):
                return name, args, str(e).splitlines()[0][:160]
            fault = fault or (name, args, f"an assertion outside the gate tests: {e}"[:160])
        except Exception as e:                  # an emulator fault is no proof of the compare's job
            fault = fault or (name, args, f"not an assertion: {type(e).__name__}: {e}"[:160])
    return fault and (fault[0], fault[1], "FAULT " + fault[2])


def _compares(wrapper, s2v) -> list:
    """Every compare / test of `wrapper` (assembler text, occurrence): the instructions NOT_A_JOB passes over because
    the jump behind them is the job."""
    _va, _baked, ins = M.layout(wrapper, s2v)
    seen, out = collections.Counter(), []
    for i in ins:
        if re.fullmatch(r"(?:cmp|test) .*", i.text):
            assert M.NOT_A_JOB.fullmatch(i.text), i.text
            out.append((i.text, seen[i.text]))
        seen[i.text] += 1
    return out


def test_the_two_entry_states_flip_every_jump(s2v):
    """ZF_CLEAR and ZF_SET decide every conditional jump of every wrapper the opposite way: whatever a NOPed compare
    leaves its jump to read, one of the two runs takes the branch the compare would not have."""
    kinds = set()
    for w in M.WRAPPERS:
        _va, _baked, ins = M.layout(w, s2v)
        kinds |= {i.text.split()[0] for i in ins if re.fullmatch(r"j(?!mp\b)\w+ .*", i.text)}
    assert kinds and kinds <= set(_TAKEN), f"a conditional jump this test cannot decide: {sorted(kinds - set(_TAKEN))}"
    for cc in kinds:
        assert _TAKEN[cc](ZF_CLEAR) != _TAKEN[cc](ZF_SET), cc
    assert Flat.eflags == ZF_CLEAR


@pytest.mark.parametrize("wrapper", M.WRAPPERS)
def test_the_gate_tests_fail_without_this_compare(flat, s2v, wrapper):
    """Each compare / test of `wrapper`, made NOPs: with the wrapper entered under ZF_CLEAR and again under ZF_SET,
    a gate test of test_scaling_thinker_picker.py fails by its own assertion both times -- and every gate test passes
    under both before the change and after it is undone. (A compare's jump has its own mutant; this is what holds
    that the compare in front of it is not dead weight whatever flags the jump would otherwise read.)"""
    cases = _gate_cases(flat, s2v)
    compares = _compares(wrapper, s2v)
    assert compares, wrapper
    try:
        for eflags in (ZF_CLEAR, ZF_SET):
            flat.eflags = eflags
            assert _first_failure(cases) is None, f"as baked, entered with eflags {eflags:#x}"
        for text, nth in compares:
            va, old, new = M.patch_of(M.Gate(wrapper, "a compare", text, nth, M.NOP, None, (), ()), s2v)
            for eflags in (ZF_CLEAR, ZF_SET):
                flat.eflags = eflags
                flat.mu.mem_write(va, new)
                flat.mu.ctl_remove_cache(va, va + len(new))
                try:
                    failed = _first_failure(cases)
                finally:
                    flat.mu.mem_write(va, old)
                    flat.mu.ctl_remove_cache(va, va + len(old))
                assert failed and not failed[2].startswith("FAULT"), \
                    f"{wrapper}: `{text}` (occurrence {nth}) made NOPs, entered with eflags {eflags:#x}: " + (
                        f"only {failed}" if failed else "every gate test passes")
    finally:
        flat.eflags = ZF_CLEAR
    flat.eflags = ZF_SET
    try:
        assert _first_failure(cases) is None, "undone"
    finally:
        flat.eflags = ZF_CLEAR
