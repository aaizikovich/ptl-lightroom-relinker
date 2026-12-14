"""Build a small demo catalog and fake drives, to try PTL Lightroom Relinker without touching a real catalog.

    python3 tools/make_demo.py /tmp/relinker-demo
    LRC_RELINK_DEMO=/tmp/relinker-demo python3 -m lrc_relink

The demo folder holds a Lightroom Classic-like catalog (only the tables the relinker uses) and empty
"photo" files on fake drives. Projects were moved from "Working SSD" to "Archive 1" and "Archive 2",
and "Old Drive" died; its projects were restored onto "Archive 2". The preview shows every status.
"""

import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

EPOCH = 978307200  # Lightroom counts time from 2001-01-01
SHOT = 1_717_000_000

SCHEMA = """
CREATE TABLE Adobe_variablesTable (id_local INTEGER PRIMARY KEY, id_global UNIQUE NOT NULL, name, type NOT NULL DEFAULT '', value NOT NULL DEFAULT '');
CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, id_global UNIQUE NOT NULL, absolutePath UNIQUE NOT NULL DEFAULT '', name NOT NULL DEFAULT '', relativePathFromCatalog);
CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, id_global UNIQUE NOT NULL, parentId INTEGER, pathFromRoot NOT NULL DEFAULT '', rootFolder INTEGER NOT NULL DEFAULT 0, visibility INTEGER);
CREATE UNIQUE INDEX index_AgLibraryFolder_rootFolderAndPath ON AgLibraryFolder( rootFolder, pathFromRoot );
CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, id_global UNIQUE NOT NULL, baseName NOT NULL DEFAULT '', errorMessage, errorTime,
    extension NOT NULL DEFAULT '', externalModTime, folder INTEGER NOT NULL DEFAULT 0, idx_filename NOT NULL DEFAULT '', importHash,
    lc_idx_filename NOT NULL DEFAULT '', lc_idx_filenameExtension NOT NULL DEFAULT '', md5, modTime, originalFilename NOT NULL DEFAULT '', sidecarExtensions);
CREATE UNIQUE INDEX index_AgLibraryFile_nameAndFolder ON AgLibraryFile( lc_idx_filename, folder );
CREATE TABLE Adobe_images (id_local INTEGER PRIMARY KEY, id_global UNIQUE NOT NULL, masterImage INTEGER, rootFile INTEGER NOT NULL DEFAULT 0);
CREATE TABLE AgLibraryFolderStackImage (id_local INTEGER PRIMARY KEY, collapsed INTEGER NOT NULL DEFAULT 0, image INTEGER NOT NULL DEFAULT 0, position NOT NULL DEFAULT '', stack INTEGER NOT NULL DEFAULT 0);
"""


class Demo:
    def __init__(self, base: Path):
        self.base = base
        self.vol = base / "Volumes"
        self.cat = base / "Lightroom Catalogs" / "Demo Catalog" / "Demo Catalog.lrcat"
        self.cat.parent.mkdir(parents=True)
        self.con = sqlite3.connect(self.cat)
        self.con.executescript(SCHEMA)
        self.next = 1000
        self.roots, self.folders = {}, {}

    def id(self):
        self.next += 1
        return self.next

    def root(self, drive):
        rid = self.id()
        self.con.execute("INSERT INTO AgLibraryRootFolder VALUES (?,?,?,?,NULL)", (rid, str(uuid.uuid4()).upper(), f"{self.vol}/{drive}/", drive))
        self.con.execute("INSERT INTO AgLibraryFolder (id_local,id_global,pathFromRoot,rootFolder) VALUES (?,?,'',?)", (self.id(), str(uuid.uuid4()).upper(), rid))
        self.roots[drive] = rid

    def catalog(self, drive, path, names):
        parts = path.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            sub = "/".join(parts[:i]) + "/"
            if (drive, sub) not in self.folders:
                fid = self.id()
                self.con.execute("INSERT INTO AgLibraryFolder (id_local,id_global,pathFromRoot,rootFolder) VALUES (?,?,?,?)",
                                 (fid, str(uuid.uuid4()).upper(), sub, self.roots[drive]))
                self.folders[(drive, sub)] = fid
        folder = self.folders[(drive, path.strip("/") + "/")]
        for n in names:
            b, e = n.rsplit(".", 1)
            fid = self.id()
            self.con.execute(
                """INSERT INTO AgLibraryFile (id_local,id_global,baseName,extension,folder,idx_filename,importHash,lc_idx_filename,
                   lc_idx_filenameExtension,modTime,originalFilename) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (fid, str(uuid.uuid4()).upper(), b, e, folder, n, f"{SHOT - EPOCH}:{n}:1", n.lower(), e.lower(), float(SHOT - EPOCH), n))
            self.con.execute("INSERT INTO Adobe_images VALUES (?,?,NULL,?)", (self.id(), str(uuid.uuid4()).upper(), fid))

    def disk(self, drive, path, names):
        d = self.vol / drive / path
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / n).write_text("x")
            os.utime(d / n, (SHOT, SHOT))

    def done(self):
        self.con.execute("INSERT INTO Adobe_variablesTable VALUES (1,?,'Adobe_entityIDCounter','',?)", (str(uuid.uuid4()), float(self.next + 1)))
        self.con.execute("INSERT INTO Adobe_variablesTable VALUES (2,?,'Adobe_DBVersion','','1504001')", (str(uuid.uuid4()),))
        self.con.commit()
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.close()
        Path(str(self.cat) + "-wal").unlink(missing_ok=True)


def photos(prefix, start, count, ext="ARW"):
    return [f"{prefix}-DSC{n:05d}.{ext}" for n in range(start, start + count)]


def build(base: Path) -> Demo:
    d = Demo(base)
    for drive in ("Working SSD", "Archive 1", "Old Drive"):
        d.root(drive)
    for drive in ("Working SSD", "Archive 1", "Archive 2"):
        (d.vol / drive).mkdir(parents=True, exist_ok=True)

    def both(path, names, drive="Archive 1", on_disk=None):
        d.catalog("Working SSD", path, names)
        d.disk(drive, path, names if on_disk is None else on_disk)

    # Ready: moved to Archive 1 as they were
    both("2024-03-Iceland Road Trip/Photos/RAW", photos("20240312", 1001, 48))
    both("2024-03-Iceland Road Trip/Photos/Selects", photos("20240312", 1001, 12, "JPG"))
    both("2024-05-Lisbon Weekend/Photos/RAW", photos("20240518", 2001, 36))
    both("2024-07-Studio Portraits/RAW", photos("20240704", 3001, 64))
    # Some files missing: 3 photos deleted on the archive
    both("2024-06-Garden Wedding/RAW", photos("20240622", 4001, 120), on_disk=photos("20240622", 4001, 117))
    # All found: a subfolder flattened in the Finder
    d.catalog("Working SSD", "2024-08-Japan/Photos/RAW/Day 1", photos("20240803", 5001, 20))
    d.catalog("Working SSD", "2024-08-Japan/Photos/RAW/Day 2", photos("20240804", 5101, 20))
    d.disk("Archive 1", "2024-08-Japan/Photos/RAW", photos("20240803", 5001, 20) + photos("20240804", 5101, 20))
    # Choose a drive: copied to both archives
    both("2024-09-Patagonia/RAW", photos("20240914", 6001, 30))
    d.disk("Archive 2", "2024-09-Patagonia/RAW", photos("20240914", 6001, 30))
    # Not found anywhere
    d.catalog("Working SSD", "2024-10-Family Weekend/RAW", photos("20241012", 7001, 18))
    # Still on the working drive: nothing to do
    d.catalog("Working SSD", "2024-11-Product Shoot/RAW", photos("20241105", 8001, 24))
    d.disk("Working SSD", "2024-11-Product Shoot/RAW", photos("20241105", 8001, 24))
    # Photos found elsewhere: already archived, then a subfolder renamed in the Finder
    d.catalog("Archive 1", "2023-12-Norway/Photos/2023_12_02", photos("20231202", 9001, 15))
    d.catalog("Archive 1", "2023-12-Norway/Photos/2023_12_03", photos("20231203", 9101, 15))
    d.disk("Archive 1", "2023-12-Norway/Photos/2023-12-02", photos("20231202", 9001, 15))
    d.disk("Archive 1", "2023-12-Norway/Photos/2023_12_03", photos("20231203", 9101, 15))
    # A drive that died, restored onto Archive 2
    for path, names in (("2022-07-Morocco/RAW", photos("20220709", 1101, 40)),
                        ("2022-09-Scotland/RAW", photos("20220917", 1201, 52))):
        d.catalog("Old Drive", path, names)
        d.disk("Archive 2", path, names)
    d.done()
    (base / "settings.json").write_text(json.dumps({
        "catalog": str(d.cat), "sources": [f"{d.vol}/Working SSD/"],
        "destinations": [f"{d.vol}/Archive 1/", f"{d.vol}/Archive 2/"]}, indent=2))
    return d


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tools/make_demo.py <empty folder for the demo>")
    base = Path(sys.argv[1]).expanduser().resolve()
    if base.exists() and any(base.iterdir()):
        sys.exit(f"{base} is not empty. Give a new or empty folder.")
    base.mkdir(parents=True, exist_ok=True)
    build(base)
    print(f"Demo ready in {base}. Open it with:\n\n  LRC_RELINK_DEMO=\"{base}\" python3 -m lrc_relink\n")


if __name__ == "__main__":
    main()
