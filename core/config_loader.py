import json
from pathlib import Path
from typing import Any


def load_config(config_rel_path: str = "config/config.json") -> dict[str, Any]:
    """Load application configuration from JSON relative to rov_gcs/ root (R19)."""
    project_root = Path(__file__).resolve().parent.parent
    config_path = project_root / config_rel_path

    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)
