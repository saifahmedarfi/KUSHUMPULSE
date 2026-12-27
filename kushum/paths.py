"""Filesystem locations (XDG based, overridable for tests)."""
import os
from pathlib import Path


def _xdg(var, default):
    v = os.environ.get(var)
    return Path(v) if v else Path.home() / default


def data_dir() -> Path:
    """Database, photo, sprites, backups."""
    v = os.environ.get("KUSHUM_DATA_DIR")
    return Path(v) if v else _xdg("XDG_DATA_HOME", ".local/share") / "kushum"


def config_dir() -> Path:
    v = os.environ.get("KUSHUM_CONFIG_DIR")
    return Path(v) if v else _xdg("XDG_CONFIG_HOME", ".config") / "kushum"


def state_dir() -> Path:
    """Logs."""
    v = os.environ.get("KUSHUM_STATE_DIR")
    return Path(v) if v else _xdg("XDG_STATE_HOME", ".local/state") / "kushum"


def app_dir() -> Path:
    """Where the installed code lives (the package's parent)."""
    return Path(__file__).resolve().parent.parent


def db_path() -> Path:
    return data_dir() / "kushum.db"


def config_path() -> Path:
    return config_dir() / "settings.json"


def backups_dir() -> Path:
    return data_dir() / "backups"


def sprites_dir() -> Path:
    """User sprites (regenerated when the photo changes); falls back to bundled."""
    user = data_dir() / "sprites"
    if (user / "base.png").exists():
        return user
    return app_dir() / "assets" / "sprites"


def photo_path() -> Path:
    user = data_dir() / "photo.png"
    if user.exists():
        return user
    return app_dir() / "assets" / "source" / "kushum.png"


def autostart_disabled_flag() -> Path:
    """When present, nothing starts KushumPulse automatically at login (read by the shell extension too)."""
    return config_dir() / "autostart-disabled"


def web_dir() -> Path:
    return Path(__file__).resolve().parent / "web"


def log_path() -> Path:
    return state_dir() / "kushum.log"


def ensure_dirs():
    for d in (data_dir(), config_dir(), state_dir(), backups_dir()):
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
