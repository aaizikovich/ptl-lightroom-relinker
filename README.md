<h1 align="center">PTL Lightroom Relinker</h1>

<p align="center">
  <b>A free Mac app that relinks missing folders and photos in Adobe Photoshop Lightroom Classic,<br>
  all at once, instead of one folder at a time.</b>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#how-to-use-it">How to use it</a> ·
  <a href="#how-it-keeps-your-catalog-safe">Safety</a> ·
  <a href="#things-to-know">Things to know</a> ·
  <a href="#run-it-from-the-source-code">From source</a> ·
  <a href="https://go.pierretlambert.com/muninn-coffee">Buy me a coffee ☕️</a>
</p>

<p align="center">
  <img src="docs/screens/preview.png" width="80%" alt="The preview: every missing project, where it was found, and how many photos are there">
</p>

> **Lightroom Classic only.** It works with Lightroom Classic catalogs (`.lrcat` files), on a Mac. It does not work with the cloud-based Lightroom app, which has no catalog file.

## Why

You move finished projects from your working drive to an archive drive, and Lightroom Classic greys them out with a question mark. A drive dies, you restore it onto a new drive with another name, and every folder in your catalog goes missing. Lightroom can fix that, but one folder at a time, with a lot of clicking, and it's easy to point a folder at the wrong place.

PTL Lightroom Relinker finds where every missing project went, shows you a preview, and relinks all the ones you pick in one go. It also finds photos you moved around inside a project, such as a subfolder you renamed in the Finder.

## What it does

- **Finds your moved projects.** It looks for each missing project folder on the drives you tick, with the same name at the same place from the top of the drive, and checks that the photos are really there.
- **Finds photos that changed folder.** A missing photo is found when a file in the project has the same name and the same date (or, for files renamed at import, the camera's file name plus the same date and size). Details below.
- **Handles a drive that died or was replaced.** Pick the old drive, even though it isn't connected, and the new drive its projects now live on.
- **Shows everything before it changes anything.** The preview lists every project, where it was found, and how many photos are there.
- **Never touches your photos.** Only the catalog's links change. Files are never moved, renamed or edited.
- **Can be undone.** It backs up the catalog first, writes a change log, and has an Undo button.

## Install

1. Download the `.dmg` from the [latest release](../../releases/latest).
2. Open it and drag **PTL Lightroom Relinker** into Applications.
3. Open it from Applications. The app is signed with an Apple Developer ID and notarized by Apple, so it opens like any other app. The first time you scan, macOS asks to let it read your drives: click Allow, or it finds nothing on them.

It needs macOS 12 Monterey or newer, on Apple Silicon or Intel. Nothing else to install: the app carries its own copy of Python.

## How to use it

1. **Quit Lightroom Classic.** The app refuses to change a catalog while Lightroom is open.
2. **Open PTL Lightroom Relinker** and pick your catalog. It lists the ones in `Pictures/Lightroom Catalogs`; *Choose…* opens any other.
3. **Pick the drives.** *Moved from* is where Lightroom still looks (for example your working SSD, or a drive that died). *Moved to* is where the projects are now (your archive drives). *+ Add a folder…* adds an archive folder that isn't a whole drive. Each project is looked for at the same place it had on the old drive: if Lightroom looked for `Working SSD/Clients/Wedding`, it looks for `Clients/Wedding` at the top of each archive drive or folder you tick.
4. **Scan and preview.** Nothing changes yet. Each missing project gets a status:
   - **Ready**: found with the same name, every photo there. Ticked for you.
   - **Some files missing**: found, but some photos aren't where the catalog expects them. Photos found elsewhere in the project are relinked with it (*+N found elsewhere*); the others stay missing in Lightroom, as they are now. Open *Details* to see which.
   - **All found**: like the above, with every missing photo found elsewhere in the project.
   - **Photos found elsewhere**: the folders are where Lightroom expects them, but some photos are now in another folder. Only those photos are relinked.
   - **Choose a drive**: found on more than one drive. Pick one.
   - **Conflict**: the new location is already listed in the catalog (a duplicate folder). Fix that one in Lightroom.
   - **Not found**: not on the drives you ticked. Tick *Also search the whole archive drives* to look deeper (slower).
5. **Tick what you want and click Relink selected.**
6. **Open Lightroom.** The folders are back.

<p align="center">
  <img src="docs/screens/drives.png" width="80%" alt="Step 1 and 2: the catalog, the drive Lightroom still looks at, and the archive drives">
</p>

### Photos found elsewhere

<p align="center">
  <img src="docs/screens/found-elsewhere.png" width="80%" alt="Details of a project whose photos now sit in another folder: each photo and where it was found">
</p>

Size alone is never enough to say two files are the same photo: many cameras write RAW files of identical size, and burst shots share the same second. So a missing photo only counts as found when a file has the same name and date (inside the project folder, the same name and size is enough, because Lightroom changes a JPEG's size when it writes metadata into it), or the camera's file name with the same date and size. Camera-name matches have their own tickbox in *Details*, off by default, because Lightroom's name for those photos changes to the name on disk.

A photo is relinked only if it's found in exactly one place, the file isn't already in the catalog, no other row of the preview uses it, and it isn't in a stack whose other photos would stay behind. Everything else is listed in *Details* and left alone. Folders left empty stay listed as missing; you can remove them in Lightroom.

## How it keeps your catalog safe

When you click **Relink selected**, it:

1. Refuses to run if Lightroom is open, the catalog is locked, or the catalog changed since the preview.
2. Checks every selected project against the drives again, and skips anything that changed since the preview.
3. Backs up the catalog to `Relink Backups/`, next to the catalog (an instant copy on APFS drives).
4. Makes every change in one transaction, then checks that photo, virtual copy, develop setting, collection and keyword counts didn't change and that every relinked folder and photo resolves to its new path. Any problem cancels the whole change.
5. Runs SQLite's integrity check, and puts the backup back if it fails.
6. Writes a change log (`.csv` and `.json`) next to the backup.

### Undo

The app lists the previous relinks of the selected catalog, each with an **Undo** button. Undo puts the folders and photos back where they pointed before, after another backup. Anything you changed in Lightroom since then is left alone.

You can also restore a backup by hand: quit Lightroom and replace the catalog with the backup file. Backups are full catalog copies, so delete old ones from `Relink Backups/` now and then.

## Things to know

- **Lightroom Classic only, Mac only.** Windows paths work differently; a Windows version may come later.
- **Tested with Lightroom Classic 16** (catalog version 1504001). For other versions it shows a warning and asks you to confirm before relinking. The tables it changes have stayed the same for many versions, but check the preview carefully.
- **It edits the catalog file directly.** Lightroom's plug-in SDK has no way to relink folders, so this is the only way to do it in bulk. That's why it backs up first and works only while Lightroom is closed.
- **Projects are matched by folder name and place.** A project renamed or put somewhere else on the archive is only found photo by photo, with the whole-drive search.
- **Not affiliated with Adobe.** Adobe, Lightroom and Photoshop are trademarks of Adobe Inc.

## Run it from the source code

You need Python 3.9 or newer (macOS asks to install it the first time you type `python3` in Terminal). Then:

```bash
git clone https://github.com/commandantp/ptl-lightroom-relinker.git
cd ptl-lightroom-relinker
python3 -m lrc_relink
```

The app's page opens in your browser. Or double-click `Lightroom Relinker.command`.

From the command line:

```bash
python3 -m lrc_relink scan "/path/to/Catalog.lrcat" --source "/Volumes/Working SSD" --dest "/Volumes/Archive 1"
```

prints the preview and changes nothing. Add `--whole-drive` for the whole-drive search.

```bash
python3 -m lrc_relink undo "/path/to/Catalog.lrcat" "/path/to/Relink Backups/<name> relink.json"
```

### Try it on a demo catalog

```bash
python3 tools/make_demo.py /tmp/relinker-demo
LRC_RELINK_DEMO=/tmp/relinker-demo python3 -m lrc_relink
```

builds a small fake catalog and fake drives, so you can try every status without going near your own catalog. In the demo, "Old Drive" died and its projects were restored onto "Archive 2": pick it as the *Moved from* drive to see that case.

### Tests

```bash
python3 -m unittest discover -s tests
```

### Build the app

The app is a small Swift window (`app/Sources`) around the same Python code, with its own Python inside. With Xcode's command line tools installed:

```bash
app/package.sh
```

builds the app for Apple Silicon and Intel and puts it in a `.dmg` in `app/build/dist/`. With a Developer ID certificate in your keychain and a `notarytool` profile, it also signs and notarizes it; without them, you get an app that runs on your own Mac. See the comments at the top of the script.

## Contributing

Bug reports and pull requests are welcome. If a scan shows something wrong, open an issue with what the preview said and what you expected. Please never attach your catalog: it holds the names and paths of all your photos.

## License

[GPL-3.0](LICENSE). Made by Pierre T. Lambert, with love ❤️
