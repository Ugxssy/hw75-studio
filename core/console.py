# -*- coding: utf-8 -*-
"""控制台输出编码兜底。

Windows 上 Python 默认按活动代码页（简体中文系统为 cp936，英文系统与
GitHub Actions 为 cp1252）编码 stdout，输出中文会抛 UnicodeEncodeError。
这里把 stdout / stderr 统一改为 UTF-8，无法转换的字符以替换符输出，
保证自检脚本与测试在任何控制台环境下都能跑完。

用法（放在入口文件的最前面，import 之后）：

    from core.console import setup_console
    setup_console()

注意：不要在库模块的 import 阶段调用本函数——它会改动全局 stdout，
只应在 `if __name__ == "__main__"` 的入口或测试脚本里调用。
"""
import io
import sys


def setup_console():
    """把 stdout / stderr 设为 UTF-8，无法转换的字符替换而非抛错。

    幂等、失败安全：任何异常都被吞掉，绝不影响主流程。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            # Python 3.7+ 的 TextIOWrapper 原生支持
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
                continue
            # 被重定向为普通对象时退化为包一层
            buffer = getattr(stream, "buffer", None)
            if buffer is not None:
                setattr(sys, name, io.TextIOWrapper(
                    buffer, encoding="utf-8", errors="replace",
                    line_buffering=True))
        except Exception:
            # 只影响日志可读性，不应让程序崩溃
            pass
    return None
