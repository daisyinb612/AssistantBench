"""Load one model's connection settings without making a network request."""

import json
import os
from pathlib import Path

from dotenv import dotenv_values


_HERE = Path(__file__).resolve().parent


def load_model(group, alias):
    """Return private runtime settings. Do not log the returned dictionary."""
    catalog = json.loads((_HERE / "model_list_nokey.json").read_text("utf-8"))
    config = catalog[group][alias]
    if config.get("disabled"):
        raise ValueError(f"{alias} 已禁用")
    env = {**dotenv_values(_HERE.parent / ".env", interpolate=False), **os.environ}

    key = env.get(config["api_key_env"])
    if not key:
        raise ValueError(f"请在 .env 或环境变量中填写 {config['api_key_env']}")
    return {**config, "api_key": key}
