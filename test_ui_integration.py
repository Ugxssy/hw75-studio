# -*- coding: utf-8 -*-
"""UI 集成测试：配列编辑页载入/编辑/导出 + 仪表盘页推送一次（真实点击路径）。

用法：python3.9 test_ui_integration.py
"""
import os
import sys
import tempfile
import traceback

import tkinter as tk

errors = []


def check(name, fn):
    try:
        fn()
        print("[OK]", name)
    except Exception:
        errors.append((name, traceback.format_exc()))
        print("[FAIL]", name)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # 打桩模态确认框：on_revert/on_fill 等会弹 askyesno，无人值守时
    # 主线程会永久阻塞在原生对话框上（曾导致测试挂死 10min 被 SIGTERM）。
    # 与 test_auto_refresh 同模式：一律视为「是」，让流程继续。
    # warn/error/info 同理（MiMo 坏 Key 保存等路径会弹 showwarning）。
    from ui import widgets as W
    W.confirm = lambda *a, **k: True
    W.warn = lambda *a, **k: None
    W.error = lambda *a, **k: None
    W.info = lambda *a, **k: None

    root = tk.Tk()
    root.geometry("1180x760")

    from ui.app import APP_VERSION, App
    app = App(root)
    app.pack(fill="both", expand=True)

    assert APP_VERSION == "1.17.0", APP_VERSION
    print("[OK] 版本号 =", APP_VERSION)

    # ---------- 配列编辑页 ----------
    from core import firmware as FW
    from core import keymap as KM

    size = FW.KEYMAP_OFFSET_IN_BIN + FW.KEYMAP_BYTES
    img = FW.FirmwareImage(b"\xff" * size, FW.APP_BASE_ADDR)
    km = KM.Keymap(KM.Keymap.new_empty(KM.TRNS))
    km.set(0, 0, 0, 0x0004)
    km.set(0, 0, 1, KM.NO)
    km.set(1, 3, 7, KM.make_action_mo(2))
    img.write_keymap(km.data)
    tmp = tempfile.mkdtemp()
    fw_path = os.path.join(tmp, "synthetic.uf2")
    img.save(fw_path, "uf2")

    def t_keymap_load():
        app.show("keymap")
        page = app.pages["keymap"]
        page.update_idletasks()
        page.load_file(fw_path)
        assert page._km is not None, "配列未载入"
        assert page._km.get(0, 0, 0) == 0x0004
        assert page._km.get(1, 3, 7) == KM.make_action_mo(2)
        assert "synthetic.uf2" in page.file_label.cget("text")
        # 使用层统计
        assert page._km.used_layers() == [0, 1], page._km.used_layers()

    check("配列编辑：载入 UF2 固件", t_keymap_load)

    def t_keymap_edit():
        page = app.pages["keymap"]
        page.on_select(0, 2)
        page.on_set_value(0x0005)          # B
        assert page._km.get(0, 0, 2) == 0x0005
        assert page._dirty is True
        # 清空层 + 撤销
        page.on_fill(KM.NO)
        assert page._km.get(0, 7, 15) == KM.NO
        page.on_revert()
        assert page._km.get(0, 0, 0) == 0x0004
        assert page._dirty is False

    check("配列编辑：改值 / 填充 / 撤销", t_keymap_edit)

    def t_keymap_export():
        page = app.pages["keymap"]
        page._km.set(0, 0, 5, 0x0006)
        KM.save_to_firmware(page._fw, page._km)
        out = os.path.join(tmp, "out.uf2")
        page._fw.save(out, "uf2")
        _, km2 = KM.load_from_firmware(out)
        assert km2.get(0, 0, 5) == 0x0006
        # 预设
        assert KM.load_preset(KM.dump_preset(page._km)).data == page._km.data

    check("配列编辑：导出 UF2 + 预设往返", t_keymap_export)

    # ---------- 仪表盘页 ----------
    def t_dash_build():
        app.show("dashboard")
        page = app.pages["dashboard"]
        page.update_idletasks()
        assert page.assets.available, "素材目录缺失"
        assert page.canvas is not None
        assert len(page.region_enabled) == 4

    check("仪表盘：页面构建 + 素材就绪", t_dash_build)

    def t_dash_preview():
        page = app.pages["dashboard"]
        page._refresh_preview()
        assert page._preview_img is not None, "预览未生成"

    check("仪表盘：整屏预览渲染", t_dash_preview)

    def t_dash_push():
        """走真实按钮回调 → 任务队列 → 真机推送。"""
        page = app.pages["dashboard"]
        # 新默认：打开软件即自动刷新——先停调度并**排空残留任务**，
        # 否则停止前已入队的自动刷新结果会覆盖手动推送的状态文案
        if page._sched_running:
            page.stop_scheduler()
        import time
        for _ in range(200):
            root.update()
            time.sleep(0.02)
            if (not page._pushing and not page._busy and not page._jobs
                    and page._q.empty()):
                break
        page.on_push_once()
        # 等任务队列跑完
        for _ in range(200):
            root.update()
            time.sleep(0.05)
            if not page._pushing and not page._busy and not page._jobs:
                break
        time.sleep(0.5)
        root.update()
        txt = page.push_status.cget("text")
        print("    push_status =", repr(txt))
        assert txt.startswith("✓"), "推送失败: %s" % txt
        assert page._push_counts, "无推送计数"

    check("仪表盘：推送一次（真机）", t_dash_push)

    def t_dash_scheduler():
        page = app.pages["dashboard"]
        page.start_scheduler()
        assert page._sched_running
        page.stop_scheduler()
        assert not page._sched_running

    check("仪表盘：自动刷新启动/停止", t_dash_scheduler)

    # ---------- 翻页 + MiMo 第 2 页 ----------
    def t_dash_paging():
        page = app.pages["dashboard"]
        page.update_idletasks()
        assert page._page == 1, page._page
        assert page.page1.winfo_ismapped(), "第 1 页未显示"
        assert not page.page2.winfo_ismapped(), "第 2 页不应显示"
        # 第 1 页原功能必须完好
        assert page.canvas is not None
        assert len(page.region_enabled) == 4
        assert page.btn_push is not None and page.e_key is not None

        page._show_page(2)
        root.update()
        assert page._page == 2, page._page
        assert page.page2.winfo_ismapped(), "第 2 页未显示"
        assert not page.page1.winfo_ismapped(), "第 1 页应被隐藏"
        assert page.page_label.cget("text") == "2 / 2"
        assert str(page.btn_prev.cget("state")) == "normal"
        assert str(page.btn_next.cget("state")) == "disabled"
        # 第 2 页控件就绪
        assert page.e_mimo_key is not None
        assert page.btn_mimo_query is not None
        assert page.mimo_result is not None

        # 边界：已是第 2 页再 +1 不越界；回到第 1 页
        page._show_page(3)
        assert page._page == 2, page._page
        page._show_page(1)
        root.update()
        assert page._page == 1 and page.page1.winfo_ismapped()
        assert page.page_label.cget("text") == "1 / 2"
        assert str(page.btn_prev.cget("state")) == "disabled"
        assert str(page.btn_next.cget("state")) == "normal"
        # 第 1 页隐藏/显示后原控件仍在
        assert page.canvas is not None and len(page.region_enabled) == 4

    check("仪表盘：翻页 1↔2（第 1 页功能不变）", t_dash_paging)

    def t_dash_mimo_render():
        """MiMo 结果渲染（离线假数据，覆盖 sk- 与 tp- 两种形态）。"""
        page = app.pages["dashboard"]
        page._show_page(2)

        payg = {
            "kind": "payg",
            "is_available": True,
            "balances": [{
                "currency": "CNY", "cash": 100.5, "gift": 20.0,
                "frozen": 5.0, "credit_limit": 500.0, "credit": 380.0,
                "total": 500.5}],
            "usage": {
                "start_date": "2026-12-02", "end_date": "2026-12-08",
                "days": [
                    {"date": "2026-12-07", "tokens": 12000,
                     "amount": 0.1234, "requests": 3},
                    {"date": "2026-12-08", "tokens": 8000,
                     "amount": 1.0, "requests": 2}],
                "totals": {"tokens": 20000, "amount": 1.1234,
                           "requests": 5}},
        }
        page._render_mimo_result(payg)
        root.update()
        texts = [str(w.cget("text")) for w in page.mimo_result.winfo_children()]
        blob = "\n".join(texts)
        assert "500.50" in blob, blob          # 总可用余额
        assert "12,000" in blob, blob          # 每日明细 token
        assert "20,000" in blob, blob          # 区间汇总
        assert "2026-12-02 ~ 2026-12-08" in blob, blob

        plan = {"kind": "plan", "plan_code": "lite",
                "period_start": "2026-12-01 00:00:00",
                "period_end": "2026-12-31 23:59:59",
                "total": 49200000000, "used": 12345,
                "remaining": 49199987655, "auto_renew": True}
        page._render_mimo_result(plan)
        root.update()
        texts = [str(w.cget("text")) for w in page.mimo_result.winfo_children()]
        blob = "\n".join(texts)
        assert "49,199,987,655" in blob, blob  # 剩余积分
        assert "lite" in blob, blob
        assert "2026-12-01 00:00:00" in blob, blob

        page._show_page(1)
        root.update()

    check("仪表盘：MiMo 结果渲染（sk- / tp-）", t_dash_mimo_render)

    def t_dash_mimo_keycfg():
        """MiMo Key 保存/识别（写真实 settings.ini 的 [mimo] 段，结束后清空）。"""
        page = app.pages["dashboard"]
        page._show_page(2)
        from core import mimo as MO
        old = MO.read_config()["key"]
        try:
            page.e_mimo_key.delete(0, "end")
            page.e_mimo_key.insert(0, "sk-test-abc")
            page.on_save_mimo_key()
            assert MO.read_config()["key"] == "sk-test-abc"
            assert "按量付费" in str(page.mimo_cfg_status.cget("text"))
            # 坏 Key 拒绝保存
            page.e_mimo_key.delete(0, "end")
            page.e_mimo_key.insert(0, "not-a-mimo-key")
            page.on_save_mimo_key()
            assert MO.read_config()["key"] == "sk-test-abc", "坏 Key 不应写入"
            # 清空
            page.e_mimo_key.delete(0, "end")
            page.on_save_mimo_key()
            assert MO.read_config()["key"] == ""
        finally:
            MO.write_config(key=old or "")
            page._load_config_to_ui()
            page._show_page(1)
            root.update()

    check("仪表盘：MiMo Key 保存/识别/清空", t_dash_mimo_keycfg)

    # ---------- 清屏 ----------
    def t_clean():
        page = app.pages["dashboard"]
        if not page._require_device():
            print("    (设备未连接，跳过)")
            return
        from core.usbcomm import get_client
        from core import eink as EK
        c = get_client()
        for im, partial in EK.clean_frames():
            b, _, _ = EK.pack_monochrome(im)
            c.set_eink_image(b, partial=partial, timeout=25.0)

    check("仪表盘：清屏 4 帧（真机）", t_clean)

    # ---------- 设备三屏翻页列表 ----------
    def t_dash_three_screens():
        """第 1 屏仪表盘 / 第 2 屏大模型用量 / 第 3 屏未来 5 天天气。"""
        import time as _t
        page = app.pages["dashboard"]
        kinds = [p.get("kind") for p in page._pages]
        assert kinds[:3] == ["dashboard", "mimo", "forecast"], kinds
        assert [page._page_id(i) for i in range(3)] == [1, 2, 3]
        assert str(page.pages_title.cget("text")).startswith("翻页列表")

        # 三屏都能渲染成 128×296 单色图（离线假数据，不联网）
        page._mimo_data = {
            "kind": "payg",
            "balances": [{"currency": "CNY", "cash": 500.5, "gift": 0.0,
                          "frozen": 0.0, "credit_limit": 0.0, "credit": 0.0,
                          "total": 500.5}],
            "usage": {"days": [{"date": "2026-12-0%d" % i, "tokens": i * 1000,
                                "amount": i * 0.5, "requests": i * 10}
                               for i in range(1, 8)],
                      "totals": {"tokens": 28000, "amount": 14.0,
                                 "requests": 280}}}
        page._mimo_at = _t.time()
        page.fcache._data = {"city": "测试", "days": [
            {"date": "2026-12-1%d" % i, "text_day": "阴", "icon_day": "104",
             "temp_max": 10 + i, "temp_min": 2 + i} for i in range(5)]}
        page.fcache._fetched_at = _t.time()
        for pg in page._pages[:3]:
            img = page._render_page_image(pg)
            assert img.size == (128, 296) and img.mode == "1", \
                (pg.get("kind"), img.size, img.mode)

        # 翻页列表交互：选中 / 左右移 / 轮播箭头
        page.on_step_page(1)
        assert page._sel_page == 1, page._sel_page
        assert str(page.btn_page_prev.cget("state")) == "normal"
        page.on_move_page(-1)
        assert [p.get("kind") for p in page._pages][:2] == ["mimo", "dashboard"]
        page.on_move_page(1)
        assert [p.get("kind") for p in page._pages][:2] == ["dashboard", "mimo"]
        page.on_select_page(0)

        # 推送任务按页号构造（不真推，避免动设备）
        job = page._push_pages_job([0, 1, 2])
        assert callable(job)

    check("仪表盘：设备三屏（仪表盘/大模型用量/未来天气）", t_dash_three_screens)

    def t_dash_clean_before_push():
        """换页推送前自动清屏 4 次：默认开启，可关，配置落盘。"""
        page = app.pages["dashboard"]
        import core.eink as _EK
        from ui import page_dashboard as _PD

        assert _PD.CLEAN_ROUNDS == 4, _PD.CLEAN_ROUNDS
        assert page._clean_before is True
        assert bool(page.clean_before_var.get()) is True

        # 用假客户端跑一次推送任务，统计清屏帧数与顺序
        calls = []

        class FakeClient(object):
            def set_eink_image(self, bits, img_id=1, x=None, y=None,
                               width=None, height=None, partial=False,
                               timeout=6.0):
                calls.append({"id": img_id, "partial": partial,
                              "len": len(bits)})
                return {"id": img_id, "bits_len": len(bits)}

        real_get = _PD.get_client
        real_ensure = page._ensure_page_data
        real_render = page._render_page_image
        _PD.get_client = lambda: FakeClient()
        page._ensure_page_data = lambda p: None
        page._render_page_image = lambda p: _EK.Image.new(
            "L", (_EK.SCREEN_W, _EK.SCREEN_H), 255)
        try:
            v = page._push_pages_job([0])()
        finally:
            _PD.get_client = real_get
            page._ensure_page_data = real_ensure
            page._render_page_image = real_render

        assert v["cleaned"] is True, v
        assert not v["errors"], v["errors"]
        assert len(v["pushed"]) == 1, v
        # 4 帧清屏（黑→白→黑全刷→白全刷）+ 1 帧正文 = 5 次写屏
        assert len(calls) == 5, calls
        clean_calls, page_call = calls[:4], calls[4]
        assert [c["partial"] for c in clean_calls] == [True, True, False, False]
        assert page_call["id"] == 1 and page_call["partial"] is False

        # 关闭开关后：只剩正文 1 帧
        page.clean_before_var.set(False)
        page.on_clean_before_toggle()
        assert page._clean_before is False
        calls[:] = []
        real_ensure = page._ensure_page_data
        real_render = page._render_page_image
        _PD.get_client = lambda: FakeClient()
        page._ensure_page_data = lambda p: None
        page._render_page_image = lambda p: _EK.Image.new(
            "L", (_EK.SCREEN_W, _EK.SCREEN_H), 255)
        try:
            v2 = page._push_pages_job([0])()
        finally:
            _PD.get_client = real_get
            page._ensure_page_data = real_ensure
            page._render_page_image = real_render
        assert v2["cleaned"] is False, v2
        assert len(calls) == 1, calls

        # 还原为开启（保持后续真机测试与默认行为一致）
        page.clean_before_var.set(True)
        page.on_clean_before_toggle()
        assert page._clean_before is True

    check("仪表盘：换页前自动清屏 4 次", t_dash_clean_before_push)

    def t_dash_flip_logic():
        """旋钮翻页：序号循环、推送中只记最后一次、推送结束自动补推。"""
        page = app.pages["dashboard"]
        n = len(page._pages)
        assert n >= 3
        calls = []
        real_go = page._flip_go
        page._flip_go = lambda idx: calls.append(idx)

        page._pushing = False
        page._busy = False
        page._shown = 0
        page._flip_pending = None
        page._flip_request(1)
        assert calls == [1], calls
        page._flip_request(-1)
        assert calls[-1] == n - 1, calls          # 上一页循环到末页

        # 推送中：只保留最后一次请求，不连发
        page._pushing = True
        page._flip_request(1)
        page._flip_request(1)
        assert len(calls) == 2, calls
        assert page._flip_pending is not None
        page._pushing = False
        page._after_push()                          # 推送结束 → 补推一次
        assert len(calls) == 3, calls
        assert page._flip_pending is None

        # 分区局部刷新只在当前屏是仪表盘时生效
        page._shown = next(i for i, p in enumerate(page._pages)
                           if p.get("kind") == "dashboard")
        assert page._shown_kind() == "dashboard"
        page._shown = next(i for i, p in enumerate(page._pages)
                           if p.get("kind") != "dashboard")
        assert page._shown_kind() != "dashboard"

        page._flip_go = real_go
        page._shown = 0
        page._flip_pending = None

        # 旋钮翻页卡片控件存在且默认关闭
        assert page.flip_switch.get() is False
        assert 5.0 <= page._flip_step_deg() <= 360.0

    check("仪表盘：旋钮翻页逻辑（循环/排队/当前屏判定）", t_dash_flip_logic)

    def t_dash_refresh_shown():
        """真机刷新当前屏（设备端只保留一张图）。"""
        import time as _t
        page = app.pages["dashboard"]
        if page._sched_running:
            page.stop_scheduler()
        for _ in range(300):
            root.update()
            _t.sleep(0.02)
            if (not page._pushing and not page._busy and not page._jobs
                    and page._q.empty()):
                break
        page._shown = 0
        page.on_refresh_shown()
        for _ in range(900):
            root.update()
            _t.sleep(0.05)
            txt = str(page.pages_status.cget("text"))
            if txt.startswith("✓") or txt.startswith("✗"):
                break
        txt = str(page.pages_status.cget("text"))
        print("    pages_status =", repr(txt))
        assert txt.startswith("✓"), txt

    check("仪表盘：刷新当前屏（真机）", t_dash_refresh_shown)

    def t_dash_flip_push():
        """模拟旋钮转一格 → 主线程消费 → 真机翻到下一页。"""
        import time as _t
        page = app.pages["dashboard"]
        if page._sched_running:
            page.stop_scheduler()
        for _ in range(300):
            root.update()
            _t.sleep(0.02)
            if (not page._pushing and not page._busy and not page._jobs
                    and page._q.empty()):
                break
        page._shown = 0
        page._q.put(("flip", 1, None, None))     # 相当于 KnobFlipper 回调
        page._ensure_poll()
        for _ in range(900):
            root.update()
            _t.sleep(0.05)
            txt = str(page.pages_status.cget("text"))
            if "旋钮翻页 →" in txt and (txt.startswith("✓")
                                        or txt.startswith("✗")):
                break
        txt = str(page.pages_status.cget("text"))
        print("    pages_status =", repr(txt))
        assert txt.startswith("✓"), txt
        assert page._shown == 1, page._shown
        assert page._sel_page == 1, page._sel_page

    check("仪表盘：旋钮翻页事件 → 真机翻到下一页", t_dash_flip_push)

    def t_shutdown():
        app.shutdown()

    check("退出清理", t_shutdown)

    root.destroy()

    if errors:
        print("\n===== FAILURES =====")
        for n, tb in errors:
            print("---", n)
            print(tb)
        return 1
    print("\nUI INTEGRATION: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
