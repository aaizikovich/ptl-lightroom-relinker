#!/bin/zsh
# Double-click to run PTL Lightroom Relinker from the source code, in your browser.
cd "$(dirname "$0")"
exec /usr/bin/env python3 -m lrc_relink
