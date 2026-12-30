"""EQUITEX PRO. See README.md for what each file does."""
import hashlib
import pathlib

# 1.XYZ: X = major change, Y = minor change, Z = small fix
VERSION = "1.200"
RELEASED = "30 Dec 2026"
# Fingerprint of every file in this release, written by tests/build.py
FILES = {
    "app.py": "609afda772cd",
    "core.py": "ad2d8e058adf",
    "finance.py": "838176217acf",
    "funds.py": "6b8052b030cc",
    "market.py": "a16dee7c9ef2",
    "store.py": "d3c1053454f4",
    "ui.py": "df5bcfc1de63",
    "upload.py": "ac090da5dcc3",
}


def fingerprint(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]


def _mismatched():
    here, bad = pathlib.Path(__file__).parent, []
    for name, want in FILES.items():
        try:
            ok = fingerprint(here / name) == want
        except OSError:
            ok = False
        if not ok:
            bad.append(name)
    return bad


# Files that don't belong to this version: a sign of an upload that was only partly done.
WRONG_FILES = _mismatched()
