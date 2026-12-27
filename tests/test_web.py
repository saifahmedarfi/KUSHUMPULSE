"""Capture server security + end-to-end capture flow (real HTTP on loopback)."""
import http.client
import json
import socket

import pytest

from kushum import db


class FakeService:
    def __init__(self, store):
        self.store = store
        self.changed = 0

    def data_changed(self):
        self.changed += 1

    def react(self, *a, **k):
        pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def server(store):
    from kushum.webserver import CaptureServer
    port = free_port()
    srv = CaptureServer(FakeService(store), port)
    srv.start()
    yield srv
    srv.stop()


def req(srv, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    h = {"Host": f"127.0.0.1:{srv.port}"}
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    try:
        return r.status, json.loads(raw), r
    except ValueError:
        return r.status, raw.decode(), r


PAYLOAD = {"platform": "claude", "url": "https://claude.ai/chat/xyz", "title": "Lab notebook app - Claude",
           "messages": [{"role": "user", "text": "Help me plan a lab notebook app"},
                        {"role": "assistant", "text": "## Next steps\n- Sketch the UI\n- Pick SQLite"}]}


def test_rejects_foreign_host_and_origin(server):
    st, _, _ = req(server, "GET", "/api/health", headers={"Host": "evil.example:80"})
    assert st == 403                                              # DNS rebinding blocked
    st, _, _ = req(server, "POST", "/api/stage", PAYLOAD, headers={"Origin": "https://evil.example"})
    assert st == 403                                              # web pages cannot stage
    st, _, _ = req(server, "POST", "/api/save", {"draft": {"name": "x"}})
    assert st == 403                                              # token required
    st, _, _ = req(server, "POST", "/api/save", {"draft": {"name": "x"}},
                   headers={"X-Kushum-Token": server.token, "Origin": "https://evil.example"})
    assert st == 403                                              # token + foreign origin still refused
    st, _, _ = req(server, "GET", "/api/projects")
    assert st == 403


def test_extension_capture_flow(server, store):
    origin = "chrome-extension://abcdefghijklmnop"
    st, body, resp = req(server, "POST", "/api/stage", PAYLOAD, headers={"Origin": origin})
    assert st == 200 and resp.getheader("Access-Control-Allow-Origin") == origin
    sid = body["stage"]
    st, page, _ = req(server, "GET", f"/capture?stage={sid}")
    assert st == 200 and server.token in page
    st, data, _ = req(server, "GET", f"/api/stage/{sid}", headers={"X-Kushum-Token": server.token})
    assert st == 200
    draft = data["draft"]
    assert draft["name"] == "Lab notebook app" and draft["next_tasks"] == ["Sketch the UI", "Pick SQLite"]
    draft["priority"] = 3
    st, res, _ = req(server, "POST", "/api/save", {"draft": draft, "raw": data["raw"], "keep_transcript": True},
                     headers={"X-Kushum-Token": server.token, "Origin": f"http://127.0.0.1:{server.port}"})
    assert st == 200 and res["ok"]
    p = store.get_project(res["id"])
    assert p["source_platform"] == "claude" and p["priority"] == 3
    assert [t["title"] for t in p["tasks"]] == ["Sketch the UI", "Pick SQLite"]
    assert p["conversation_url"] == "https://claude.ai/chat/xyz"
    assert store.list_captures(res["id"])
    # merge a second capture into the same project: no duplicate tasks
    st, res2, _ = req(server, "POST", "/api/save", {"draft": dict(draft, next_tasks=["Pick SQLite", "Write tests"]),
                                                    "raw": {}, "merge_into": res["id"]},
                      headers={"X-Kushum-Token": server.token})
    assert res2["merged"]
    assert [t["title"] for t in store.get_project(res["id"])["tasks"]] == ["Sketch the UI", "Pick SQLite", "Write tests"]


def test_paste_parse(server):
    st, data, _ = req(server, "POST", "/api/parse", {"text": "User: idea\nAssistant: ## Goals\n- Ship v1"},
                      headers={"X-Kushum-Token": server.token})
    assert st == 200 and data["draft"]["objectives"] == ["Ship v1"]


def test_static_and_csp(server):
    st, body, resp = req(server, "GET", "/static/extract.js")
    assert st == 200 and "kushum: 1" in body
    assert "frame-ancestors 'none'" in resp.getheader("Content-Security-Policy")
    st, _, _ = req(server, "GET", "/static/../service.py")
    assert st == 404
