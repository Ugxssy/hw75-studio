# -*- coding: utf-8 -*-
"""路径解析：区分「源码运行」与「PyInstaller 打包运行」。

· 只读资源（assets/ 图标字体素材、data/ydkb_*.json 预设、打包自带的配置模板）：
    源码 → 项目根；打包 → sys._MEIPASS（临时解包目录，每次启动重建，只读）
· 可写配置（settings.ini、data/config.json）：
    源码 → 项目根；打包 → exe 同目录（持久保存，跨启动有效）
· 打包首次启动时，把随 exe 带上的可写配置迁移到 exe 同目录，
  这样从源码切到 exe 也不丢用户已有的 API Key / 改键规则。
"""
import os
import shutil
import sys

FROZEN = bool(getattr(sys, "frozen", False))


def source_root():
    """源码运行时的项目根（本文件位于 core/ 下）。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bundle_dir():
    """只读资源所在目录。"""
    if FROZEN:
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return source_root()


def app_dir():
    """可写配置所在目录。"""
    if FROZEN:
        return os.path.dirname(os.path.abspath(sys.executable))
    return source_root()


def resource(rel):
    """只读资源的绝对路径（rel 用 / 或 \\ 均可）。"""
    return os.path.join(bundle_dir(), rel)


def writable(rel):
    """可写配置的绝对路径（确保父目录存在）。"""
    path = os.path.join(app_dir(), rel)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception:
        pass
    return path


def migrate(rel):
    """打包运行时：若 exe 同目录还没有该配置，则从包内复制一份（幂等）。"""
    if not FROZEN:
        return
    src = resource(rel)
    dst = os.path.join(app_dir(), rel)
    if os.path.isfile(src) and not os.path.isfile(dst):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        except Exception:
            pass
