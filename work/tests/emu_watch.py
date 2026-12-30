"""Code hooks for Unicorn harnesses that only care about a few addresses.

`uc.hook_add(UC_HOOK_CODE, cb)` with no range calls back into Python for EVERY emulated instruction. A harness that
only wants to stop at a landing or record a stubbed callee then pays a Python call per instruction of every pixel loop
it emulates (measured on a 4K recolour: 11 s against 0.3 s). Hook the addresses themselves instead: the callback runs
only there, and stopping from it leaves the same eip and registers as stopping from an unranged hook.

    hook_at(uc, addrs, cb)      one hook per address, for the length of a run; returns the handles for hook_del
    WatchSet(uc, cb, addrs)     a set of addresses whose members each carry a hook (add() installs it)
    WatchDict(uc, cb)           the same for a dict keyed by address

The callback keeps its own membership test, so an address discarded from a WatchSet / deleted from a WatchDict simply
stops mattering (its hook stays, and finds nothing to do). A hook added after code was already emulated does fire:
Unicorn re-translates for it.
"""
from __future__ import annotations

from unicorn import UC_HOOK_CODE


def hook_at(uc, addrs, callback) -> list:
    return [uc.hook_add(UC_HOOK_CODE, callback, None, a, a) for a in sorted(set(addrs))]


def _hooked(uc) -> set:
    """The (callback, address) pairs already hooked on this Uc: two containers sharing one callback (a harness's
    landings and its stubs) must not make it run twice at an address that is in both."""
    try:
        return uc._emu_watch_hooked
    except AttributeError:
        uc._emu_watch_hooked = set()
        return uc._emu_watch_hooked


class _Watch:
    def _watch_init(self, uc, callback) -> None:
        self._uc, self._callback = uc, callback

    def _watch(self, addr) -> None:
        key = (self._callback, addr)
        if key not in _hooked(self._uc):
            _hooked(self._uc).add(key)
            self._uc.hook_add(UC_HOOK_CODE, self._callback, None, addr, addr)


class WatchSet(_Watch, set):
    def __init__(self, uc, callback, addrs=()):
        set.__init__(self)
        self._watch_init(uc, callback)
        self.update(addrs)

    def add(self, addr) -> None:
        set.add(self, addr)
        self._watch(addr)

    def update(self, *others) -> None:
        for other in others:
            for addr in other:
                self.add(addr)

    def __ior__(self, other):
        self.update(other)
        return self


class WatchDict(_Watch, dict):
    def __init__(self, uc, callback, items=()):
        dict.__init__(self)
        self._watch_init(uc, callback)
        self.update(items)

    def __setitem__(self, addr, value) -> None:
        dict.__setitem__(self, addr, value)
        self._watch(addr)

    def update(self, *others, **kw) -> None:
        for other in others:
            for addr, value in (other.items() if hasattr(other, "items") else other):
                self[addr] = value
        assert not kw, "addresses are integers"

    def setdefault(self, addr, default=None):
        if addr not in self:
            self[addr] = default
        return self[addr]
