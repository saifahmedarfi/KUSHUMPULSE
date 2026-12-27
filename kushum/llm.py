"""Optional local-LLM message flavour (Ollama-compatible API on loopback only).

Disabled by default. Only the short reminder line and the project name are
sent, and only to 127.0.0.1/localhost, never to an external service.
"""
import json
import threading
import urllib.request

from . import log

L = log.get("llm")


def rephrase_async(cfg, personality, message, project_name, callback):
    lc = cfg["llm"]
    if not lc["enabled"]:
        callback(message)
        return

    def run():
        out = message
        try:
            prompt = (f"You are a {personality} pet cat companion. Rewrite this reminder in one short sentence "
                      f"(max 14 words), keep any project name exactly: \"{message}\"")
            body = json.dumps({"model": lc["model"], "prompt": prompt, "stream": False,
                               "options": {"num_predict": 40, "temperature": 0.8}}).encode()
            req = urllib.request.Request(lc["endpoint"] + "/api/generate", data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=4) as r:
                txt = json.loads(r.read().decode()).get("response", "").strip().strip('"')
            if 3 < len(txt) < 160 and (not project_name or project_name in txt):
                out = txt
        except Exception as e:  # noqa: BLE001 - optional feature, never fatal
            L.info("local LLM unavailable, using template (%s)", e)
        callback(out)

    threading.Thread(target=run, daemon=True).start()
