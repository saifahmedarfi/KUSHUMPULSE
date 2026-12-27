"""`kushum` command line: service entry point, quick actions and `doctor`."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

from . import (BUS_NAME, EXTENSION_UUID, INTERFACE, OBJECT_PATH, __version__, backup, config, db, log, paths)

SERVICE_UNIT = "kushum-pulse.service"


def _bus():
    from gi.repository import Gio
    return Gio.bus_get_sync(Gio.BusType.SESSION, None)


def call(method, *args, autostart=True, timeout=5000):
    from gi.repository import Gio, GLib
    sig = {"GetState": None, "GetPanel": None, "Ping": None, "Action": "(ss)"}[method]
    params = GLib.Variant(sig, args) if sig else None
    flags = Gio.DBusCallFlags.NONE if autostart else Gio.DBusCallFlags.NO_AUTO_START
    res = _bus().call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, method, params, GLib.VariantType("(s)"), flags,
                           timeout, None)
    return res.unpack()[0]


def action(name, /, **args):
    return json.loads(call("Action", name, json.dumps(args)))


def backend_running():
    try:
        call("Ping", autostart=False, timeout=2000)
        return True
    except Exception:  # noqa: BLE001
        return False


def _systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def _quit_flag():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "kushum-quit")


def extension_info():
    from gi.repository import Gio, GLib
    try:
        r = _bus().call_sync("org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions",
                             "org.gnome.Shell.Extensions", "GetExtensionInfo", GLib.Variant("(s)", (EXTENSION_UUID,)),
                             GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 3000, None)
        return r.unpack()[0]
    except Exception as e:  # noqa: BLE001
        return {"_dbus_error": str(e)}


EXT_STATES = {1: "ENABLED", 2: "DISABLED", 3: "ERROR", 4: "OUT OF DATE", 5: "DOWNLOADING", 6: "INITIALIZED",
              7: "DISABLING", 8: "ENABLING", 99: "UNINSTALLED"}


def cmd_doctor(a):
    ok = True

    def line(good, label, detail=""):
        nonlocal ok
        ok = ok and good
        print(f"  {'✔' if good else '✘'} {label}{(' - ' + detail) if detail else ''}")

    print(f"KushumPulse {__version__} doctor")
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
        line(True, "GTK4 + Libadwaita available")
    except Exception as e:  # noqa: BLE001
        line(False, "GTK4 + Libadwaita", str(e))
    store = db.Store()
    integ = store.integrity_ok()
    line(integ, "database integrity", str(store.path))
    if not integ and a.fix:
        bks = backup.list_backups()
        if bks:
            backup.restore(store, bks[0])
            print(f"    restored from {bks[0].name}")
    cfg = config.load()
    line(True, "settings valid", str(paths.config_path()))
    line((paths.sprites_dir() / "base.png").exists(), "cat sprites", str(paths.sprites_dir()))
    st = _systemctl("is-active", SERVICE_UNIT).stdout.strip()
    line(st == "active", "backend service", st)
    if st != "active" and a.fix:
        try:
            os.unlink(_quit_flag())
        except OSError:
            pass
        _systemctl("restart", SERVICE_UNIT)
        time.sleep(1.5)
        print("    restarted:", _systemctl("is-active", SERVICE_UNIT).stdout.strip())
    line(backend_running(), "backend answers on D-Bus")
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{cfg['capture']['port']}/api/health", timeout=2) as r:
            line(r.status == 200, "capture server", f"http://127.0.0.1:{cfg['capture']['port']}")
    except Exception as e:  # noqa: BLE001
        line(False, "capture server", str(e))
    info = extension_info()
    if "_dbus_error" in info:
        line(False, "GNOME Shell extension", info["_dbus_error"])
    else:
        state = int(info.get("state", 0)) if info else 0
        name = EXT_STATES.get(state, "NOT FOUND" if not info else str(state))
        good = state == 1
        detail = name
        if state in (0, 99) or not info:
            detail = "not loaded yet - log out and back in once after installing"
            print(f"  … GNOME Shell extension - {detail}")
            detail = None
        elif state == 3:
            detail = f"ERROR: {info.get('error', '')}"
        elif state == 4:
            detail = "OUT OF DATE for this GNOME version - reinstall KushumPulse to update metadata"
        if detail is not None:
            line(good, "GNOME Shell extension", detail)
        if a.fix and state == 2:
            subprocess.run(["gnome-extensions", "enable", EXTENSION_UUID])
            print("    enabled extension")
        if a.fix and state == 4:
            print("    " + _allow_shell_version(info.get("path", "")))
    print("\nAll good! 🐾" if ok else "\nSome checks failed. Run `kushum doctor --fix` to attempt repairs.")
    return 0 if ok else 1


def _allow_shell_version(ext_path):
    """Recovery after a GNOME upgrade: declare the running major version in the
    installed extension's metadata so GNOME tries to load it (after re-login)."""
    try:
        out = subprocess.run(["gnome-shell", "--version"], capture_output=True, text=True, timeout=10).stdout
        major = out.strip().split()[-1].split(".")[0]
        meta_path = os.path.join(ext_path, "metadata.json")
        with open(meta_path) as f:
            meta = json.load(f)
        if major not in meta.get("shell-version", []):
            meta.setdefault("shell-version", []).append(major)
            with open(meta_path, "w") as f:
                json.dump(meta, f, indent=2)
        return f"marked the extension as compatible with GNOME {major}; log out and back in to try it"
    except Exception as e:  # noqa: BLE001
        return f"could not update extension metadata: {e}"


def cmd_status(a):
    if not backend_running():
        print("Backend is not running. Start it with: kushum start")
        return 1
    s = json.loads(call("GetState"))
    print(f"{s['companion_name']} ({s['personality']}) - mood: {s['mood']}")
    print(f"  “{s['title']}”")
    print(f"  {s['subtitle']}")
    print(f"  unread reminders: {s['unread']}")
    if s.get("session"):
        print(f"  working on: {s['session']['project_name']}")
    return 0


def cmd_list(a):
    store = db.Store()
    rows = store.list_projects(q=a.query, sort=a.sort, include_archived=a.all)
    for p in rows:
        print(f"[{p['id']:>3}] {db.STATUS_LABELS[p['status']]:<11} P{p['priority']}  {p['name']}"
              + (f"  → {p['first_task']}" if p["first_task"] else ""))
    if not rows:
        print("No projects yet. Add one with: kushum add \"My project\"")
    return 0


def _write_or_dbus(name, /, **kw):
    if backend_running():
        r = action(name, **kw)
        if not r.get("ok"):
            print("error:", r.get("error"))
            return None
        return r
    return None


def cmd_add(a):
    kw = {"name": a.name, "priority": a.priority, "status": a.status}
    if a.dir:
        kw["directory"] = os.path.abspath(os.path.expanduser(a.dir))
    if a.description:
        kw["description"] = a.description
    if a.url:
        kw["conversation_url"] = a.url
    r = _write_or_dbus("add_project", **kw)
    if r is None:
        store = db.Store()
        name = kw.pop("name")
        pid = store.create_project(name, **kw)
    else:
        pid = r["id"]
    print(f"Created project {pid}")
    return 0


def cmd_idea(a):
    text = " ".join(a.text)
    if _write_or_dbus("capture_idea", text=text) is None:
        db.Store().add_idea(text)
    print("Idea saved 🐾")
    return 0


def cmd_simple(name, **kw):
    r = action(name, **kw)
    print(json.dumps(r, indent=2) if not r.get("ok") else "ok")
    return 0 if r.get("ok") else 1


def cmd_start_service(a):
    try:
        os.unlink(_quit_flag())
    except OSError:
        pass
    r = _systemctl("start", SERVICE_UNIT)
    if r.returncode != 0:
        print(r.stderr.strip())
        return 1
    print("KushumPulse backend started.")
    return 0


def cmd_set_photo(a):
    src = os.path.abspath(os.path.expanduser(a.path))
    if not os.path.isfile(src):
        print("File not found")
        return 1
    try:
        from PIL import Image
        Image.open(src).verify()
    except Exception as e:  # noqa: BLE001
        print("Not a readable image:", e)
        return 1
    paths.ensure_dirs()
    dst = paths.data_dir() / "photo.png"
    from PIL import Image
    Image.open(src).convert("RGBA").save(dst)
    out = paths.data_dir() / "sprites"
    tool = paths.app_dir() / "tools" / "make_sprites.py"
    argv = [sys.executable, str(tool), str(dst), str(out)]
    if a.geometry:
        argv += ["--geometry", a.geometry]
    elif not a.keep_face_edits:
        argv += ["--plain"]
    r = subprocess.run(argv)
    if r.returncode == 0:
        print(f"Sprites written to {out}. The companion picks them up on its next refresh "
              "(toggle it from the panel menu or log out/in).")
        if backend_running():
            action("reload")
    return r.returncode


def cmd_reset_photo(a):
    for p in (paths.data_dir() / "photo.png",):
        if p.exists():
            p.unlink()
    shutil.rmtree(paths.data_dir() / "sprites", ignore_errors=True)
    print("Using the original Kushum photo again.")
    return 0


def cmd_companion(method):
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("io.github.kushum.Companion", "/io/github/kushum/Companion", "io.github.kushum.Companion1",
                      method, None, None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
        return 0
    except GLib.Error as e:
        print("The cat isn't on screen: the GNOME Shell extension isn't running "
              "(log out and back in once after installing).", f"({e.message})", file=sys.stderr)
        return 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kushum", description="KushumPulse")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("service", help="run the backend daemon (used by systemd)")
    sub.add_parser("status", help="show what the cat is thinking")
    d = sub.add_parser("doctor", help="check (and with --fix, repair) the installation")
    d.add_argument("--fix", action="store_true")
    ls = sub.add_parser("list", help="list projects")
    ls.add_argument("query", nargs="?")
    ls.add_argument("--sort", default="smart", choices=["smart", "name", "updated", "priority", "deadline", "activity", "status"])
    ls.add_argument("--all", action="store_true", help="include archived")
    ad = sub.add_parser("add", help="add a project")
    ad.add_argument("name")
    ad.add_argument("--dir")
    ad.add_argument("--description")
    ad.add_argument("--url")
    ad.add_argument("--priority", type=int, default=2, choices=[1, 2, 3, 4])
    ad.add_argument("--status", default="planned", choices=list(db.STATUSES))
    idea = sub.add_parser("idea", help="capture an idea")
    idea.add_argument("text", nargs="+")
    st = sub.add_parser("work", help="start working on a project")
    st.add_argument("id", type=int)
    sub.add_parser("stop", help="stop the current work session")
    tr = sub.add_parser("test-reminder", help="show a sample reminder now")
    tr.add_argument("--mood", default="attention")
    sub.add_parser("dashboard", help="open the dashboard")
    sub.add_parser("capture", help="open the quick-capture window")
    sub.add_parser("start", help="start the backend (after quitting)")
    sub.add_parser("quit", help="quit KushumPulse until next login")
    sub.add_parser("backup", help="make a database backup now")
    sub.add_parser("show", help="show the cat (if hidden)")
    sub.add_parser("hide", help="hide the cat (reminders continue as notifications)")
    sub.add_parser("panel", help="open or close the cat's panel")
    sp = sub.add_parser("set-photo", help="use a different cat photo")
    sp.add_argument("path")
    sp.add_argument("--geometry", help="JSON with eye/ear geometry for facial animation frames")
    sp.add_argument("--keep-face-edits", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("reset-photo", help="go back to the original photo")
    a = ap.parse_args(argv)

    if a.cmd == "service":
        from .service import main as svc_main
        return svc_main()
    log.setup(to_stderr=False)
    if a.cmd == "status":
        return cmd_status(a)
    if a.cmd == "doctor":
        return cmd_doctor(a)
    if a.cmd == "list":
        return cmd_list(a)
    if a.cmd == "add":
        return cmd_add(a)
    if a.cmd == "idea":
        return cmd_idea(a)
    if a.cmd == "work":
        return cmd_simple("start_project", id=a.id)
    if a.cmd == "stop":
        return cmd_simple("stop_session")
    if a.cmd == "test-reminder":
        return cmd_simple("test_reminder", mood=a.mood)
    if a.cmd == "dashboard":
        from .ui.dashboard import main as dmain
        return dmain([])
    if a.cmd == "capture":
        from .ui.dashboard import main as dmain
        return dmain(["--quick-capture"])
    if a.cmd == "start":
        return cmd_start_service(a)
    if a.cmd == "quit":
        if backend_running():
            action("quit")
        print("KushumPulse has quit for this session. Start again with `kushum start` or from the app menu.")
        return 0
    if a.cmd == "backup":
        p = backup.make_backup(db.Store(), config.load()["backup"]["keep"], "manual")
        print(p)
        return 0
    if a.cmd in ("show", "hide", "panel"):
        return cmd_companion({"show": "Show", "hide": "Hide", "panel": "TogglePanel"}[a.cmd])
    if a.cmd == "set-photo":
        return cmd_set_photo(a)
    if a.cmd == "reset-photo":
        return cmd_reset_photo(a)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
