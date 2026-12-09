# -*- coding: utf-8 -*-
"""固件助手页：刷写模式引导、固件文件选择与一键刷写、配置备份提醒。

HW-75 刷写流程（YDKB / ZMK U 盘 bootloader）：
  1. 断开键盘（或直接拔线）
  2. 按住 Fn 插入 USB 线 → 出现可移动磁盘（U 盘）
  3. 把固件 .bin / .uf2 拖入 U 盘（或用本页一键复制）
  4. 拷贝完成自动重启进新固件
"""
import os
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

from core.device import get_center
from ui import widgets as WUI


class FirmwarePage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=app.COLOR_BG)
        self.app = app
        self.center = get_center()
        self.firmware_path = None
        self._timer = None
        self._busy = False
        self._flash_result = None

        self._build_header()
        self._build_status()
        self._build_actions()
        self._build_guide()

    # ---------------- UI ----------------
    def _build_header(self):
        app = self.app
        head = tk.Frame(self, bg=app.COLOR_BG)
        head.pack(fill="x", padx=24, pady=(20, 6))
        tk.Label(head, text="固件助手", bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(head,
                 text="刷写不经过本软件与键盘通信——固件通过 U 盘 Bootloader 写入。"
                      "本页负责检测刷写模式、选择固件并一键复制。",
                 bg=app.COLOR_BG, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

    def _build_status(self):
        app = self.app
        card = tk.Frame(self, bg=app.COLOR_CARD, highlightthickness=1,
                        highlightbackground="#e6eaf1")
        card.pack(fill="x", padx=24, pady=(8, 0))

        self.row_kb = self._info_row(
            card, "键盘状态", "检测中…")
        self.row_boot = self._info_row(
            card, "刷写模式（U 盘）", "检测中…")
        self.row_fw = self._info_row(
            card, "当前固件", "检测中…")

        tk.Label(card, text="", bg=app.COLOR_CARD, fg=app.COLOR_SUB,
                 font=("Microsoft YaHei UI", 9), anchor="w", justify="left"
                 ).pack(fill="x", padx=14, pady=(0, 10))
        self.note_label = card.winfo_children()[-1]

    def _info_row(self, parent, title, init):
        row = tk.Frame(parent, bg=app_color(self.app))
        row.pack(fill="x", padx=14, pady=(8, 0))
        tk.Label(row, text=title, bg=app_color(self.app), fg="#374151",
                 font=("Microsoft YaHei UI", 10, "bold"), width=16, anchor="w"
                 ).pack(side="left")
        val = tk.Label(row, text=init, bg=app_color(self.app),
                       fg=self.app.COLOR_SUB, font=("Microsoft YaHei UI", 10),
                       anchor="w")
        val.pack(side="left", fill="x", expand=True)
        return val

    def _build_actions(self):
        app = self.app
        box = tk.Frame(self, bg=app.COLOR_BG)
        box.pack(fill="x", padx=24, pady=(12, 0))

        # 固件选择
        f = tk.LabelFrame(box, text=" 选择固件文件（.bin / .uf2） ",
                          bg=app.COLOR_BG, fg=app.COLOR_TEXT,
                          font=("Microsoft YaHei UI", 10))
        f.pack(fill="x", pady=(0, 8))
        row = tk.Frame(f, bg=app.COLOR_BG)
        row.pack(fill="x", padx=10, pady=8)
        WUI.button(row, kind="secondary", text="浏览…", command=self._pick_file,
                  padx=12, pady=5,
                  font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.file_label = tk.Label(row, text="尚未选择固件文件",
                                   bg=app.COLOR_BG, fg=app.COLOR_SUB,
                                   font=("Consolas", 9), anchor="w")
        self.file_label.pack(side="left", padx=10, fill="x", expand=True)

        # 操作按钮
        row = tk.Frame(box, bg=app.COLOR_BG)
        row.pack(fill="x", pady=(0, 4))
        self.btn_flash = WUI.button(
            row, kind="success", text="⚡ 一键刷写（复制到 U 盘）", command=self._flash, padx=16, pady=8, font=("Microsoft YaHei UI", 10, "bold"))
        self.btn_flash.pack(side="left")
        WUI.button(row, kind="secondary", text="📂 打开 U 盘", command=self._open_drive,
                  padx=14, pady=8,
                  font=("Microsoft YaHei UI", 10)).pack(side="left", padx=8)
        WUI.button(row, kind="secondary", text="🔄 立即重新检测", command=self._manual_refresh,
                  padx=14, pady=8,
                  font=("Microsoft YaHei UI", 10)).pack(side="left")

        self.progress = tk.Label(box, text="", bg=app.COLOR_BG,
                                 fg=app.ACCENT, font=("Microsoft YaHei UI", 9),
                                 anchor="w")
        self.progress.pack(fill="x")

    def _build_guide(self):
        app = self.app
        g = tk.LabelFrame(self, text=" 刷写步骤 ", bg=app.COLOR_BG,
                          fg=app.COLOR_TEXT, font=("Microsoft YaHei UI", 10))
        g.pack(fill="both", expand=True, padx=24, pady=(10, 14))
        steps = (
            "1. 保存配置：YDKB 固件的改键/灯效/层配置存在固件里，刷写会覆盖——"
            "先在 ydkb.io 重新生成时沿用原配置，或记下当前设置。\n"
            "2. 断开键盘 USB 线（或直接拔掉）。\n"
            "3. 按住键盘上的 Fn 键不放，插入 USB 线 —— 系统会出现一个可移动磁盘"
            "（U 盘），键盘此时不工作，属正常现象。\n"
            "4. 回到本页点「立即重新检测」，确认检测到 U 盘；"
            "选择固件文件后点「一键刷写」，或手动把 .bin/.uf2 拖进 U 盘。\n"
            "5. 拷贝完成后键盘自动重启；若未重启，拔线重插（可不再按 Fn）。\n"
            "6. 若刷错固件导致无法启动：重新进入刷写模式，刷回原固件即可。"
        )
        tk.Label(g, text=steps, bg=app.COLOR_BG, fg="#374151",
                 font=("Microsoft YaHei UI", 9), anchor="nw", justify="left"
                 ).pack(fill="both", expand=True, padx=12, pady=8)

    # ---------------- 逻辑 ----------------
    def _pick_file(self):
        path = filedialog.askopenfilename(
            title="选择固件文件",
            filetypes=[("固件文件", "*.bin *.uf2"), ("所有文件", "*.*")])
        if path:
            self.firmware_path = path
            size = os.path.getsize(path)
            self.file_label.configure(
                text="%s  (%.1f KB)" % (path, size / 1024),
                fg=self.app.COLOR_TEXT)

    def _manual_refresh(self):
        self.center.refresh()
        self.refresh()

    def refresh(self):
        kb, dyn, boot = self.center.snapshot()

        # 键盘状态
        if kb.connected:
            self.row_kb.configure(
                text="已连接 · %s" % (kb.product or "HW-75"),
                fg=self.app.OK)
        else:
            self.row_kb.configure(text="未连接（若在刷写模式属正常）",
                                  fg=self.app.WARN)

        # 刷写模式
        if boot.connected:
            roots = "、".join("%s(%s)" % (d["root"], d["label"] or "无卷标")
                             for d in boot.drives)
            self.row_boot.configure(text="✓ 已进入 · %s" % roots,
                                    fg=self.app.OK)
            self.note_label.configure(
                text="U 盘已就绪：选择固件后点「一键刷写」，"
                     "或直接把文件拖进上面的盘符。")
        else:
            self.row_boot.configure(text="未进入（需要时按住 Fn 插线）",
                                    fg=self.app.COLOR_SUB)
            self.note_label.configure(
                text="提示：拔线 → 按住 Fn → 插线，直到出现 U 盘。")

        # 固件类型
        if kb.connected:
            fw = {"YDKB": "YDKB 正式固件（USB_D 前缀 · 不支持在线改键）",
                  "Vial": "Vial 固件（VIAL_D 前缀 · 支持 VIA/Vial 改键）",
                  "ZMK": "ZMK 固件"}.get(kb.firmware, kb.firmware)
            self.row_fw.configure(text=fw, fg=self.app.COLOR_TEXT)
        else:
            self.row_fw.configure(text="—", fg=self.app.COLOR_SUB)

    def _open_drive(self):
        kb, dyn, boot = self.center.snapshot()
        if not boot.connected:
            messagebox.showinfo("未检测到 U 盘",
                                "请先：拔线 → 按住 Fn → 插线，\n"
                                "出现可移动磁盘后再试。")
            return
        root = boot.first_root
        try:
            os.startfile(root)  # noqa: S606 — 打开资源管理器
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    def _flash(self):
        if self._busy:
            return
        if not self.firmware_path:
            messagebox.showwarning("未选择固件", "请先选择 .bin / .uf2 固件文件。")
            return
        if not os.path.isfile(self.firmware_path):
            messagebox.showerror("文件不存在", self.firmware_path)
            return
        kb, dyn, boot = self.center.snapshot()
        if not boot.connected:
            messagebox.showwarning(
                "未进入刷写模式",
                "没有检测到可移动磁盘。\n\n"
                "请先：拔掉键盘线 → 按住 Fn → 插线 → 出现 U 盘后再点刷写。")
            return

        drive = boot.first_root
        name = os.path.basename(self.firmware_path)
        dest = os.path.join(drive, name)
        if os.path.normcase(os.path.normpath(dest)) == \
                os.path.normcase(os.path.normpath(self.firmware_path)):
            messagebox.showinfo("无需复制", "固件文件已经在 U 盘里了。")
            return

        if os.path.exists(dest):
            if not messagebox.askyesno(
                    "文件已存在",
                    "U 盘中已有同名文件：\n%s\n\n覆盖它？" % name):
                return

        self._busy = True
        self._flash_result = None
        self.btn_flash.configure(state="disabled", text="刷写中…")
        self.progress.configure(text="正在复制 %s → %s ..." % (name, drive))

        def worker():
            # 线程安全：只写普通变量，由主线程轮询消费（避免跨线程调 after）
            try:
                shutil.copy2(self.firmware_path, dest)
                ok = os.path.getsize(dest) == os.path.getsize(self.firmware_path)
                self._flash_result = (ok, dest, "")
            except Exception as e:
                self._flash_result = (False, dest, str(e))

        threading.Thread(target=worker, daemon=True).start()
        self._poll_flash()

    def _poll_flash(self):
        if self._flash_result is None:
            if self.winfo_exists():
                self.after(100, self._poll_flash)
            return
        ok, dest, err = self._flash_result
        self._flash_result = None
        self._flash_done(ok, dest, err)

    def _flash_done(self, ok, dest, err):
        self._busy = False
        self.btn_flash.configure(state="normal", text="⚡ 一键刷写（复制到 U 盘）")
        if ok:
            self.progress.configure(
                text="✓ 刷写完成：%s —— 键盘应已自动重启，若无反应请拔线重插。"
                     % os.path.basename(dest),
                fg=self.app.OK)
            # 持续观察 U 盘消失（重启后 bootloader 退出）
            self._watch_exit()
        else:
            self.progress.configure(
                text="✗ 复制失败：%s" % (err or "文件大小不一致"),
                fg=self.app.ERR)

    def _watch_exit(self):
        """U 盘消失即提示刷写流程结束。"""
        def check(remain=40):
            if remain <= 0:
                return
            _, _, boot = self.center.snapshot()
            if not boot.connected:
                try:
                    self.after(0, lambda: self.progress.configure(
                        text="✓ U 盘已消失——键盘已重启进入新固件。",
                        fg=self.app.OK))
                except Exception:
                    pass
                return
            self._timer = self.after(500, check, remain - 1)

        check()

    # ---------------- 生命周期 ----------------
    def on_show(self):
        self.refresh()
        self._tick()

    def on_hide(self):
        if self._timer:
            try:
                self.after_cancel(self._timer)
            except Exception:
                pass
            self._timer = None

    def _tick(self):
        if not self.winfo_exists():
            return
        self.refresh()
        self._timer = self.after(2000, self._tick)


def app_color(app):
    return app.COLOR_CARD
