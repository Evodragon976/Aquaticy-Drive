"""Eine neue Fassung steht ueberall gleich: Nummer und Pakete."""

from __future__ import annotations

import json
import re
import tomllib
from importlib import import_module
from pathlib import Path

import pytest

NUMMER = "1.0.1"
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


def test_the_browser_tests_cannot_be_forgotten(monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    """Playwright fehlte in „dev“: Wer der Anleitung folgte, pruefte die Oberflaeche nie."""
    from tools import pruefung

    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = projekt["project"]["optional-dependencies"]["dev"]
    assert any(p.startswith("playwright") for p in dev)
    assert "playwright install chromium" in (ORT / "AGENTS.md").read_text(encoding="utf-8")
    monkeypatch.setattr(pruefung, "_schritte", dict)
    assert pruefung.main() == 0
    monkeypatch.setattr(pruefung, "find_spec", lambda name: None)
    assert pruefung.main() == 1 and "Playwright fehlt" in capsys.readouterr().out


def test_vercel_runs_three_services_and_only_drive_is_public() -> None:
    plan = json.loads((ORT / "vercel.json").read_text(encoding="utf-8"))
    dienste = plan["services"]
    assert set(dienste) == {"drive", "clamav", "pruefstoff"}
    assert [r["destination"] for r in plan["rewrites"]] == [{"service": "drive"}]
    assert dienste["drive"]["entrypoint"] == projekt_einstieg()
    for name in ("drive", "pruefstoff"):
        modul, _, was = dienste[name]["entrypoint"].partition(":")
        assert callable(getattr(import_module(modul), was))
        assert list(dienste[name]["functions"]) == [modul.replace(".", "/") + ".py"]
    assert [b["env"] for b in dienste["drive"]["bindings"]] == ["CLAMAV_URL"]
    assert [b["env"] for b in dienste["clamav"]["bindings"]] == ["PRUEFSTOFF_URL"]
    assert (ORT / dienste["clamav"]["root"] / dienste["clamav"]["entrypoint"]).is_file()


def test_the_daily_cleanup_is_planned() -> None:
    from drive import app

    plan = json.loads((ORT / "vercel.json").read_text(encoding="utf-8"))
    (cron,) = plan["crons"]
    assert ("GET", cron["path"]) in app.OFFEN
    assert re.fullmatch(r"\d+ \d+ \* \* \*", cron["schedule"])  # Hobby: hoechstens einmal am Tag


def projekt_einstieg() -> str:
    projekt = tomllib.loads((ORT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(projekt["tool"]["vercel"]["entrypoint"])
