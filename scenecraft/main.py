"""Entry point: python -m scenecraft.main  (add --browser to open in a browser instead)."""
from __future__ import annotations

import os
import sys

from nicegui import app, ui

from scenecraft.app import pages, routine_page

# NiceGUI re-imports this module in a child process where sys.argv is not
# preserved, so the mode is carried through an environment variable.
if "--browser" in sys.argv:
    os.environ["SCENECRAFT_BROWSER"] = "1"


def main() -> None:
    pages.register()
    app.on_startup(routine_page.start_scheduler)  # routines run while the app is open
    native = os.environ.get("SCENECRAFT_BROWSER") != "1"
    ui.run(
        title="Scenecraft",
        native=native,
        window_size=(1280, 800),
        reload=False,
        port=int(os.environ.get("SCENECRAFT_PORT") or 8000),
        show=False,
        show_welcome_message=not native,
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
