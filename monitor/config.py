"""Loads the YAML configuration files and the .env secrets."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
# The cloud job (GitHub Actions) sets MONITOR_DB=state/monitor.db, a copy that is
# saved back to GitHub after every run. Local runs use data/monitor.db.
DB_PATH = ROOT / os.environ["MONITOR_DB"] if os.environ.get("MONITOR_DB") else DATA_DIR / "monitor.db"


def _load_yaml(name: str) -> dict[str, Any]:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Config:
    sources: list[dict[str, Any]]
    keywords: dict[str, Any]
    settings: dict[str, Any]

    @property
    def categories(self) -> list[dict[str, Any]]:
        return self.settings["categories"]

    @property
    def category_keys(self) -> list[str]:
        return [c["key"] for c in self.categories]


def load_config() -> Config:
    load_dotenv(ROOT / ".env")
    DATA_DIR.mkdir(exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)
    return Config(
        sources=_load_yaml("sources.yaml").get("sources", []),
        keywords=_load_yaml("keywords.yaml"),
        settings=_load_yaml("settings.yaml"),
    )
