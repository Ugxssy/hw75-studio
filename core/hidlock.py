# -*- coding: utf-8 -*-
"""hidapi 全局互斥锁：枚举（hid.enumerate）与设备 I/O 不得并发。

背景：hidapi 的 Windows 实现在 ``hid.enumerate()`` 期间会 CreateFile
打开每个 HID 设备读取字符串信息；它与另一线程对同一设备的
read/write 并发时会导致进程级堆损坏（0xC0000374 / 0xC0000005 崩溃）。

使用方：
- ``core.device.DeviceCenter``：设备轮询线程的 ``hid.enumerate()``
- ``core.usbcomm.UsbComm``：设备打开/关闭与所有 read/write

用 RLock（可重入）以防 UsbComm 内部「持锁方法调用持锁方法」自锁。
独立成模块是为了避免 device ↔ usbcomm 循环导入。
"""
import threading

HID_LOCK = threading.RLock()
