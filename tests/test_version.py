"""Eine neue Fassung steht ueberall gleich: Nummer und Pakete."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

NUMMER = "1.0.0"
ORT = Path(__file__).parents[1]


def test_the_version_is_the_same_everywhere() -> None:
    from drive import __version__

    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == projekt["project"]["version"] == NUMMER
    liesmich = (ORT / "README.md").read_text(encoding="utf-8")
    assert liesmich.startswith(f"# Aquaticy Drive {NUMMER}\n")
    assert f"## {NUMMER}" in (ORT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_vercel_gets_the_tested_packages() -> None:
    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    zeilen = (ORT / "constraints.txt").read_text(encoding="utf-8").splitlines()
    pins = {z.split("#")[0].strip() for z in zeilen} - {""}
    assert pins == set(projekt["tool"]["uv"]["constraint-dependencies"])


def test_the_package_contains_the_page() -> None:
    """Ohne diese Angabe fehlt nach einer normalen Installation die ganze Oberflaeche."""
    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    assert projekt["tool"]["setuptools"]["packages"] == ["drive"]
    assert projekt["tool"]["setuptools"]["package-data"] == {"drive": ["web/*"]}


def test_the_daily_cleanup_is_planned() -> None:
    from drive import app

    plan = json.loads((ORT / "vercel.json").read_text(encoding="utf-8"))
    (cron,) = plan["crons"]
    assert ("GET", cron["path"]) in app.OFFEN
    assert re.fullmatch(r"\d+ \d+ \* \* \*", cron["schedule"])  # Hobby: hoechstens einmal am Tag
    datei, _, _ = projekt_einstieg().partition(":")
    assert list(plan["functions"]) == [datei.replace(".", "/") + ".py"]


def projekt_einstieg() -> str:
    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(projekt["tool"]["vercel"]["entrypoint"])
