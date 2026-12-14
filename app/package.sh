#!/bin/sh
# Builds the PTL Lightroom Relinker that anyone can download and open: the app with its own
# Python inside, for Apple Silicon and Intel, signed with the Developer ID of this Mac,
# notarized by Apple, in a disk image to drag to Applications.
#
#   app/package.sh
#
# Makes app/build/dist/PTL Lightroom Relinker.app and app/build/dist/PTL-Lightroom-Relinker-<version>.dmg
# (with its SHA-256 beside it). Nothing is published.
#
# Signing: the "Developer ID Application" certificate of this Mac's keychain, or the identity
# named in RELINKER_SIGN_IDENTITY. With none, the app is signed for this Mac only and the disk
# image is named ...-not-notarized.dmg.
#
# Notarizing: the notarytool profile named in RELINKER_NOTARY_PROFILE (muninn-notary if not
# given). It is made once, with an app-specific password of the Apple ID:
#   xcrun notarytool store-credentials <profile> --apple-id <apple id> --team-id <team id>
# RELINKER_SKIP_NOTARIZE=1 signs without sending anything to Apple (a trial build).
set -eu
cd "$(dirname "$0")"
. packaging/deps.env

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ../lrc_relink/__init__.py)
CACHE=build/cache
STAGE=build/stage
DIST=build/dist
NAME="PTL Lightroom Relinker"
APP="$DIST/$NAME.app"
C="$APP/Contents"
LIB="lib/python$PYTHON_MINOR"
VOLUME="$NAME"
BUNDLE_ID=com.pierretlambert.lightroom-relinker
NOTARY="${RELINKER_NOTARY_PROFILE:-muninn-notary}"

say() { printf '\n== %s\n' "$*"; }
fail() { printf '\n!! %s\n' "$*" >&2; exit 1; }

[ -n "$VERSION" ] || fail "No __version__ in lrc_relink/__init__.py."
if pgrep -f "^$PWD/$C/MacOS/PTLLightroomRelinker" >/dev/null 2>&1; then
    fail "The app of build/dist is open. Quit it, then run this again."
fi
[ -e "/Volumes/$VOLUME" ] && fail "A disk named \"$VOLUME\" is mounted. Eject it, then run this again."

# ---- Who signs ------------------------------------------------------------------------
IDENTITY="${RELINKER_SIGN_IDENTITY:-$(security find-identity -v -p codesigning \
    | sed -n 's/.*"\(Developer ID Application: [^"]*\)".*/\1/p' | head -n 1)}"
case "$IDENTITY" in "Developer ID Application:"*) NOTARIZE=1 ;; *) NOTARIZE=0 ;; esac
[ "${RELINKER_SKIP_NOTARIZE:-0}" = 1 ] && NOTARIZE=0
[ -z "$IDENTITY" ] && echo "No Developer ID Application certificate on this Mac: the app is signed for this Mac only."
# What people download is made from what is committed, nothing else.
if [ "$NOTARIZE" = 1 ] && [ "${RELINKER_ALLOW_DIRTY:-0}" != 1 ] \
        && [ -n "$(git status --porcelain -- .. 2>/dev/null)" ]; then
    git status --short -- .. >&2
    fail "These files are not committed. Commit them (or set RELINKER_ALLOW_DIRTY=1 for a trial)."
fi

# ---- 1. The window, for Apple Silicon and Intel -------------------------------------
say "Building the window"
swift build -c release --arch arm64 --arch x86_64
BIN=$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)

# ---- 2. Python, downloaded once and checked -----------------------------------------
fetch() {   # file address sha256
    mkdir -p "$CACHE"
    if [ ! -f "$CACHE/$1" ] || [ "$(shasum -a 256 "$CACHE/$1" | cut -d' ' -f1)" != "$3" ]; then
        say "Downloading $1"
        curl -fL --retry 3 -o "$CACHE/$1.part" "$2"
        mv "$CACHE/$1.part" "$CACHE/$1"
    fi
    got=$(shasum -a 256 "$CACHE/$1" | cut -d' ' -f1)
    if [ "$got" != "$3" ]; then
        rm -f "$CACHE/$1"
        fail "$1 is not the file that was checked (SHA-256 $got). Nothing was built."
    fi
}
pbs_url() { echo "$PYTHON_URL_BASE/$(echo "$1" | sed 's/+/%2B/g')"; }
fetch "$PYTHON_ARM64_FILE" "$(pbs_url "$PYTHON_ARM64_FILE")" "$PYTHON_ARM64_SHA256"
fetch "$PYTHON_X86_64_FILE" "$(pbs_url "$PYTHON_X86_64_FILE")" "$PYTHON_X86_64_SHA256"

# ---- 3. One Python for both kinds of Mac --------------------------------------------
say "Preparing Python $PYTHON_VERSION"
rm -rf "$STAGE"
mkdir -p "$STAGE/arm64" "$STAGE/x86_64" "$STAGE/python/lib" "$STAGE/dynload"
tar -xzf "$CACHE/$PYTHON_ARM64_FILE" -C "$STAGE/arm64"
tar -xzf "$CACHE/$PYTHON_X86_64_FILE" -C "$STAGE/x86_64"
cp -R "$STAGE/arm64/python/$LIB" "$STAGE/python/lib/"
# What the relinker never uses: the Tk windows, IDLE, pip, the demos, the build files.
(
    cd "$STAGE/python/$LIB"
    rm -rf idlelib tkinter turtledemo turtle.py ensurepip pydoc_data __phello__ \
        "config-$PYTHON_MINOR-darwin" site-packages/*
    rm -f lib-dynload/_tkinter.* lib-dynload/_xxtestfuzz.* lib-dynload/xxsubtype.* \
        lib-dynload/_curses*.* lib-dynload/readline.*
)
# The code of Python goes where macOS expects code (Contents/MacOS and Contents/Frameworks),
# each file made of its Apple Silicon and its Intel version. The rest stays a library.
for so in "$STAGE/python/$LIB/lib-dynload/"*.so; do
    name=$(basename "$so")
    lipo -create "$STAGE/arm64/python/$LIB/lib-dynload/$name" \
        "$STAGE/x86_64/python/$LIB/lib-dynload/$name" -output "$STAGE/dynload/$name"
done
rm -rf "$STAGE/python/$LIB/lib-dynload"
lipo -create "$STAGE/arm64/python/bin/python$PYTHON_MINOR" \
    "$STAGE/x86_64/python/bin/python$PYTHON_MINOR" -output "$STAGE/relinker-engine"
code=$(find "$STAGE/python" -type f -exec file {} + | grep "Mach-O" || true)
[ -z "$code" ] || fail "Code was left among the library of Python: $code"

# ---- 4. The app ---------------------------------------------------------------------
say "Putting the app together"
rm -rf "$DIST"
mkdir -p "$C/MacOS" "$C/Resources/app" "$C/Frameworks/python-lib-dynload"
cp "$BIN/PTLLightroomRelinker" "$C/MacOS/PTLLightroomRelinker"
cp "$STAGE/relinker-engine" "$C/MacOS/relinker-engine"
cp "$STAGE/dynload/"*.so "$C/Frameworks/python-lib-dynload/"
ditto "$STAGE/python" "$C/Resources/python"
ln -s "../../../../Frameworks/python-lib-dynload" "$C/Resources/python/$LIB/lib-dynload"
rsync -a --exclude '__pycache__' ../lrc_relink "$C/Resources/app/"
cp Resources/AppIcon.icns packaging/THIRD-PARTY-NOTICES.txt "$C/Resources/"
cp ../LICENSE "$C/Resources/LICENSE.txt"
cat > "$C/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>$NAME</string>
    <key>CFBundleDisplayName</key><string>$NAME</string>
    <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
    <key>CFBundleExecutable</key><string>PTLLightroomRelinker</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$(git rev-list --count HEAD 2>/dev/null || echo 1)</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>LSApplicationCategoryType</key><string>public.app-category.photography</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSPrincipalClass</key><string>NSApplication</string>
    <key>NSHumanReadableCopyright</key><string>Made by Pierre T. Lambert. Free software under the GPL-3.0. Not affiliated with Adobe.</string>
    <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
    <key>NSRemovableVolumesUsageDescription</key>
    <string>The relinker looks on your drives for the folders and photos your Lightroom Classic catalog is missing.</string>
    <key>NSNetworkVolumesUsageDescription</key>
    <string>The relinker looks on your drives for the folders and photos your Lightroom Classic catalog is missing.</string>
    <key>NSDocumentsFolderUsageDescription</key>
    <string>The relinker reads your Lightroom Classic catalog and looks for its missing folders.</string>
    <key>NSDesktopFolderUsageDescription</key>
    <string>The relinker reads your Lightroom Classic catalog and looks for its missing folders.</string>
    <key>NSDownloadsFolderUsageDescription</key>
    <string>The relinker reads your Lightroom Classic catalog and looks for its missing folders.</string>
</dict>
</plist>
PLIST
plutil -lint "$C/Info.plist" >/dev/null

engine() {   # the engine as the app starts it (startEngine in main.swift)
    env -i HOME="$HOME" PATH="/usr/bin:/bin:/usr/sbin:/sbin" PYTHONHOME="$C/Resources/python" \
        PYTHONPATH="$C/Resources/app" PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 "$@"
}
# Compiled once here, so the engine starts fast and never writes inside the signed app.
engine "$C/MacOS/relinker-engine" -m compileall -q -j0 --invalidation-mode unchecked-hash \
    "$C/Resources/python/$LIB" "$C/Resources/app"
CHECK='import sqlite3, platform, lrc_relink, lrc_relink.server
print("  relinker", lrc_relink.__version__, "on", platform.machine(), "with SQLite", sqlite3.sqlite_version)'
engine "$C/MacOS/relinker-engine" -c "$CHECK"
for f in "$C/MacOS/"* "$C/Frameworks/python-lib-dynload/"*.so; do
    archs=" $(lipo -archs "$f") "
    case "$archs" in *" arm64 "*) ;; *) fail "$(basename "$f") has no Apple Silicon code:$archs" ;; esac
    case "$archs" in *" x86_64 "*) ;; *) fail "$(basename "$f") has no Intel code:$archs" ;; esac
done
echo "  every piece of code made for Apple Silicon and Intel"

# ---- 5. Signing, from the inside out -----------------------------------------------
say "Signing${IDENTITY:+ as $IDENTITY}"
xattr -cr "$APP"
chmod -R u+rwX,go+rX,go-w "$APP"
case "$IDENTITY" in "Developer ID Application:"*) STAMP=--timestamp ;; *) STAMP=--timestamp=none ;; esac
sign() {
    if [ -n "$IDENTITY" ]; then
        codesign --force "$STAMP" --options runtime --sign "$IDENTITY" "$@"
    else
        codesign --force --sign - "$@"
    fi
}
sign "$C/Frameworks/python-lib-dynload/"*.so
sign --identifier "$BUNDLE_ID.engine" "$C/MacOS/relinker-engine"
sign "$APP"
codesign --verify --deep --strict "$APP"
echo "  signature checked"

notarize() {   # file to send
    say "Notarizing $(basename "$1") (Apple answers in a few minutes)"
    out=$(xcrun notarytool submit "$1" --keychain-profile "$NOTARY" --wait --output-format json) \
        || fail "notarytool could not send the file: $out"
    status=$(printf '%s' "$out" | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))')
    if [ "$status" != "Accepted" ]; then
        id=$(printf '%s' "$out" | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("id",""))')
        xcrun notarytool log "$id" --keychain-profile "$NOTARY" >&2 || true
        fail "Apple did not accept $(basename "$1"): $status"
    fi
    echo "  accepted"
}
if [ "$NOTARIZE" = 1 ]; then
    xcrun notarytool history --keychain-profile "$NOTARY" >/dev/null 2>&1 \
        || fail "No notarytool profile \"$NOTARY\" on this Mac. See the top of this script."
    ditto -c -k --keepParent "$APP" "$STAGE/app.zip"
    notarize "$STAGE/app.zip"
    xcrun stapler staple "$APP"
fi

# ---- 6. The disk image --------------------------------------------------------------
say "Making the disk image"
if [ "$NOTARIZE" = 1 ]; then DMG="$DIST/PTL-Lightroom-Relinker-$VERSION.dmg"; else DMG="$DIST/PTL-Lightroom-Relinker-$VERSION-not-notarized.dmg"; fi
SRC="$STAGE/dmg"
mkdir -p "$SRC"
ditto "$APP" "$SRC/$NAME.app"
ln -s /Applications "$SRC/Applications"
hdiutil create -quiet -ov -volname "$VOLUME" -srcfolder "$SRC" -fs APFS -format ULMO "$DMG"
if [ -n "$IDENTITY" ]; then
    codesign --force "$STAMP" --sign "$IDENTITY" "$DMG"
fi
if [ "$NOTARIZE" = 1 ]; then
    notarize "$DMG"
    xcrun stapler staple "$DMG"
fi

# ---- 7. What macOS will say -------------------------------------------------------
say "Checking"
hdiutil verify -quiet "$DMG" && echo "  disk image verified"
if [ "$NOTARIZE" = 1 ]; then
    spctl --assess --type execute "$APP" && echo "  Gatekeeper opens the app"
    spctl --assess --type open --context context:primary-signature "$DMG" && echo "  Gatekeeper opens the disk image"
    xcrun stapler validate -q "$DMG" && echo "  notarization ticket stapled"
else
    echo "  not notarized: macOS will refuse to open it on another Mac"
fi
( cd "$DIST" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256" )
echo
echo "Made $DMG ($(du -h "$DMG" | cut -f1 | tr -d ' '))"
