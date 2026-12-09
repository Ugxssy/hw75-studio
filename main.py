# -*- coding: utf-8 -*-
"""HW-75 Studio —— 瀚文75 键盘 Windows 控制中心。

入口：python3.9 main.py

行为约定：
  · 点击窗口关闭按钮 → 隐藏窗口、驻留系统托盘（后台继续运行），
    而不是退出程序。
  · 托盘左键 / 「打开」菜单 → 恢复主窗口。
  · 托盘右键菜单「退出程序」→ 停掉轮询线程并真正退出。
"""
import os
import sys
import time

# 保证以脚本目录为基准（打包/快捷方式启动均可用）
BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def main():
    import tkinter as tk
    from core import paths
    from core.tray import TrayIcon
    from ui.app import APP_VERSION, App

    # 无控制台（打包运行）时，未捕获异常写入日志便于排障
    def log_exception(etype, value, tb):
        import traceback
        try:
            with open(paths.writable("error.log"), "a",
                      encoding="utf-8") as f:
                f.write("\n==== %s ====\n"
                        % time.strftime("%Y-%m-%d %H:%M:%S"))
                f.write("".join(traceback.format_exception(
                    etype, value, tb)))
        except Exception:
            pass

    sys.excepthook = log_exception

    # 打包运行：首启把随 exe 带的配置迁移到 exe 同目录（保留用户原配置）
    paths.migrate("settings.ini")
    paths.migrate(os.path.join("data", "config.json"))

    # 高 DPI 感知（Win10+）——必须在创建窗口之前设置：
    # 事后修改 DPI 感知会使 DWM 的标题栏渲染状态失效，标题栏文字/图标不再绘制。
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    root.title("HW-75 Studio v%s · 瀚文75 控制中心" % APP_VERSION)
    root.geometry("1080x720")
    root.minsize(920, 600)
    root.report_callback_exception = log_exception

    # 图标：键盘图样（标题栏 / 任务栏 / Alt-Tab）
    try:
        png = paths.resource(os.path.join("assets", "app_icon.png"))
        ico = paths.resource(os.path.join("assets", "app_icon.ico"))
        if os.path.isfile(png):
            try:
                root.iconphoto(True, tk.PhotoImage(file=png))
            except Exception:
                pass
        if os.path.isfile(ico):
            root.iconbitmap(ico)
    except Exception:
        pass

    app = App(root)
    app.pack(fill="both", expand=True)

    state = {"tray": None, "closing": False, "hint_shown": False}

    # ---------------- 托盘（关闭转后台） ----------------
    def show_window():
        """从托盘恢复主窗口。"""
        try:
            root.deiconify()
            root.state("normal")
            root.lift()
            root.focus_force()
        except Exception:
            pass

    def hide_window():
        """隐藏到托盘（后台继续运行）。"""
        try:
            root.withdraw()
        except Exception:
            pass
        tray = state["tray"]
        if tray is not None and not state["hint_shown"]:
            state["hint_shown"] = True
            tray.balloon("HW-75 Studio",
                         "已最小化到系统托盘，程序继续在后台运行。\n"
                         "右键托盘图标可退出。")

    def really_quit():
        """真正退出：停线程、删托盘、销毁窗口。"""
        if state["closing"]:
            return
        state["closing"] = True
        try:
            app.shutdown()
        finally:
            tray = state["tray"]
            if tray is not None:
                try:
                    tray.remove()
                except Exception:
                    pass
            try:
                root.destroy()
            except Exception:
                pass

    tray = TrayIcon("HW-75 Studio v%s" % APP_VERSION,
                    on_show=show_window, on_exit=really_quit)
    state["tray"] = tray
    try:
        tray.show()
    except Exception as e:            # 托盘失败不应阻塞主程序
        print("[HW-75] 托盘图标不可用：%s" % e)
        state["tray"] = None

    # 托盘事件轮询（托盘回调在独立线程，只能入队；Tk 侧统一消费）
    def poll_tray():
        if state["closing"]:
            return
        try:
            tray.poll()
        except Exception:
            pass
        try:
            root.after(80, poll_tray)
        except Exception:
            pass

    if state["tray"] is not None:
        root.after(80, poll_tray)

    # 点关闭 → 驻留托盘；托盘「退出」→ 真正退出
    root.protocol("WM_DELETE_WINDOW", hide_window)
    root.mainloop()


if __name__ == "__main__":
    main()
