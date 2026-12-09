# -*- coding: utf-8 -*-
"""配置持久化：data/config.json（改键规则、宏、界面偏好）。"""
import json
import os
import threading

from . import paths

# 源码运行 → 项目根/data；打包运行 → exe 同目录/data（可持久写入）
DATA_DIR = os.path.join(paths.app_dir(), "data")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

_DEFAULT = {
    "rules": [],          # [{vk, action, scope, enabled, name}]
    "settings": {
        "rules_enabled": False,
        "launch_minimized": False,
    },
}

_lock = threading.Lock()
_cache = None


def _ensure():
    paths.migrate(os.path.join("data", "config.json"))   # 打包首启迁移旧配置
    if not os.path.isdir(DATA_DIR):
        try:
            os.makedirs(DATA_DIR)
        except Exception:
            pass


def load():
    """读取配置（带缓存）。文件损坏时返回默认值并备份坏文件。"""
    global _cache
    with _lock:
        if _cache is not None:
            return _cache
        _ensure()
        data = json.loads(json.dumps(_DEFAULT))  # 深拷贝
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    user = json.load(f)
                if isinstance(user, dict):
                    if isinstance(user.get("rules"), list):
                        data["rules"] = user["rules"]
                    if isinstance(user.get("settings"), dict):
                        data["settings"].update(user["settings"])
            except Exception:
                # 备份坏文件，避免静默覆盖
                try:
                    os.replace(CONFIG_PATH, CONFIG_PATH + ".bak")
                except Exception:
                    pass
        _cache = data
        return data


def save():
    """把缓存写盘。"""
    with _lock:
        if _cache is None:
            return
        _ensure()
        tmp = CONFIG_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(_cache, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_PATH)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass


def get_rules():
    return load()["rules"]


def set_rules(rules):
    load()["rules"] = rules
    save()


def get_setting(key, default=None):
    return load()["settings"].get(key, default)


def set_setting(key, value):
    load()["settings"][key] = value
    save()
