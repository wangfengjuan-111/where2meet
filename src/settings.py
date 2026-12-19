import os
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib

CONFIG = Path(__file__).resolve().parents[1] / "config"


def read_config(name):
    try:
        with (CONFIG / name).open("rb") as file:
            return tomllib.load(file)
    except (OSError, ValueError):
        raise ValueError(f"无法读取 config/{name}，请检查文件及引号格式。")


def get_amap_setting(name, env):
    key = os.getenv(env, "").strip()
    if key:
        return key
    if (CONFIG / "amap.local.toml").exists():
        config = read_config("amap.local.toml")
        section = config.get("amap", {})
        value = section.get(name) if isinstance(section, dict) else None
        if not isinstance(value, str) or not value.strip():
            value = config.get(name)
        if isinstance(value, str):
            return value.strip()
    return ""


def get_key():
    return get_amap_setting("key", "AMAP_WEB_KEY")
