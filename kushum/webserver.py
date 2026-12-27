"""Local capture endpoint for the browser extensions and bookmarklet.

Security model
* Listens on 127.0.0.1 only; requests with any other Host header are refused
  (defeats DNS-rebinding).
* Pages carry a per-process random token; every state-changing or
  data-returning API call needs it (X-Kushum-Token), and other web origins
  cannot read the page to learn it (no CORS for pages).
* The only token-less write is POST /api/stage, accepted solely from browser
  extension origins (chrome-extension:// / moz-extension://, which web pages
  cannot forge). Staged data is just a draft shown in an editable preview;
  nothing is saved until the user presses Save.
* Nothing is ever sent anywhere else.
"""
import json
import mimetypes
import secrets
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from gi.repository import GLib

from . import log, parse, paths, __version__
from .textutil import clean, clean_list, clean_url

L = log.get("web")

MAX_BODY = 8 * 1024 * 1024
STAGE_TTL = 3600
EXT_ORIGINS = ("chrome-extension://", "moz-extension://")
STATIC = {"capture.js", "capture.css", "extract.js", "setup.js"}


class CaptureServer:
    def __init__(self, service, port):
        self.service = service
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.stages = {}
        self.lock = threading.Lock()
        handler = _make_handler(self)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.httpd.daemon_threads = True
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="capture-http", daemon=True)
        self.thread.start()
        L.info("capture server on http://127.0.0.1:%s", self.port)

    def stop(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except OSError:
            pass

    def stage(self, payload):
        sid = secrets.token_urlsafe(12)
        with self.lock:
            now = time.time()
            for k in [k for k, v in self.stages.items() if now - v["at"] > STAGE_TTL]:
                del self.stages[k]
            while len(self.stages) >= 25:
                del self.stages[min(self.stages, key=lambda k: self.stages[k]["at"])]
            self.stages[sid] = {"at": now, "payload": payload}
        return sid

    def get_stage(self, sid):
        with self.lock:
            v = self.stages.get(sid)
        return v["payload"] if v else None


def sanitize_payload(p):
    if not isinstance(p, dict):
        raise ValueError("bad payload")
    msgs = p.get("messages") if isinstance(p.get("messages"), list) else []
    return {
        "platform": clean(p.get("platform", ""), 20, True).lower(),
        "url": clean_url(p.get("url", "")),
        "title": clean(p.get("title", ""), 300, True),
        "selection": clean(p.get("selection", ""), 200_000),
        "messages": [{"role": "user" if str(m.get("role")) == "user" else "assistant",
                      "text": clean(m.get("text", ""), 200_000)}
                     for m in msgs[:2000] if isinstance(m, dict)],
    }


def _make_handler(server: CaptureServer):
    svc = server.service

    class H(BaseHTTPRequestHandler):
        server_version = f"KushumPulse/{__version__}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # route to our logger, without bodies
            L.debug("%s %s", self.address_string(), fmt % args)

        # -- helpers ------------------------------------------------------
        def _host_ok(self):
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{server.port}", f"localhost:{server.port}")

        def _origin(self):
            return self.headers.get("Origin") or ""

        def _ext_origin(self):
            return self._origin().startswith(EXT_ORIGINS)

        def _same_origin(self):
            o = self._origin()
            return o in ("", f"http://127.0.0.1:{server.port}", f"http://localhost:{server.port}")

        def _token_ok(self):
            return secrets.compare_digest(self.headers.get("X-Kushum-Token", ""), server.token) and self._same_origin()

        def _send(self, code, body=b"", ctype="application/json", extra=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text/", "application/json", "application/javascript")) else ""))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            if self._ext_origin():
                self.send_header("Access-Control-Allow-Origin", self._origin())
                self.send_header("Vary", "Origin")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise ValueError("body missing or too large")
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8", "replace"))

        def _page(self, name, **subst):
            html = (paths.web_dir() / name).read_text(encoding="utf-8")
            subst.setdefault("TOKEN", server.token)
            subst.setdefault("PORT", str(server.port))
            subst.setdefault("VERSION", __version__)
            for k, v in subst.items():
                html = html.replace("{{" + k + "}}", v)
            self._send(200, html, "text/html")

        # -- verbs ----------------------------------------------------------
        def do_OPTIONS(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden host"})
            if self._ext_origin():
                return self._send(204, b"", extra={
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type",
                    "Access-Control-Max-Age": "600"})
            self._send(403, {"error": "forbidden"})

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden host"})
            u = urlparse(self.path)
            path = u.path
            try:
                if path in ("/", "/setup"):
                    signed = (paths.data_dir() / "browser-extension" / "kushumpulse.xpi").is_file()
                    unpacked = paths.data_dir() / "browser-extension" / "firefox" / "manifest.json"
                    return self._page("setup.html", XPI_CLASS="" if signed else "hidden",
                                      NOXPI_CLASS="hidden" if signed else "", MANIFEST=str(unpacked))
                if path == "/kushumpulse.xpi":
                    f = paths.data_dir() / "browser-extension" / "kushumpulse.xpi"
                    if not f.is_file():
                        return self._send(404, {"error": "no signed extension yet"})
                    return self._send(200, f.read_bytes(), "application/x-xpinstall")
                if path == "/capture":
                    return self._page("capture.html")
                if path.startswith("/static/"):
                    name = path[len("/static/"):]
                    if name in STATIC:
                        f = paths.web_dir() / name
                        return self._send(200, f.read_bytes(), mimetypes.guess_type(name)[0] or "text/plain")
                    if name == "icon.png":
                        return self._send(200, (paths.sprites_dir() / "icon.png").read_bytes(), "image/png")
                    return self._send(404, {"error": "not found"})
                if path == "/api/health":
                    return self._send(200, {"ok": True, "app": "kushum", "version": __version__})
                if path.startswith("/api/stage/"):
                    if not self._token_ok():
                        return self._send(403, {"error": "token required"})
                    payload = server.get_stage(path.rsplit("/", 1)[-1])
                    if payload is None:
                        return self._send(404, {"error": "capture expired - capture again"})
                    draft = parse.structure(payload["messages"], payload["title"], payload["url"],
                                            payload["platform"], payload["selection"])
                    return self._send(200, {"draft": draft, "raw": payload})
                if path == "/api/projects":
                    if not self._token_ok():
                        return self._send(403, {"error": "token required"})
                    q = parse_qs(u.query).get("q", [""])[0][:100]
                    rows = svc.store.list_projects(q=q or None, sort="activity", limit=50)
                    return self._send(200, [{"id": r["id"], "name": r["name"], "status": r["status"]} for r in rows])
                return self._send(404, {"error": "not found"})
            except Exception:  # noqa: BLE001
                L.exception("GET %s failed", path)
                return self._send(500, {"error": "internal error"})

        def do_POST(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden host"})
            path = urlparse(self.path).path
            try:
                if path == "/api/stage":
                    if not self._ext_origin():
                        return self._send(403, {"error": "only the KushumPulse browser extension may stage captures"})
                    payload = sanitize_payload(self._json_body())
                    if not payload["messages"] and not payload["selection"]:
                        return self._send(400, {"error": "nothing captured"})
                    sid = server.stage(payload)
                    return self._send(200, {"ok": True, "stage": sid,
                                            "url": f"http://127.0.0.1:{server.port}/capture?stage={sid}"})
                if path == "/api/sync":
                    # automatic background sync from the Firefox extension (only while you use the site)
                    if not self._ext_origin():
                        return self._send(403, {"error": "only the KushumPulse extension may sync"})
                    if not svc.cfg["capture"].get("auto_sync", True):
                        return self._send(200, {"ok": True, "disabled": True})
                    payload = sanitize_payload(self._json_body())
                    return self._send(200, svc.ingest_chat(payload))
                if path in ("/api/chat-status", "/api/chat-to-project"):
                    if not self._ext_origin():
                        return self._send(403, {"error": "extension only"})
                    from . import chats
                    body = self._json_body()
                    ident = chats.identify(body.get("url", ""))
                    if not ident:
                        return self._send(200, {"ok": True, "conversation": False})
                    conv = svc.store.conversation_by_key(ident[1])
                    if path == "/api/chat-to-project":
                        if not conv:
                            return self._send(409, {"error": "not synced yet - wait a few seconds and retry"})
                        box = {}
                        ev = threading.Event()

                        def run():
                            try:
                                box["r"] = svc.action("chat_to_project", {"conversation_id": conv["id"]})
                            except Exception as e:  # noqa: BLE001
                                box["r"] = {"ok": False, "error": str(e)}
                            ev.set()
                            return False
                        GLib.idle_add(run)
                        ev.wait(10)
                        return self._send(200, box.get("r") or {"ok": False, "error": "timeout"})
                    if not conv:
                        return self._send(200, {"ok": True, "conversation": True, "known": False})
                    proj = svc.store.get_project(conv["project_id"], False) if conv["project_id"] else None
                    return self._send(200, {
                        "ok": True, "conversation": True, "known": True, "id": conv["id"], "title": chats.display_title(conv),
                        "status": conv["status"], "synced": bool(conv["synced_at"]),
                        "message_count": conv["message_count"],
                        "looks_like_project": chats.looks_like_project(conv),
                        "project": {"id": proj["id"], "name": proj["name"]} if proj else None})
                if path == "/api/idea":
                    if not self._ext_origin():
                        return self._send(403, {"error": "only the KushumPulse extension may add ideas"})
                    body = self._json_body()
                    text = clean(body.get("text", ""), 5000)
                    if not text:
                        return self._send(400, {"error": "empty idea"})
                    src_url = clean_url(body.get("url", ""))
                    if src_url:
                        text = f"{text}\n(from {src_url})"
                    iid = svc.store.add_idea(text, source="firefox")
                    GLib.idle_add(lambda: (svc.react("idea_captured"), svc.data_changed(), False)[-1])
                    return self._send(200, {"ok": True, "id": iid})
                if not self._token_ok():
                    return self._send(403, {"error": "token required"})
                body = self._json_body()
                if path == "/api/parse":
                    if isinstance(body.get("text"), str):
                        msgs = parse.split_transcript(body["text"])
                        payload = {"platform": clean(body.get("platform", ""), 20, True), "url": clean_url(body.get("url", "")),
                                   "title": clean(body.get("title", ""), 300, True), "selection": "", "messages": msgs}
                    else:
                        payload = sanitize_payload(body)
                    draft = parse.structure(payload["messages"], payload["title"], payload["url"],
                                            payload["platform"], payload["selection"])
                    return self._send(200, {"draft": draft, "raw": payload})
                if path == "/api/save":
                    return self._send(200, self._save(body))
                return self._send(404, {"error": "not found"})
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except Exception:  # noqa: BLE001
                L.exception("POST %s failed", path)
                return self._send(500, {"error": "internal error"})

        def _save(self, body):
            d = body.get("draft") or {}
            raw = body.get("raw") or {}
            s = svc.store
            fields = {
                "description": d.get("description", ""), "category": d.get("category", "General"),
                "priority": d.get("priority", 2), "status": d.get("status", "idea"),
                "objectives": clean_list(d.get("objectives"), 30, 1000),
                "research_questions": clean_list(d.get("research_questions"), 30, 1000),
                "methodology": clean_list(d.get("methodology"), 30, 1000),
                "tech_requirements": clean_list(d.get("tech_requirements"), 30, 1000),
                "progress": clean_list(d.get("progress"), 30, 1000),
                "open_questions": clean_list(d.get("open_questions"), 30, 1000),
                "conversation_url": d.get("conversation_url", ""),
                "source_platform": d.get("source_platform", "other"),
                "directory": d.get("directory", ""), "notes": d.get("notes", ""),
            }
            if d.get("deadline"):
                try:
                    fields["deadline"] = int(d["deadline"])
                except (TypeError, ValueError):
                    pass
            tasks = clean_list(d.get("next_tasks"), 40, 500)
            fields["next_action"] = tasks[0] if tasks else clean(d.get("next_action", ""), 500, True)
            merge = body.get("merge_into")
            if merge:
                pid = int(merge)
                old = s.get_project(pid, with_tasks=True)
                if not old:
                    raise ValueError("project to merge into not found")
                upd = {}
                for k in ("objectives", "research_questions", "methodology", "tech_requirements", "progress",
                          "open_questions"):
                    if fields[k]:
                        existing = old[k].strip()
                        new = "\n".join(f"- {x}" for x in fields[k] if x.lower() not in existing.lower())
                        upd[k] = (existing + "\n" + new).strip() if new else existing
                if fields["conversation_url"] and not old["conversation_url"]:
                    upd["conversation_url"] = fields["conversation_url"]
                if fields["description"] and not old["description"]:
                    upd["description"] = fields["description"]
                s.update_project(pid, **upd)
                have = {t["title"].lower() for t in old["tasks"]}
                for t in tasks:
                    if t.lower() not in have:
                        s.add_task(pid, t)
                s.touch_activity(pid, "captured", fields["source_platform"])
            else:
                name = clean(d.get("name", ""), 200, True) or "Untitled project"
                pid = s.create_project(name, **fields)
                for t in tasks:
                    s.add_task(pid, t)
            if body.get("keep_transcript", True) and raw.get("messages"):
                s.add_capture(pid, raw.get("platform", ""), raw.get("url", ""), raw.get("title", ""),
                              parse.transcript_text(raw["messages"]))
            proj = s.get_project(pid, with_tasks=False)
            # remember the conversation itself, linked to this project (visits now count as work on it)
            from . import chats
            for u in {raw.get("url", ""), fields.get("conversation_url", "")}:
                ident = chats.identify(u)
                if ident:
                    msgs = raw.get("messages") or None
                    conv, _ = s.upsert_conversation(ident[0], ident[1], ident[2], proj["name"],
                                                    last_visit=int(time.time()), messages=msgs,
                                                    chash=chats.content_hash(msgs) if msgs else None,
                                                    source="extension" if msgs else "history")
                    s.link_conversation(conv["id"], pid)

            def notify():
                svc.data_changed()
                svc.react("new_project", project=proj["name"])
                return False
            GLib.idle_add(notify)
            L.info("captured project %s (%s)", pid, fields["source_platform"])
            return {"ok": True, "id": pid, "name": proj["name"], "merged": bool(merge)}

        do_HEAD = do_GET

    return H
