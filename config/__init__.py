"""Config loader - load YAML config with environment variable substitution."""

import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


def _substitute_env_vars(value: str) -> str:
    """Replace ${VAR_NAME} patterns with environment variable values."""
    def replacer(match):
        var_name = match.group(1)
        env_val = os.environ.get(var_name, "")
        return env_val
    return re.sub(r'\$\{(\w+)\}', replacer, value)


def _process_config(obj: Any) -> Any:
    """Recursively process config values, substituting env vars in strings."""
    if isinstance(obj, str):
        return _substitute_env_vars(obj)
    elif isinstance(obj, dict):
        return {k: _process_config(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_process_config(item) for item in obj]
    return obj


def load_config(path: str = None) -> dict:
    """Load config from YAML file with .env and ${VAR} substitution.

    Args:
        path: Path to settings.yaml. Defaults to config/settings.yaml relative to this file.

    Returns:
        Parsed config dict with env vars substituted.
    """
    # Load .env from project root
    project_root = Path(__file__).parent.parent
    dotenv_path = project_root / ".env"
    if dotenv_path.exists():
        load_dotenv(dotenv_path)

    # Load YAML
    if path is None:
        path = Path(__file__).parent / "settings.yaml"
    else:
        path = Path(path)

    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # Substitute env vars
    config = _process_config(config)

    return config
