"""PTL Lightroom Relinker.

  python3 -m lrc_relink                       open the preview page in the browser
  python3 -m lrc_relink scan CATALOG --source /Volumes/SSD --dest /Volumes/ARCHIVE [--dest ...]
                                              print the dry run, change nothing
  python3 -m lrc_relink undo CATALOG LOG.json put back the folders of one relink
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, applier, planner, server
from .catalog import Catalog, CatalogError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lrc_relink", description="Relink missing folders and photos in Adobe Photoshop Lightroom Classic catalogs.")
    ap.add_argument("--version", action="version", version=f"PTL Lightroom Relinker {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="open the preview page (default)")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--until-stdin-closes", action="store_true", help=argparse.SUPPRESS)
    sc = sub.add_parser("scan", help="dry run: list what would be relinked")
    sc.add_argument("catalog")
    sc.add_argument("--source", action="append", default=[], help="source drive or folder (default: every connected drive)")
    sc.add_argument("--dest", action="append", required=True, help="archive drive or folder (repeatable)")
    sc.add_argument("--whole-drive", action="store_true", help="also search the whole archive drives for projects not found")
    u = sub.add_parser("undo", help="undo one relink using its change log")
    u.add_argument("catalog")
    u.add_argument("log")
    args = ap.parse_args(argv)

    try:
        if args.cmd in (None, "serve"):
            server.serve(getattr(args, "port", 0), not getattr(args, "no_browser", False),
                         getattr(args, "until_stdin_closes", False))
        elif args.cmd == "scan":
            cat = Catalog(args.catalog)
            cat.validate()
            res = planner.scan(cat, args.source or None, args.dest, whole_drive=args.whole_drive)
            counts: dict[str, int] = {}
            for it in res.items:
                counts[it.status] = counts.get(it.status, 0) + 1
                o = it.option(None)
                where = o.destination if o else ", ".join(x.destination for x in it.options) or "-"
                files = f"{o.verified}/{o.total}" if o else f"0/{it.files}"
                extra = ""
                if o and o.moved_searched:
                    extra = f"  found elsewhere: {o.moved_found}"
                    if o.moved_renamed:
                        extra += f", {o.moved_renamed} under camera name"
                    if o.moved_several_count:
                        extra += f", {o.moved_several_count} in several places"
                    if o.moved_skipped_count:
                        extra += f", {o.moved_skipped_count} skipped"
                print(f"{it.status:<11} {it.label:<45} files {files:<11} -> {where or '(whole drives)'}{extra}")
            for off in res.offline:
                print(f"{'offline':<11} {off['root']:<45} {off['folders']} folders, {off['files']} files (drive not connected)")
            print("\n" + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
        elif args.cmd == "undo":
            r = applier.undo(Catalog(args.catalog), args.log)
            print(f"Reverted {r['reverted']} folders and photos. Backup: {r['backup']}")
            for s_ in r["skipped"]:
                print("  skipped:", s_)
    except CatalogError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
