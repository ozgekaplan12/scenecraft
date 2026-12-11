#!/usr/bin/env bash
# Builds dist/Scenecraft.app and dist/Scenecraft.dmg on macOS.   bash packaging/build_mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -q -e ".[dev]" pyinstaller
.venv/bin/python -m PyInstaller packaging/scenecraft.spec --noconfirm --clean
rm -f dist/Scenecraft.dmg
hdiutil create -volname "Scenecraft" -srcfolder dist/Scenecraft.app -ov -format UDZO dist/Scenecraft.dmg
echo "Ready: dist/Scenecraft.dmg"
# Note: an unsigned app needs "right-click → Open" on first launch. For distribution, add Apple Developer ID
# codesign + notarization (with secrets in CI).
