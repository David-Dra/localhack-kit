"""Vet Python packages before they go into requirements.txt: python tools/vet_deps.py NAME==VERSION [...]

Downloads the wheels (never runs setup.py: binary wheels only) with every dependency into a temp folder, nothing
is installed, then checks each file:
  1. its SHA-256 matches what PyPI publishes for that file;
  2. it adds no .pth file (code that runs at every Python start, a common malware trick);
  3. OSV (osv.dev) knows no vulnerability for that version;
  4. if `guarddog` is on PATH (pip install guarddog, in a separate venv), Datadog's malware heuristics: every
     `threat-*` finding is printed with its file and line so a human can read it.
Also prints each new package's project links and first release date: check the links point to the repo you expect
(typosquats copy names, not repos). Exit 1 on a hash mismatch, a .pth file or a known vulnerability.
Network: pypi.org, files.pythonhosted.org, api.osv.dev. Package names go to OSV; nothing about this repo does.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path


def _json(url: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def _name_version(wheel: Path) -> tuple[str, str]:
    name, version = wheel.name.split("-")[:2]
    return name.replace("_", "-").lower(), version


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="vet-") as tmp:
        out = Path(tmp)
        cmd = [sys.executable, "-m", "pip", "download", "--only-binary=:all:", "-q", "-d", str(out), *argv]
        if subprocess.run(cmd).returncode:
            print("pip download failed (a package without a wheel for this machine needs a manual review)")
            return 1
        wheels = sorted(out.glob("*.whl"))
        print(f"{len(wheels)} wheels downloaded (nothing installed)")

        for w in wheels:
            name, version = _name_version(w)
            meta = _json(f"https://pypi.org/pypi/{name}/{version}/json")
            sha = hashlib.sha256(w.read_bytes()).hexdigest()
            if not any(u["filename"] == w.name and u["digests"]["sha256"] == sha for u in meta["urls"]):
                problems.append(f"{w.name}: SHA-256 does not match PyPI")
            pth = [n for n in zipfile.ZipFile(w).namelist() if n.endswith(".pth")]
            if pth:
                problems.append(f"{w.name}: installs .pth file(s) {pth}")

        queries = [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in map(_name_version, wheels)]
        results = _json("https://api.osv.dev/v1/querybatch", {"queries": queries})["results"]
        for q, r in zip(queries, results, strict=True):
            for v in r.get("vulns") or []:
                problems.append(f"{q['package']['name']} {q['version']}: known vulnerability {v['id']}")

        for spec in argv:
            name = spec.split("==")[0].split("[")[0].lower()
            info = _json(f"https://pypi.org/pypi/{name}/json")
            first = min((f[0]["upload_time"][:10] for f in info["releases"].values() if f), default="?")
            links = info["info"].get("project_urls") or {"home": info["info"].get("home_page")}
            print(f"\n{spec}: first release {first}, {len(info['releases'])} releases")
            for k, v in links.items():
                print(f"  {k}: {v}")

        if shutil.which("guarddog"):
            print("\nguarddog threat-* findings (capability-* findings are normal for most packages):")
            for w in wheels:
                run = subprocess.run(
                    ["guarddog", "pypi", "scan", str(w), "--output-format", "json"], capture_output=True, text=True
                )
                try:
                    found = json.loads(run.stdout).get("results", {})
                except json.JSONDecodeError:
                    print(f"  {w.name}: guarddog could not scan it: {run.stderr.strip()[-200:]}")
                    continue
                for rule, hits in found.items():
                    if rule.startswith("threat-") and hits:
                        for h in hits if isinstance(hits, list) else [hits]:
                            where = h.get("location", "") if isinstance(h, dict) else str(h)[:120]
                            print(f"  {w.name.split('-')[0]:20} {rule:40} {where}")
        else:
            print("\n(guarddog not found: install it in a separate venv for the malware heuristics)")

    print()
    for p in problems:
        print("PROBLEM", p)
    print("no hash, .pth or vulnerability problems" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
