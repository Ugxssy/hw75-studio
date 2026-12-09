# -*- coding: utf-8 -*-
"""全应用冒烟测试：启动主窗口，遍历全部页面，收集异常。"""
import sys
import traceback

sys.path.insert(0, ".")

from core.console import setup_console

setup_console()

import tkinter as tk

errors = []

ALL_PAGES = ["home", "test", "remap", "keymap", "firmware", "fn",
             "dashboard", "dynamic"]


def main():
    root = tk.Tk()
    root.geometry("1180x760")
    root.title("HW-75 Studio Smoke")

    from ui.app import App
    app = App(root)
    app.pack(fill="both", expand=True)

    pages = ALL_PAGES
    step = {"i": 0}

    def show_next():
        i = step["i"]
        if i >= len(pages):
            root.after(400, finish)
            return
        tag = pages[i]
        try:
            app.show(tag)
            page = app.pages.get(tag)
            assert page is not None, "page not created: " + tag
            # 强制绘制，暴露渲染期异常
            page.update_idletasks()
            print("[OK] page:", tag)
        except Exception:
            errors.append((tag, traceback.format_exc()))
            print("[FAIL] page:", tag)
        step["i"] += 1
        root.after(500, show_next)

    def finish():
        # 在 dynamic 页多等几秒，让连接/加载任务跑完
        try:
            app.show("dynamic")
        except Exception:
            errors.append(("dynamic-reopen", traceback.format_exc()))
        root.after(3500, close)

    def close():
        try:
            app.shutdown()
        except Exception:
            errors.append(("shutdown", traceback.format_exc()))
        root.destroy()

    root.after(600, show_next)
    root.mainloop()

    if errors:
        print("\n===== FAILURES =====")
        for tag, tb in errors:
            print("---", tag)
            print(tb)
        sys.exit(1)
    print("\nALL PAGES OK")


if __name__ == "__main__":
    main()
