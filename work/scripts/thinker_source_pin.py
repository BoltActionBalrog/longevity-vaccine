r"""Which Thinker Mod SOURCE the standing conflict tests read, pinned.

thinker_overlap.py and the site tests of uimod's hooks read Thinker's source from refs\thinker, a gitignored clone.
Nothing tracked said which tag that clone must be on, so a clone left on another tag re-measured every conflict
against the wrong Thinker and the failures read as new collisions. This module is the tracked pin: the release tag
(version.py's, the build uimod.dll is pinned to), that tag's commit, and a digest of every file a tool or a test
reads from the clone (READ), so a clone and a copy of it are held to the same bytes.

    py work\scripts\thinker_source_pin.py                   what refs\thinker is, against the pin
    py work\scripts\thinker_source_pin.py <src dir>         the same for another tree (prints its digest)
    py work\scripts\thinker_source_pin.py --from-git <tag>  the digest GIT gives for a tag of the clone (what a
                                                            re-pin stores in DIGEST: see below)

THE RELEASE COPIES. The re-pin resolver reads each pinned build's source from a copy of its own, refs\thinker-pr\_vXY\src
(gitignored too): it needs the older builds beside the pinned one, and a clone is on one tag at a time. RELEASES pins
them the same way, by git's digest of the tag's src\*.cpp and src\*.h, which is all a resolved value can depend on.
thinker_resolve.py refuses a copy that says it is a pinned release and is not its source.

EVERY TEST RUN measures the clone and the copies that are there once, whatever it runs (conftest.py, ~0.2 s), and fails
when one is not the pinned source.

To move the clone to the pin:  git -C refs\thinker fetch --tags  &&  git -C refs\thinker checkout <TAG>

THE DIGEST IS GIT'S, NOT THIS TOOL'S. It is the SHA-256 of the lines `<blob id> <path>` for the READ files, paths
sorted -- the blob ids being what `git ls-tree -r <tag>` prints. So the stored value can be derived without this
module's hashing (`--from-git` does exactly that: it asks git for the tag's tree and reads no file), and digest()
derives it a second way, from the files on disk (each file's blob id computed here, with CRLF read as LF, as git
stores a text file). test_thinker_source_pin.py holds the two equal on the clone. A tree without git (an unpacked
copy) is held by the second way alone.

THE CHECK GOES BY THE FILES. A tree is the pinned source when its digest is DIGEST, whatever git says: a clone at
another commit with the same read files is the same source (the tool notes the commit), and with no git on PATH the
check is the same check. COMMIT is where the files come from, for a person and for --from-git.

A re-pin (work\thinker-repin\README.md) moves TAG / COMMIT / DIGEST here together with version.py; the tests then
fail on every count and collision that moved, which is the point.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "refs" / "thinker" / "src"

TAG = "v5.6.2"
COMMIT = "2abcff753d76865bfd75fd9750c0c44fcce80ead"
#: Every file a tool or a test reads from the clone, as paths from the clone's root (enumerated by grep over
#: work\scripts and work\tests, 2026-12-20; `src/*` is the folder itself, not what is under it):
#:   src/*.cpp, src/*.h   thinker_overlap.py (load_thinker, ThinkerSource, parse_*: both globs), gen_thinker_sites.py
#:                        and thinker_symbols.py (patch.cpp), and the site tests of uimod's hooks, which read single
#:                        files of it by name (patch.cpp, engine.cpp, engine.h, game.cpp, gameturn.cpp, gui.cpp,
#:                        basewin.cpp, path.h, veh_action.cpp, veh_combat.cpp, engine_enums.h ...)
#:   docs/thinker.ini     thinker_overlap.load_ini_defaults: the option defaults the reports print beside a gated write
#: Nothing else of the clone is read as a file (gen_thinker_data.py and test_thinker_ini.py read git OBJECTS of the
#: clone by tag, whatever is checked out). A new reader of another file adds its path here, and DIGEST moves.
READ = ("src/*.cpp", "src/*.h", "docs/thinker.ini")
#: sha256 of the lines "<git blob id> <path>\n" of the READ files at TAG, paths sorted (`--from-git v5.6.2`)
DIGEST = "7bbb02d5bf515726ce8f3bbd5c6c08144a3d8de830333ae327b612839b431255"


#: What thinker_resolve.py reads of a release copy, and each copy's digest: the same lines as DIGEST's, of these files
#: at the release's tag (`--from-git vX.Y` prints it). A re-pin adds its release here.
READ_RELEASE = ("src/*.cpp", "src/*.h")
RELEASES = {
    "v5.5": "f7dfffb7229547d7b5d9a68f0ef93392f064b8e3aa229bfe68ad114d0b3f85ea",
    "v5.6": "8c28a66b299aa1386d0353af32cf25b5c6a05a5d1c15deed5bb265f0da91cd72",
    "v5.6.1": "0f7487184d6d837a18af41ccff1bbc78949abae72485f3505a91d07537a80bbd",
    "v5.6.2": "c9b55793e3e7591a1c543ea3af2097a905e88ee099233e106d307a24c38f3b64",
}


def release_src(tag: str) -> Path:
    """Where the copy of a release's source is: refs\\thinker-pr\\_v562\\src for v5.6.2."""
    return ROOT / "refs" / "thinker-pr" / ("_" + tag.replace(".", "")) / "src"


def _listed(path: str, read: tuple = READ) -> bool:
    """Is `path` (from the clone's root, forward slashes) one of the `read` files? `*` does not cross a folder."""
    return any(fnmatch.fnmatchcase(path, pat) and path.count("/") == pat.count("/") for pat in read)


def _git(clone: Path, *args) -> subprocess.CompletedProcess:
    """git in the clone, and in no other repository: inside a git hook GIT_DIR and its like name the repository being
    committed to, and they win over `-C`. No git on PATH is a failed command (exit code 127), not an exception: the
    pin goes by the files, and git only names the commit."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    try:
        return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, env=env)
    except OSError as e:
        return subprocess.CompletedProcess(["git", *args], 127, "", f"git could not be run ({e})")


def _blob_id(data: bytes) -> str:
    """The id git gives a file's content (a text file is stored with LF line ends: a CRLF checkout is the same blob)."""
    data = data.replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _digest_of(blobs: dict[str, str]) -> str:
    return hashlib.sha256("".join(f"{blobs[p]} {p}\n" for p in sorted(blobs)).encode()).hexdigest()


def read_files(src: Path = SRC, read: tuple = READ) -> dict[str, str]:
    """{path from the tree's root: blob id} of the `read` files on disk. `src` is the tree's source folder (whatever it
    is named: it stands for `src/`); every other READ folder is looked for beside it."""
    src = Path(src)
    out = {}
    for pat in read:
        folder, _, name = pat.rpartition("/")
        at = src if folder == "src" else src.parent / folder
        for f in sorted(at.glob(name)) if at.is_dir() else ():
            if f.is_file():
                out[f"{folder}/{f.name}"] = _blob_id(f.read_bytes())
    return out


def digest(src: Path = SRC, read: tuple = READ) -> str:
    """The digest of the tree's files on disk (the second way: no git)."""
    return _digest_of(read_files(src, read))


def digest_from_git(rev: str = COMMIT, clone: Path = SRC.parent, read: tuple = READ) -> str:
    """The digest git itself gives for `rev` of the clone: `git ls-tree -r` blob ids of the `read` paths. No file of the
    checkout is read, and none is hashed here."""
    r = _git(clone, "ls-tree", "-r", rev)
    if r.returncode != 0:
        raise ValueError(f"git ls-tree -r {rev} in {clone}: {r.stderr.strip() or 'failed'}")
    blobs = {}
    for ln in r.stdout.splitlines():
        meta, path = ln.split("\t", 1)
        _mode, kind, oid = meta.split()
        if kind == "blob" and _listed(path, read):
            blobs[path] = oid
    return _digest_of(blobs)


def describe(src: Path = SRC) -> str:
    """What the tree says it is: MOD_VERSION of its main.h, and its git HEAD when it is a clone."""
    main_h = src / "main.h"
    m = re.search(r'#define MOD_VERSION "([^"]*)"', main_h.read_text(encoding="utf-8", errors="replace")) if main_h.is_file() else None
    said = m.group(1) if m else "no MOD_VERSION"
    head = _head(src)
    clone = (Path(src).parent / ".git").exists()
    return said + (f", git HEAD {head[:12]}" if head else ", a git clone whose HEAD git did not give" if clone else
                   ", not a git clone")


def _head(src: Path) -> str:
    if not (src.parent / ".git").exists():
        return ""
    r = _git(src.parent, "rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def problem(src: Path = SRC) -> str:
    """'' when `src` holds the pinned tag's files (the digest of what is read: a clone whose HEAD is another commit with
    the same files is the same source, and one with no git to ask is judged by its files alone); else one message
    that says what it is and how to fix it."""
    got = digest(src)
    if got == DIGEST:
        return ""
    missing = "" if (Path(src).parent / "docs" / "thinker.ini").is_file() else \
        "; no docs\\thinker.ini beside src, which the conflict report reads the option defaults from"
    return (f"{src} is not Thinker Mod {TAG}'s source ({describe(src)}; digest {got[:16]}, pinned {DIGEST[:16]}; "
            f"pinned commit {COMMIT[:12]}{missing}). The standing conflict tests measure uimod against the pinned "
            f"build: move the clone with `git -C refs\\thinker fetch --tags` then `git -C refs\\thinker checkout "
            f"{TAG}` (local edits to it count as another source). A deliberate re-pin moves TAG / COMMIT / DIGEST in "
            f"work\\scripts\\thinker_source_pin.py together with version.py.")


def release_problem(src: Path, tag: str) -> str:
    """'' when `src` holds the source of the pinned release `tag`; else one message that says so and how to fix it."""
    got = digest(src, READ_RELEASE)
    if got == RELEASES[tag]:
        return ""
    return (f"{src} is not Thinker Mod {tag}'s source ({describe(src)}; digest {got[:16]}, pinned {RELEASES[tag][:16]}). "
            f"The re-pin resolver and its tests read the release from there: put the `src` folder of the tag {tag} back "
            "(local edits to it count as another source). RELEASES in work\\scripts\\thinker_source_pin.py holds the pin.")


def problems() -> list[str]:
    """What is wrong with the source trees that are there: the clone, and each release's copy. One that is absent is no
    problem (its tests skip)."""
    trees = [problem(SRC)] if (SRC / "patch.cpp").is_file() else []
    trees += [release_problem(release_src(t), t) for t in RELEASES if release_src(t).is_dir()]
    return [p for p in trees if p]


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "--from-git":
        rev = argv[2] if len(argv) > 2 else COMMIT
        try:
            c = _git(SRC.parent, "rev-parse", f"{rev}^{{commit}}")
            print(f"{SRC.parent} at {rev}: commit {c.stdout.strip() or '?'}\n  digest {digest_from_git(rev)}  (git ls-tree "
                  f"blob ids of {', '.join(READ)})\n  as a release copy {digest_from_git(rev, read=READ_RELEASE)}  "
                  f"({', '.join(READ_RELEASE)}: RELEASES)")
        except ValueError as e:
            print(e)
            return 2
        return 0
    src = Path(argv[1]) if len(argv) > 1 else SRC
    if not (src / "patch.cpp").is_file():
        print(f"{src}: no Thinker source there")
        return 2
    print(f"{src}: {describe(src)}\n  digest {digest(src)}  ({len(read_files(src))} files: {', '.join(READ)})\n"
          f"  pinned {DIGEST}  ({TAG}, {COMMIT[:12]})")
    bad = problem(src)
    copy = [t for t, d in RELEASES.items() if d == digest(src, READ_RELEASE)]
    print("  OK: the pinned source" if not bad else f"  OK: the pinned copy of {copy[0]}" if copy else
          "  NOT the pinned source")
    head = _head(src)
    if not bad and head and head != COMMIT:
        print(f"  note: its git HEAD is {head[:12]}, not the pinned commit {COMMIT[:12]}: the same files, so the same source")
    return 1 if bad and not copy else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
