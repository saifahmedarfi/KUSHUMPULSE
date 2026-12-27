"""Logging: rotating file in ~/.local/state/kushum plus stderr (journald)."""
import logging
import logging.handlers
import sys

from . import paths

_configured = False


def setup(level=logging.INFO, to_stderr=True):
    global _configured
    if _configured:
        return logging.getLogger("kushum")
    paths.ensure_dirs()
    root = logging.getLogger("kushum")
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        fh = logging.handlers.RotatingFileHandler(paths.log_path(), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:
        pass
    if to_stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(sh)
    _configured = True
    return root


def get(name):
    return logging.getLogger(f"kushum.{name}")
