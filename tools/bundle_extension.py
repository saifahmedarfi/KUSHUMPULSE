#!/usr/bin/env python3
"""Bundle the shell extension's modules into one extension.js.

GNOME Shell caches ES modules by URL for the life of the shell process, so a
live reload (Looking Glass hot-swap or the extension's own Reload method) can
only refresh the top-level extension.js. Installing a single self-contained
extension.js means a live reload picks up *all* shell-side code.

  bundle_extension.py SRC_DIR OUT_DIR

Copies SRC_DIR to OUT_DIR and replaces extension.js with the bundle. Local
modules are inlined in dependency order; external imports (gi://, resource://)
are de-duplicated at the top. prefs.js runs in its own process and is copied
unchanged.
"""
import os
import re
import shutil
import sys

LOCAL_IMPORT = re.compile(r"^import\s+.*?\s+from\s+'\./([\w-]+)\.js';\s*$")
EXT_IMPORT = re.compile(r"^import\s+.*?\s+from\s+'(gi://|resource://)[^']+';\s*$")
EXPORT_DECL = re.compile(r"^export\s+(?!default\b)((?:async\s+)?function|const|let|class)\b")


def deps_of(src, name):
    with open(os.path.join(src, f"{name}.js")) as f:
        return [m.group(1) for line in f if (m := LOCAL_IMPORT.match(line))]


def order(src, entry="extension"):
    seen, out = set(), []

    def visit(n):
        if n in seen:
            return
        seen.add(n)
        for d in deps_of(src, n):
            visit(d)
        out.append(n)
    visit(entry)
    return out


def bundle(src):
    mods = order(src)
    externals, bodies = [], []
    for name in mods:
        with open(os.path.join(src, f"{name}.js")) as f:
            lines = f.read().split("\n")
        body = []
        for line in lines:
            if LOCAL_IMPORT.match(line):
                continue
            if EXT_IMPORT.match(line):
                if line.strip() not in externals:
                    externals.append(line.strip())
                continue
            if line.startswith("import "):
                raise SystemExit(f"{name}.js: unsupported import form: {line}")
            if name != "extension":
                line = EXPORT_DECL.sub(r"\1", line)
                if line.startswith("export "):
                    raise SystemExit(f"{name}.js: unsupported export form: {line}")
            body.append(line)
        bodies.append(f"// ---- {name}.js " + "-" * max(4, 60 - len(name)) + "\n" + "\n".join(body).strip() + "\n")
    # two modules importing the same name from different places would clash
    names = {}
    for line in externals:
        for n in re.findall(r"import\s+(?:\*\s+as\s+)?\{?([\w\s,]+)\}?\s+from", line):
            for part in n.split(","):
                part = part.strip()
                if part and part in names and names[part] != line:
                    raise SystemExit(f"import name clash: {part}")
                names[part] = line
    head = "// KushumPulse shell extension (bundled by tools/bundle_extension.py; edit the modules in\n" \
           "// gnome-extension/, not this file).\n"
    return head + "\n".join(externals) + "\n\n" + "\n".join(bodies)


def main():
    src, out = sys.argv[1], sys.argv[2]
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(src, out, ignore=shutil.ignore_patterns("*.compiled", ".*"))
    code = bundle(src)
    for name in order(src):
        if name != "extension":
            os.remove(os.path.join(out, f"{name}.js"))
    with open(os.path.join(out, "extension.js"), "w") as f:
        f.write(code)
    print(f"bundled {', '.join(order(src))} -> {out}/extension.js")


if __name__ == "__main__":
    main()
