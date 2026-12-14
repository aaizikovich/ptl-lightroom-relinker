"""Find missing folders, match them on archive drives, and work out the catalog change.

Nothing in this module writes anything: it only reads the catalog and lists
folders on disk. The result is the preview ("dry run") the user approves.

Unit of work: a "project" is the topmost missing directory above a missing
catalog folder (for example /Volumes/Working SSD/2023-03-Iceland/). Every
catalog folder at or below it moves together, so its subfolders keep their
structure and nothing is left behind on the old drive.

Moved photos (see moved.py) are looked for in three places:
  - a project that is only partly on the archive: inside its archive folder;
  - a project folder that is still where Lightroom expects it but has missing photos
    (for example a subfolder renamed after an earlier relink): inside that folder;
  - optionally, a project with no folder of the same name anywhere: on the whole archive drives.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field

from . import catalog as catalog_mod
from . import moved
from .catalog import Catalog, CatalogSnapshot, Folder, mount_point, nfc, with_slash

READY = "ready"            # match found, every catalogued file is on the archive
PARTIAL = "partial"        # match found, some catalogued files or subfolders are not there
AMBIGUOUS = "ambiguous"    # found on more than one destination: the user must pick
CONFLICT = "conflict"      # destination already listed in the catalog: never relinked here
UNSUPPORTED = "unsupported"
NOT_FOUND = "not_found"
MOVED = "moved"            # folders stay; some missing photos were found elsewhere

MAX_LISTED = 200  # missing files listed per project


@dataclass
class Move:
    folder_id: int
    old_root_id: int
    old_path: str
    old_full: str
    new_full: str
    new_root_id: int | None      # None = a root that will be created at new_root_path
    new_root_path: str
    new_path: str


@dataclass
class RootUpdate:
    root_id: int
    old_path: str
    new_path: str


@dataclass
class Option:
    """One possible destination for a project, fully evaluated."""
    destination: str          # full destination folder of the project
    base: str                 # the destination the user selected (drive or folder)
    status: str
    verified: int
    total: int
    missing_files: list[str] = field(default_factory=list)
    missing_dirs: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    note: str = ""
    moves: list[Move] = field(default_factory=list)
    root_updates: list[RootUpdate] = field(default_factory=list)
    # moved photos
    file_moves: list[moved.FileMove] = field(default_factory=list)
    moved: list[dict] = field(default_factory=list)       # preview list {"from", "to", "renamed"}
    moved_found: int = 0          # found under the same name (relinked with the project)
    moved_folder_files: int = 0   # of those, photos whose whole folder is relinked
    moved_renamed: int = 0        # found under the camera name (relinked only if ticked)
    moved_several: list[str] = field(default_factory=list)
    moved_several_count: int = 0
    moved_skipped: list[str] = field(default_factory=list)
    moved_skipped_count: int = 0
    moved_not_found: int = 0      # missing photos found nowhere
    moved_searched: bool = False


@dataclass
class Item:
    key: str                  # the missing project folder, full path on the source drive
    label: str                # its path relative to the source, e.g. 2023-03-00-Iceland
    source_drive: str
    folders: int
    files: int
    status: str
    options: list[Option] = field(default_factory=list)
    folder_ids: list[int] = field(default_factory=list)

    def option(self, destination: str | None) -> Option | None:
        if destination is None and len(self.options) == 1:
            return self.options[0]
        return next((o for o in self.options if o.destination == destination), None)


@dataclass
class ScanResult:
    catalog: str
    mtime: float
    size: int
    items: list[Item]
    offline: list[dict]       # roots on drives that are not connected
    sources: list[str]
    destinations: list[str]
    whole_drive: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        for it in d["items"]:
            it.pop("folder_ids")
            for o in it["options"]:
                o.pop("moves")
                o.pop("root_updates")
                o.pop("file_moves")
        return d

    def item(self, key: str) -> Item | None:
        return next((i for i in self.items if i.key == key), None)


class _Disk:
    """Cached, read-only filesystem lookups."""

    def __init__(self) -> None:
        self._isdir: dict[str, bool] = {}
        self._names: dict[str, set[str] | None] = {}

    def isdir(self, p: str) -> bool:
        if p not in self._isdir:
            self._isdir[p] = os.path.isdir(p)
        return self._isdir[p]

    def names(self, p: str) -> set[str] | None:
        if p not in self._names:
            try:
                self._names[p] = {nfc(n).lower() for n in os.listdir(p)}
            except OSError:
                self._names[p] = None
        return self._names[p]


def _anchor(full: str, disk: _Disk) -> str:
    """Topmost missing directory above (or equal to) a missing folder."""
    mount = mount_point(full)
    anchor = full
    parent = with_slash(os.path.dirname(full.rstrip("/")))
    while parent != mount and len(parent) > len(mount) and not disk.isdir(parent):
        anchor = parent
        parent = with_slash(os.path.dirname(parent.rstrip("/")))
    return anchor


def connected_drives() -> list[str]:
    vol = catalog_mod.VOLUMES_DIR
    try:
        names = sorted(os.listdir(vol))
    except OSError:
        return []
    skip = {"Recovery", "Preboot", "VM", "Update", "com.apple.TimeMachine.localsnapshots"}
    return [f"{vol}{n}/" for n in names
            if not n.startswith(".") and n not in skip
            and not os.path.islink(f"{vol}{n}")  # "Macintosh HD" is a link to the startup disk
            and os.path.isdir(f"{vol}{n}")]


def scan(catalog: Catalog, sources: list[str] | None, destinations: list[str],
         whole_drive: bool = False, find_moved: bool = True) -> ScanResult:
    snap = catalog.snapshot()
    disk = _Disk()
    sources = [with_slash(nfc(s)) for s in (sources or [])]
    destinations = [with_slash(nfc(d)) for d in destinations]

    # A drive that isn't connected is left alone, unless it was picked as the source on purpose:
    # a drive that died or was replaced, whose projects now live on another drive.
    gone = {s for s in sources if s == mount_point(s) and s != "/" and not disk.isdir(s)}

    offline: dict[int, dict] = {}
    anchors: dict[str, list[Folder]] = {}
    for f in snap.folders.values():
        mount = mount_point(f.full_path)
        if not disk.isdir(mount) and mount not in gone:
            o = offline.setdefault(f.root_id, {"root": snap.roots[f.root_id].path, "folders": 0, "files": 0})
            o["folders"] += 1
            o["files"] += len(f.files)
            continue
        if disk.isdir(f.full_path):
            continue
        anchors.setdefault(_anchor(f.full_path, disk), []).append(f)

    items = []
    for anchor, folders in sorted(anchors.items()):
        if sources:
            src = next((s for s in sources if anchor.startswith(s) and anchor != s), None)
            if src is None:
                continue
        else:
            src = mount_point(anchor)
        relative = anchor[len(src):]
        item = Item(
            key=anchor,
            label=relative.rstrip("/"),
            source_drive=mount_point(anchor),
            folders=len(folders),
            files=sum(len(f.files) for f in folders),
            status=NOT_FOUND,
            folder_ids=[f.id for f in folders],
        )
        for base in destinations:
            dest = base + relative
            if dest != anchor and disk.isdir(dest):
                item.options.append(_evaluate(snap, disk, anchor, folders, dest, base))
        if len(item.options) == 1:
            item.status = item.options[0].status
        elif len(item.options) > 1:
            item.status = AMBIGUOUS
        items.append(item)

    if find_moved:
        ctx = _MovedSearch(catalog, snap, disk)
        for item in items:
            for opt in item.options:
                if opt.status == PARTIAL and not opt.root_updates:
                    _moved_in_option(ctx, item, opt)
        items = _moved_in_projects(ctx, items, sources, destinations)
        if whole_drive:
            scopes = [d for d in destinations if disk.isdir(d)]
            for item in items:
                if item.status == NOT_FOUND and scopes:
                    _moved_on_drives(ctx, item, scopes)

    return ScanResult(
        catalog=str(catalog.path),
        mtime=snap.mtime,
        size=snap.size,
        items=items,
        offline=sorted(offline.values(), key=lambda o: o["root"]),
        sources=sources,
        destinations=destinations,
        whole_drive=whole_drive,
    )


class _MovedSearch:
    """Everything the moved-photo search needs, loaded once per scan."""

    def __init__(self, catalog: Catalog, snap: CatalogSnapshot, disk: _Disk) -> None:
        con = catalog.open_readonly()
        try:
            self.files = moved.load_files(con)
            self.stacks = moved.load_stacks(con)
        finally:
            con.close()
        self.snap, self.disk, self.index = snap, disk, moved.Index()
        self.claimed: set[str] = set()   # files already relinked by an earlier row of this preview
        self.file_folder = {r.id: r.folder_id for recs in self.files.values() for r in recs}
        self.catalogued = {(f.full_path + n).lower() for f in snap.folders.values() for n in f.files}
        self.catalog_dirs = {f.full_path.lower() for f in snap.folders.values()}
        by_path = {(f.root_id, f.path_from_root): f.id for f in snap.folders.values()}
        self.subfolders = set()
        for f in snap.folders.values():
            if f.path_from_root:
                parent = os.path.dirname(f.path_from_root.rstrip("/"))
                pid = by_path.get((f.root_id, parent + "/" if parent else ""))
                if pid is not None:
                    self.subfolders.add(pid)

    def missing_in(self, folder: Folder, where: str) -> list[tuple[moved.FileRec, str]]:
        names = (self.disk.names(where) if self.disk.isdir(where) else None) or set()
        return [(r, where) for r in self.files.get(folder.id, []) if r.name.lower() not in names]

    def run(self, missing, scopes: list[str], strict_time: bool, override: dict[int, str], rel) -> moved.Result:
        taken = self.catalogued
        dirs = self.catalog_dirs
        if override:
            taken = taken | {(p + n).lower() for fid, p in override.items() for n in self.snap.folders[fid].files}
            dirs = dirs | {p.lower() for p in override.values()}
        matches = moved.search(missing, scopes, self.index, taken, strict_time, self.claimed)
        paths = {fid: override.get(fid, f.full_path) for fid, f in self.snap.folders.items()}
        res = moved.resolve(
            matches, folder_files={fid: len(f.files) for fid, f in self.snap.folders.items()},
            folder_paths=paths, subfolders=self.subfolders, catalog_dirs=dirs, file_folder=self.file_folder,
            stacks=self.stacks, disk_isdir=self.disk.isdir, rel=rel)
        self.claimed |= res.claimed
        return res

    def root_for(self, path: str, fallback: str) -> tuple[int | None, str]:
        root = _containing_root(self.snap, path, set())
        return (root.id, root.path) if root else (None, fallback)


def _rel_to(base: str):
    vol = catalog_mod.VOLUMES_DIR
    return lambda p: p[len(base):] if p.startswith(base) else (p[len(vol):] if p.startswith(vol) else p)


def _fill(opt: Option, res: moved.Result) -> None:
    opt.moved_searched = True
    opt.file_moves = res.file_moves
    opt.moved = res.listed
    opt.moved_found = res.found
    opt.moved_folder_files = res.folder_target_files
    opt.moved_renamed = res.renamed
    opt.moved_several, opt.moved_several_count = res.several[:MAX_LISTED], len(res.several)
    opt.moved_skipped, opt.moved_skipped_count = res.skipped[:MAX_LISTED], len(res.skipped)
    opt.moved_not_found = res.not_found
    opt.missing_files = res.not_found_paths[:MAX_LISTED]


def _moved_in_option(ctx: _MovedSearch, item: Item, opt: Option) -> None:
    """A partly matched project: look for its missing photos inside its archive folder."""
    override = {m.folder_id: m.new_full for m in opt.moves}
    missing = []
    for fid in item.folder_ids:
        missing += ctx.missing_in(ctx.snap.folders[fid], override[fid])
    if not missing:
        return
    rel = _rel_to(opt.destination)
    res = ctx.run(missing, [opt.destination], strict_time=False, override=override, rel=rel)
    for m in opt.moves:
        d = res.folder_targets.get(m.folder_id)
        if d:
            m.new_root_id, m.new_root_path = ctx.root_for(d, opt.base)
            m.new_full, m.new_path = d, d[len(m.new_root_path):]
    for fm in res.file_moves:
        fm.new_root_id, fm.new_root_path = ctx.root_for(fm.new_dir, opt.base)
    _fill(opt, res)


def _project_folder(path: str) -> str | None:
    mount = mount_point(path)
    if mount == "/":
        return None
    first = path[len(mount):].split("/")[0]
    return f"{mount}{first}/" if first else None


def _moved_in_projects(ctx: _MovedSearch, items: list[Item], sources: list[str], destinations: list[str]) -> list[Item]:
    """Missing photos in project folders that are still where Lightroom expects them."""
    covered = {fid for it in items if it.options for fid in it.folder_ids}
    mounts = None if not sources else {mount_point(p) for p in sources + destinations}
    groups: dict[str, list] = {}
    group_folders: dict[str, set[int]] = {}
    for f in ctx.snap.folders.values():
        if f.id in covered or not f.files:
            continue
        mount = mount_point(f.full_path)
        if (mounts is not None and mount not in mounts) or not ctx.disk.isdir(mount):
            continue
        proj = _project_folder(f.full_path)
        if proj is None or not ctx.disk.isdir(proj):
            continue
        miss = ctx.missing_in(f, f.full_path)
        if miss:
            groups.setdefault(proj, []).extend(miss)
            group_folders.setdefault(proj, set()).add(f.id)

    found_in: list[str] = []
    new_items = []
    for proj, miss in sorted(groups.items()):
        res = ctx.run(miss, [proj], strict_time=False, override={}, rel=_rel_to(proj))
        if not res.anything:
            continue
        mount = mount_point(proj)
        opt = Option(destination=proj, base=mount, status=MOVED, verified=0, total=len(miss))
        for fid, d in res.folder_targets.items():
            f = ctx.snap.folders[fid]
            rid, rpath = ctx.root_for(d, mount)
            opt.moves.append(Move(fid, f.root_id, f.path_from_root, f.full_path, d, rid, rpath, d[len(rpath):]))
        for fm in res.file_moves:
            fm.new_root_id, fm.new_root_path = ctx.root_for(fm.new_dir, mount)
        _fill(opt, res)
        new_items.append(Item(key="photos:" + proj, label=proj[len(mount):].rstrip("/"), source_drive=mount,
                              folders=len(group_folders[proj]), files=len(miss), status=MOVED, options=[opt],
                              folder_ids=sorted(group_folders[proj])))
        found_in.append(proj)
    # a missing subfolder inside one of these projects is now part of that project's row
    items = [it for it in items if not (it.status == NOT_FOUND and any(it.key.startswith(p) for p in found_in))]
    return sorted(items + new_items, key=lambda it: (it.source_drive, it.label))


def _moved_on_drives(ctx: _MovedSearch, item: Item, scopes: list[str]) -> None:
    """A project with no folder of the same name: search the whole archive drives for its photos."""
    missing = []
    for fid in item.folder_ids:
        f = ctx.snap.folders[fid]
        missing += [(r, f.full_path) for r in ctx.files.get(fid, [])]
    if not missing:
        return
    res = ctx.run(missing, scopes, strict_time=True, override={}, rel=_rel_to(item.key))
    if not res.anything:
        return

    def base_of(path: str) -> str:
        return max((s for s in scopes if path.startswith(s)), key=len, default=mount_point(path))

    opt = Option(destination="", base="", status=MOVED, verified=0, total=len(missing),
                 note="Found by searching the whole archive drives you selected.")
    for fid, d in res.folder_targets.items():
        f = ctx.snap.folders[fid]
        rid, rpath = ctx.root_for(d, base_of(d))
        opt.moves.append(Move(fid, f.root_id, f.path_from_root, f.full_path, d, rid, rpath, d[len(rpath):]))
    for fm in res.file_moves:
        fm.new_root_id, fm.new_root_path = ctx.root_for(fm.new_dir, base_of(fm.new_dir))
    _fill(opt, res)
    item.options = [opt]
    item.status = MOVED


def _containing_root(snap: CatalogSnapshot, full: str, exclude: set[int]):
    best = None
    for r in snap.roots.values():
        if r.id in exclude:
            continue
        if full.startswith(r.path) and (best is None or len(r.path) > len(best.path)):
            best = r
    return best


def _evaluate(snap: CatalogSnapshot, disk: _Disk, anchor: str, folders: list[Folder], dest: str, base: str) -> Option:
    opt = Option(destination=dest, base=base, status=READY, verified=0, total=sum(len(f.files) for f in folders))

    # Lightroom roots that sit entirely inside the missing project move as a whole.
    moving_roots = {r.id for r in snap.roots.values() if r.path.startswith(anchor)}
    for rid in moving_roots:
        r = snap.roots[rid]
        new_path = dest + r.path[len(anchor):]
        if _containing_root(snap, new_path, moving_roots):
            opt.status = UNSUPPORTED
            opt.note = (f"The Lightroom root folder {r.name} is itself missing and its new location is already "
                        "inside another root folder. Relink this one in Lightroom.")
            return opt
        opt.root_updates.append(RootUpdate(rid, r.path, new_path))

    existing = {(f.root_id, f.path_from_root) for f in snap.folders.values()}
    taken_by_moving = {(f.root_id, f.path_from_root) for f in folders}

    for f in sorted(folders, key=lambda x: x.full_path):
        new_full = dest + f.full_path[len(anchor):]
        rel = f.full_path[len(anchor):] or "(project folder)"

        # files on disk
        names = disk.names(new_full) if disk.isdir(new_full) else None
        if names is None:
            opt.missing_dirs.append(rel)
            for n in f.files:
                if len(opt.missing_files) < MAX_LISTED:
                    opt.missing_files.append(f.full_path[len(anchor):] + n)
        else:
            for n in f.files:
                if n.lower() in names:
                    opt.verified += 1
                elif len(opt.missing_files) < MAX_LISTED:
                    opt.missing_files.append(f.full_path[len(anchor):] + n)

        if f.root_id in moving_roots:
            continue  # the root's path changes; the row itself stays as it is

        root = _containing_root(snap, new_full, moving_roots)
        if root is None:
            new_root_id, new_root_path = None, base
        else:
            new_root_id, new_root_path = root.id, root.path
        new_path = new_full[len(new_root_path):]
        if new_root_id is not None and (new_root_id, new_path) in existing and (new_root_id, new_path) not in taken_by_moving:
            opt.conflicts.append(new_full)
        opt.moves.append(Move(f.id, f.root_id, f.path_from_root, f.full_path, new_full, new_root_id, new_root_path, new_path))

    if opt.conflicts:
        opt.status = CONFLICT
        opt.note = "Already listed in the catalog at the destination (a duplicate folder entry). Fix it in Lightroom."
    elif opt.missing_dirs or opt.verified < opt.total:
        opt.status = PARTIAL
    if any(m.new_root_id is None for m in opt.moves):
        opt.note = opt.note or f"{base} is not in the catalog yet: it will be added as a new drive folder."
    return opt
