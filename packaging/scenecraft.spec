# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Windows and macOS.   Build:  pyinstaller packaging/scenecraft.spec --noconfirm
# Set SCENECRAFT_WITH_WHISPER=1 to also bundle faster-whisper (adds ~300 MB; subtitles then align to the real voice).
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
datas, binaries, hiddenimports = [], [], []

for pkg in ("nicegui", "playwright", "claude_agent_sdk", "imageio_ffmpeg", "keyring", "webview"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

datas += [(str(ROOT / "scenecraft" / "skills"), "scenecraft/skills"),
          (str(ROOT / "scenecraft" / "core" / "pipeline" / "live" / "runtime.py"), "scenecraft/core/pipeline/live")]
hiddenimports += collect_submodules("scenecraft") + collect_submodules("keyring.backends")
hiddenimports += ["engineio.async_drivers.asgi", "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
                  "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on"]
if sys.platform == "win32":
    hiddenimports += ["webview.platforms.edgechromium", "webview.platforms.winforms", "clr_loader", "pythonnet"]
elif sys.platform == "darwin":
    hiddenimports += ["webview.platforms.cocoa"]

excludes = ["tkinter", "pytest", "matplotlib"]
if os.environ.get("SCENECRAFT_WITH_WHISPER") == "1":
    for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "av", "tokenizers", "huggingface_hub"):
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
else:
    excludes += ["faster_whisper", "ctranslate2", "onnxruntime", "av"]

a = Analysis([str(ROOT / "packaging" / "launcher.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Scenecraft", console=False, icon=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Scenecraft")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Scenecraft.app", bundle_identifier="com.scenecraft.app",
                 info_plist={"NSHighResolutionCapable": True, "CFBundleShortVersionString": "0.1.0"})
