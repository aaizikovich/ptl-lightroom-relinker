"""Find catalogued photos that are missing from their folder but sit somewhere else ("moved photos").

Read only. A photo counts as found when a file in the searched folder has:
  - the same name, and the same modification time (or, inside the project folder, the same size); or
  - its camera name (the catalog name without a YYYYMMDD- prefix, or the name the camera gave it),
    with both the same modification time and the same size. Lightroom's name for it then changes.
Size alone is not enough: Sony RAW files are all the same size, and burst shots share the same second.

Only photos found in exactly one place are relinked. A file that another catalog entry already points
to is never used, and photos in a stack only move if the whole stack ends up in one folder.
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .catalog import nfc

EPOCH = 978307200              # Lightroom stores times as seconds since 2001-01-01
TIME_TOLERANCE = 2             # seconds (FAT/exFAT drives round to 2 s)
DATE_PREFIX = re.compile(r"^\d{8}-")
SKIP_DIR_SUFFIXES = (".lrdata", ".lrcat-data", ".fcpbundle", ".photoslibrary", ".app", ".lrlibrary")
MAX_LISTED = 200

FOUND, SEVERAL, TAKEN, NONE = "found", "several", "taken", "none"


@dataclass
class FileRec:
    id: int
    folder_id: int
    base: str
    ext: str
    camera: str | None        # file name when imported (from importHash), if known
    size: int | None          # bytes when imported
    mtime: int | None         # modification time Lightroom last saw (unix seconds)

    @property
    def name(self) -> str:
        return f"{self.base}.{self.ext}" if self.ext else self.base


@dataclass
class FileMove:
    file_id: int
    folder_id: int
    old_full: str             # where the catalog expects the file (after this change's folder moves)
    new_dir: str              # folder on disk where it was found, ends with /
    old_base: str
    old_ext: str
    new_base: str
    new_ext: str
    renamed: bool             # found under its camera name: Lightroom's name for it changes
    new_root_id: int | None = None   # Lightroom root holding new_dir; None = create one at new_root_path
    new_root_path: str = ""

    @property
    def new_full(self) -> str:
        return self.new_dir + (f"{self.new_base}.{self.new_ext}" if self.new_ext else self.new_base)


@dataclass
class Match:
    rec: FileRec
    expected_dir: str
    status: str
    path: str | None = None
    renamed: bool = False
    note: str = ""


@dataclass
class Result:
    """What a search found for one group of missing photos."""
    file_moves: list[FileMove] = field(default_factory=list)
    folder_targets: dict[int, str] = field(default_factory=dict)  # folder id -> disk folder holding all its photos
    folder_target_files: int = 0
    found: int = 0            # same name, will be relinked
    renamed: int = 0          # camera name, relinked only if approved
    several: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    not_found: int = 0
    not_found_paths: list[str] = field(default_factory=list)
    listed: list[dict] = field(default_factory=list)   # preview: {"from", "to", "renamed"}
    claimed: set[str] = field(default_factory=set)      # lowercase paths of the files this result relinks

    @property
    def anything(self) -> bool:
        return bool(self.found or self.renamed or self.several or self.skipped)


def load_files(con) -> dict[int, list[FileRec]]:
    out: dict[int, list[FileRec]] = defaultdict(list)
    try:
        rows = con.execute("SELECT id_local, folder, baseName, extension, importHash, modTime FROM AgLibraryFile").fetchall()
    except Exception:
        rows = [(i, f, b, e, None, None) for i, f, b, e in con.execute("SELECT id_local, folder, baseName, extension FROM AgLibraryFile")]
    for fid, folder, base, ext, ih, mt in rows:
        camera = size = None
        if ih and ih.count(":") >= 2:
            parts = ih.split(":")
            camera = nfc(":".join(parts[1:-1])) or None
            try:
                size = int(float(parts[-1]))
            except ValueError:
                size = None
        mtime = int(mt + EPOCH) if isinstance(mt, (int, float)) else None
        out[folder].append(FileRec(fid, folder, nfc(base or ""), nfc(ext or ""), camera, size, mtime))
    return out


def load_stacks(con) -> dict[int, int]:
    """file id -> stack id, for photos that are in a Lightroom stack."""
    try:
        rows = con.execute("SELECT i.rootFile, s.stack FROM AgLibraryFolderStackImage s JOIN Adobe_images i ON i.id_local=s.image").fetchall()
    except Exception:
        return {}
    return {f: s for f, s in rows}


class Index:
    """Names of the files under a folder, walked once per scan and cached."""

    def __init__(self) -> None:
        self._scopes: dict[str, dict[str, list[str]]] = {}
        self._stat: dict[str, tuple[int, int] | None] = {}

    def names(self, scope: str) -> dict[str, list[str]]:
        if scope not in self._scopes:
            idx: dict[str, list[str]] = defaultdict(list)
            for d, dirs, files in os.walk(scope):
                dirs[:] = [x for x in dirs if not x.startswith(".") and not x.endswith(SKIP_DIR_SUFFIXES)]
                d = nfc(d)
                for fn in files:
                    if fn.startswith("."):
                        continue
                    fn = nfc(fn)
                    idx[fn.lower()].append(os.path.join(d, fn))
            self._scopes[scope] = idx
        return self._scopes[scope]

    def stat(self, path: str) -> tuple[int, int] | None:
        if path not in self._stat:
            try:
                st = os.stat(path)
                self._stat[path] = (st.st_size, int(st.st_mtime))
            except OSError:
                self._stat[path] = None
        return self._stat[path]


def _keys(rec: FileRec) -> list[tuple[str, bool]]:
    name = rec.name.lower()
    out = [(name, False)]
    short = DATE_PREFIX.sub("", rec.name).lower()
    if short != name:
        out.append((short, True))
    if rec.camera and rec.camera.lower() not in {k for k, _ in out}:
        out.append((rec.camera.lower(), True))
    return out


def _same(rec: FileRec, st: tuple[int, int], renamed: bool, strict_time: bool) -> bool:
    size_ok = rec.size is not None and st[0] == rec.size
    time_ok = rec.mtime is not None and abs(st[1] - rec.mtime) <= TIME_TOLERANCE
    if renamed:
        return size_ok and time_ok
    return time_ok or (size_ok and not strict_time)


def search(missing: list[tuple[FileRec, str]], scopes: list[str], index: Index,
           taken: set[str], strict_time: bool, claimed: set[str] = frozenset()) -> list[Match]:
    """missing: (photo, folder where the catalog expects it). taken: lowercase paths already catalogued.
    claimed: files that another row of the same preview already relinks."""
    out = []
    for rec, expected_dir in missing:
        hits: dict[str, bool] = {}
        for scope in scopes:
            names = index.names(scope)
            for key, renamed in _keys(rec):
                for p in names.get(key, ()):
                    if p in hits:
                        continue
                    st = index.stat(p)
                    if st and _same(rec, st, renamed, strict_time):
                        hits[p] = renamed
        free = [p for p in hits if p.lower() not in taken and p.lower() not in claimed]
        if len(free) == 1:
            out.append(Match(rec, expected_dir, FOUND, free[0], hits[free[0]]))
        elif len(free) > 1:
            out.append(Match(rec, expected_dir, SEVERAL, note=f"{len(free)} places"))
        elif hits:
            p = next(iter(hits))
            note = ("that file is already in the catalog" if p.lower() in taken
                    else "that file is already relinked for another photo in this preview")
            out.append(Match(rec, expected_dir, TAKEN, p, note=note))
        else:
            out.append(Match(rec, expected_dir, NONE))
    # one file on disk can only belong to one catalog entry
    users = defaultdict(list)
    for m in out:
        if m.status == FOUND:
            users[m.path].append(m)
    for ms in users.values():
        if len(ms) > 1:
            for m in ms:
                m.status, m.note = SEVERAL, "the same file matches several catalog entries"
    return out


def resolve(matches: list[Match], *, folder_files: dict[int, int], folder_paths: dict[int, str],
            subfolders: set[int], catalog_dirs: set[str], file_folder: dict[int, int],
            stacks: dict[int, int], disk_isdir, rel) -> Result:
    """Turn matches into catalog changes.

    folder_files: number of catalogued files per folder. folder_paths: where each folder is
    (after this change's folder moves). subfolders: folders with catalogued subfolders.
    catalog_dirs: lowercase full paths of every catalog folder. rel: shortens a path for display.
    """
    res = Result()

    # A missing folder whose photos all turned up together in one folder that Lightroom does not
    # know yet is relinked as a folder (nothing left behind), like Lightroom's "Find Missing Folder".
    by_folder: dict[int, list[Match]] = defaultdict(list)
    for m in matches:
        by_folder[m.rec.folder_id].append(m)
    used: set[str] = set()
    for fid, ms in by_folder.items():
        if len(ms) != folder_files.get(fid, -1) or fid in subfolders or disk_isdir(folder_paths[fid]):
            continue
        if any(m.status != FOUND or m.renamed for m in ms):
            continue
        dirs = {os.path.dirname(m.path) + "/" for m in ms}
        if len(dirs) != 1:
            continue
        d = dirs.pop()
        if d.lower() in catalog_dirs or d.lower() in used:
            continue
        res.folder_targets[fid] = d
        used.add(d.lower())

    def final_dir(file_id: int, moves: dict[int, str]) -> str:
        if file_id in moves:
            return moves[file_id]
        fid = file_folder.get(file_id)
        return res.folder_targets.get(fid) or folder_paths.get(fid, f"?{fid}")

    singles = {m.rec.id: m for m in matches if m.status == FOUND and m.rec.folder_id not in res.folder_targets}
    # stacks must stay together in one folder
    planned = {fid: os.path.dirname(m.path) + "/" for fid, m in singles.items()}
    members: dict[int, list[int]] = defaultdict(list)
    for file_id, s in stacks.items():
        members[s].append(file_id)
    split = set()
    for file_id in singles:
        s = stacks.get(file_id)
        if s is None:
            continue
        group = members[s]
        if any(singles.get(x) and singles[x].renamed for x in group) or len({final_dir(x, planned) for x in group}) > 1:
            split.update(x for x in group if x in singles)

    for m in sorted(matches, key=lambda m: (m.expected_dir, m.rec.name)):
        if m.rec.folder_id in res.folder_targets:
            res.found += 1
            res.folder_target_files += 1
            res.claimed.add(m.path.lower())
            entry = {"from": rel(m.expected_dir + m.rec.name), "to": rel(m.path), "renamed": False}
        elif m.status == FOUND and m.rec.id in split:
            res.skipped.append(f"{rel(m.expected_dir + m.rec.name)}: in a stack whose other photos would stay in another folder")
            continue
        elif m.status == FOUND:
            new_base, new_ext = _split(os.path.basename(m.path))
            res.file_moves.append(FileMove(
                m.rec.id, m.rec.folder_id, m.expected_dir + m.rec.name, os.path.dirname(m.path) + "/",
                m.rec.base, m.rec.ext, new_base if m.renamed else m.rec.base, new_ext if m.renamed else m.rec.ext, m.renamed))
            res.claimed.add(m.path.lower())
            if m.renamed:
                res.renamed += 1
            else:
                res.found += 1
            entry = {"from": rel(m.expected_dir + m.rec.name), "to": rel(m.path), "renamed": m.renamed}
        elif m.status == SEVERAL:
            res.several.append(f"{rel(m.expected_dir + m.rec.name)} ({m.note})")
            continue
        elif m.status == TAKEN:
            res.skipped.append(f"{rel(m.expected_dir + m.rec.name)}: {m.note} ({rel(m.path)})")
            continue
        else:
            res.not_found += 1
            res.not_found_paths.append(rel(m.expected_dir + m.rec.name))
            continue
        if len(res.listed) < MAX_LISTED:
            res.listed.append(entry)
    return res


def _split(filename: str) -> tuple[str, str]:
    base, dot, ext = filename.rpartition(".")
    return (base, ext) if dot and base else (filename, "")
