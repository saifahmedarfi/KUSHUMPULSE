#!/usr/bin/env python3
"""Version of a Firefox add-on package (.xpi / .zip).

    xpi_version.py FILE                 print its version ("" if unreadable)
    xpi_version.py --newer A B          print 1 if A's version >= B's (or B is missing), else 0
"""
import json
import sys
import zipfile


def version(path):
    try:
        with zipfile.ZipFile(path) as z:
            return tuple(int(x) for x in json.loads(z.read("manifest.json"))["version"].split("."))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return ()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--newer":
        print(1 if version(sys.argv[2]) and version(sys.argv[2]) >= version(sys.argv[3]) else 0)
    elif len(sys.argv) == 2:
        print(".".join(map(str, version(sys.argv[1]))))
    else:
        sys.exit(__doc__)
