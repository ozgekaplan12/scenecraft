"""Entry point for the packaged app (PyInstaller). NiceGUI's native window runs in a child process,
so multiprocessing needs freeze_support() before anything else."""
import multiprocessing

multiprocessing.freeze_support()

from scenecraft.main import main  # noqa: E402

if __name__ in {"__main__", "__mp_main__"}:
    main()
