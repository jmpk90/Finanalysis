"""Makes the release zip:  python tests/build.py 1.101 "31 Dec 2026"
"""
import pathlib, re, sys, zipfile
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from equitex import fingerprint

version, released = sys.argv[1:3]
assert re.fullmatch(r"1\.\d{3}", version), "Version must look like 1.XYZ"
files = {p.name: fingerprint(p) for p in sorted((ROOT / "equitex").glob("*.py")) if p.name != "__init__.py"}
init = ROOT / "equitex" / "__init__.py"
s = init.read_text()
s = re.sub(r'VERSION = ".*"', f'VERSION = "{version}"', s)
s = re.sub(r'RELEASED = ".*"', f'RELEASED = "{released}"', s)
s = re.sub(r"FILES = \{.*?\}", "FILES = {" + "".join(f'\n    "{k}": "{v}",' for k, v in files.items()) + "\n}", s, flags=re.S)
init.write_text(s)
for old in ROOT.glob("equitex-pro*.zip"): old.unlink()
out = ROOT / f"equitex-pro-{version}.zip"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted(ROOT.rglob("*")):
        if p.is_file() and not {".git", "__pycache__", ".pytest_cache"} & set(p.relative_to(ROOT).parts) and p.suffix != ".zip":
            z.write(p, p.relative_to(ROOT))
print(out.name, len(files) + 1, "app files")
