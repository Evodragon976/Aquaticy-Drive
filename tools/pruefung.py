"""Alle Pruefungen in einem Befehl: ``python tools/pruefung.py``. Rueckgabe: Zahl der Fehler."""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path

ORT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-m"]


def _schritte() -> dict[str, list[str]]:
    schritte = {
        "ruff": [*PY, "ruff", "check", "drive", "tests", "tools", "clamav"],
        "mypy": [*PY, "mypy"],
        "bandit": [*PY, "bandit", "-q", "-r", "drive", "clamav", "-ll", "-ii"],
        "pytest": [*PY, "pytest", *(["-n", "4"] if find_spec("xdist") else [])],
    }
    node = shutil.which("node")
    if node:
        for datei in ("app.js", "farbe.js", "gemeinsam.js", "sw.js", "teilen.js"):
            schritte[datei] = [node, "--check", f"drive/web/{datei}"]
    return schritte


def _lauf(befehl: list[str]) -> tuple[int, str]:
    fertig = subprocess.run(befehl, cwd=ORT, capture_output=True, text=True,  # noqa: S603
                            timeout=900, check=False)
    return fertig.returncode, (fertig.stdout + fertig.stderr).strip()


def main() -> int:
    schritte = _schritte()
    with ThreadPoolExecutor(4) as pool:
        ergebnisse = list(pool.map(_lauf, schritte.values()))
    fehler = 0
    if not find_spec("playwright"):  # Sonst waere die Kette gruen, ohne die Oberflaeche zu pruefen.
        fehler += 1
        print("FEHLER browser: Playwright fehlt. Siehe AGENTS.md, Abschnitt Prüfen.")
    for name, (stand, ausgabe) in zip(schritte, ergebnisse, strict=True):
        fehler += stand != 0
        letzte = ausgabe.splitlines()[-1:] or [""]
        print(f"{'ok    ' if not stand else 'FEHLER'} {name}: {letzte[0]}")
        if stand:
            print(ausgabe)
    return fehler


if __name__ == "__main__":
    sys.exit(main())
