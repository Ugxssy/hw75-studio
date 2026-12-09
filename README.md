# HW-75 Studio — 瀚文75 控制中心

**版本：1.17.0**

面向 **瀚文75（HelloWord HW-75）** 键盘的 Windows 桌面控制软件，
把键盘（YDKB 固件）与 Dynamic 扩展模块（墨水屏 + 力反馈旋钮）的全部功能
集中到一个界面里。

## 功能总览

| 页面 | 功能 | 实现方式 |
| --- | --- | --- |
| 🏠 设备总览 | 键盘 / Dynamic / Bootloader 三设备实时状态 | USB 枚举轮询（VID/PID + 产品名识别） |
| ⌨ 按键测试 | 81 键可视化测试、事件日志、全键无冲（NKRO）检测 | Windows 低级键盘钩子 `WH_KEYBOARD_LL` |
| 🔀 改键 · 宏 | 单键改键、按键屏蔽、序列宏；全局或按应用（进程）生效；宏录制/试播 | 钩子拦截 + `SendInput` 注入（失败自动回退 `keybd_event`） |
| 🧩 配列编辑 | 读取 YDKB 固件（.uf2/.hex/.bin）→ 编辑 8 层 × 8 行 × 16 列配列 → 导出 UF2/BIN/HEX 或 ydkb 预设。**图形化实物键盘**（白壳 + 奶油/藏蓝/薄荷键帽，86 键含触摸条）、Layer 0–7 标签、查看其它层时键帽底部显示 Layer 0 侧刻、右侧「原功能 → 当前功能 + 还原」分配面板与分类动作选择器；矩阵视图保留为次要切换 | 固件镜像解析（配列区 flash 0x0800F000，偏移 0xB000）+ `data/keyboard_layout.json` 键位几何 |
| 💾 固件助手 | 刷写模式（U 盘）检测、固件选择、一键复制刷写、重启观察 | 可移动磁盘枚举 + 文件复制 |
| 📖 Fn 速查 | YDKB 内置快捷键 / ZMK Fn 层 / Dynamic 操作 三套速查表 | 静态数据（源自官方文档与 keymap） |
| 📊 墨水屏 | **设备三屏翻页列表**：第 1 屏仪表盘（硬件/时钟/日历/天气）、第 2 屏大模型用量与余额、第 3 屏未来 5 天天气；缩略图卡片、选中态、轮播箭头、虚线添加位、放大预览/左移/右移/删除、保存顺序与图片；**按页号整屏推送**与第 2/3 屏定时自动刷新、**旋钮翻页（电脑侧代翻，转一格换一屏）**；**通知页**卡片；软件内仍保留两页翻页（第 2 页为 MiMo 查询）（页头 ‹ 1/2 › 切换）。第 1 页：**打开软件即自动刷新**（设备未连转后台静默等待、连上即启动）；墨水屏分区局部刷新：硬件信息(2s)/时钟(60s)/日历(1h)/天气(30min)；和风天气配置与城市搜索；整屏预览；清除残影。第 2 页：**小米 MiMo 大模型 Token 用量与余额查询**——sk- 按量付费显示余额与每日 token 用量/消费/请求数，tp- Token Plan 显示套餐积分与计费周期，Key 按前缀自动识别 | `usb_comm` 区域推图（x/y/w/h/partial）+ 和风天气 API + MiMo 平台账务 OpenAPI |
| 🎛 Dynamic 模块 | 版本查询、电机实时状态、旋钮 8 模式 + 5 层手感在线配置、RGB 灯效/指示灯控制、墨水屏推图（图片/时钟/文字/进度条模板） | ZMK `usb_comm` 协议（HID 0xFF14/0x01） |

## 核心设计：两颗独立 MCU，两条通路

```
┌─────────────────────┐   USB HID    ┌──────────────────────────┐
│  键盘主体 (F103)     │ 0xFEED:2275  │  YDKB 固件               │
│  产品名 USB_D 前缀   │◄────────────►│  无通信接口 → 软件级实现   │
└─────────────────────┘              └──────────────────────────┘
┌─────────────────────┐   USB HID    ┌──────────────────────────┐
│  Dynamic 模块 (F405) │ 0x1D50:615E  │  ZMK 固件 usb_comm       │
│  usage 0xFF14/0x01   │◄────────────►│  可完全在线控制 ✅        │
└─────────────────────┘              └──────────────────────────┘
```

- **YDKB 固件没有 USB 通信接口**（官方设计原则），改键/灯效无法在线读写——
  本软件用「系统级钩子」在 Windows 侧实现改键与宏，对任何固件都生效。
- **Dynamic 模块是 ZMK 固件**，暴露 `0xFF14/0x01` 私有 HID 接口，
  本软件完整实现了其 `usb_comm` 协议，可在线读写全部配置。

## 环境要求

- Windows 10/11
- Python 3.9+（开发环境 3.9.13）
- 依赖：`tkinter`（标准库）、`hidapi`（`pip install hidapi`）、`pillow`（`pip install pillow`）、`psutil`（`pip install psutil`，仪表盘硬件信息区；缺失时该区留空）

```powershell
pip install hidapi pillow psutil
python main.py
```

## 项目结构

```
hw75-studio/
├── main.py                # 入口（关闭 → 驻留系统托盘，托盘菜单退出）
├── core/
│   ├── device.py          # 设备探测中心（键盘/Dynamic/Bootloader 枚举与轮询）
│   ├── keyhook.py         # 键盘引擎：低级钩子、改键规则、宏录制回放、注入通道探测
│   ├── paths.py           # 源码/打包双环境路径（_MEIPASS 只读资源 vs exe 同目录可写配置）
│   ├── store.py           # 配置持久化（data/config.json，原子写 + 损坏备份）
│   ├── usbcomm.py         # ZMK usb_comm 协议客户端（分包/组包/protobuf/语义 API）
│   ├── pb.py              # 极简 protobuf 编解码（varint/length-delimited）
│   ├── firmware.py        # YDKB 固件镜像：Intel HEX / UF2 解析与打包、配列区读写
│   ├── keymap.py          # 8×8×16 配列模型、action 编解码、ydkb 预设编解码
│   ├── dashboard.py       # 墨水屏仪表盘分区渲染（硬件/时钟/日历/天气）
│   ├── weather.py         # 和风天气 API（实况 + 7 天预报）、城市列表、配置读写、缓存限流
│   ├── mimo.py            # 小米 MiMo 用量/余额查询（tp- 套餐 / sk- 按量自动分流）
│   ├── eink.py            # 墨水屏图像转换 + 模板（时钟/文字/进度条/图案）+ 清屏序列
│   ├── eink_pages.py      # 第 2/3 屏渲染：大模型用量与余额、未来 5 天天气
│   ├── knob_flip.py       # 旋钮翻页（电脑侧）：静默模式 + 40Hz 电机角度轮询 → 方向步进
│   └── tray.py            # 系统托盘（纯 ctypes Shell_NotifyIcon，不依赖 pystray）
├── data/
│   ├── keyboard_layout.json  # 82 键几何与键帽配色（由 tools/gen_keyboard_layout.py 生成）
├── ui/
│   ├── app.py             # 主窗口（侧边导航 + 页面容器 + 状态栏 + 日志）
│   ├── widgets.py         # 共享控件（卡片、对话框、键值选择器）
│   ├── page_home.py       # 设备总览
│   ├── page_test.py       # 按键测试（81 键 + NKRO 检测）
│   ├── page_remap.py      # 改键 · 宏
│   ├── page_keymap.py     # 配列编辑（读固件 → 编辑 → 导出 UF2/BIN/HEX/预设）
│   ├── page_firmware.py   # 固件助手
│   ├── page_fn.py         # Fn 速查
│   ├── page_dashboard.py  # 墨水屏三屏翻页列表 + 分区局部刷新 + 天气/MiMo 查询
│   └── page_dynamic.py    # Dynamic 模块（版本/旋钮/RGB/墨水屏）
├── data/                  # config.json（用户配置）、ydkb_hw75.json（物理配列）、
│                          # ydkb_keycodes.json（键码表）
├── assets/app_icon.*      # 键盘图样图标（ico 多尺寸 / png），由 make_icon.py 生成
├── assets/weather/        # 仪表盘素材（天气图标、数字图、像素字体、城市 CSV）
├── settings.ini           # [weather] 和风天气 key/城市、[mimo] MiMo API Key（仅本机）
├── ref/                   # 协议与配列参考（proto、handler 源码、keymap、设备树）
├── make_icon.py           # 图标生成脚本（PIL 绘制键盘图样 → ico/png）
├── build_exe.bat          # PyInstaller 打包脚本（→ dist\HW-75 Studio.exe）
├── smoke_all.py           # 全页面冒烟测试
├── test_ui_integration.py # UI 集成测试（配列读改导出 + 仪表盘真机推送）
└── test_tray_close.py     # 关闭转后台行为测试（支持传入 exe 路径测打包产物）
```

## 协议实现要点（ref/ 逆向自 ZMK 固件源码）

- **接口**：`usage_page=0xFF14, usage=0x01`，Report ID=1，报告长 64 字节
- **H2D 分包**：`[0x01][len][payload...]`，单包 payload ≤ 62 字节；
  满包（62）表示还有后续，末包 <62；消息长度恰为 62 倍数时补发空包收尾
- **D2H 收包**：消息体为 nanopb delimited（varint 总长 + 消息体），
  按长度前缀判断是否收齐
- **消息体**：protobuf proto2；H2D 的 payload 必须包进 oneof 对应字段号
  （如 `rgb_control=4`、`eink_image=5`、`rgb_state=7`），否则设备会把
  payload 内部字节误解析成第二个 action
- **响应竞态**：设备偶发延迟响应排在新响应之前，客户端按 action 校验、
  丢弃错包重读，最多重发 2 次
- **墨水屏**：全屏 128×296 = 4736 字节（板级 `MAX_BYTES_FIELD_SIZE=8192`）；
  设备侧校验 `image_len == width*height/8`；支持全屏刷新与局部刷新（partial）

## 测试

```powershell
python smoke_all.py            # 8 页面全量冒烟（无需真机）
python test_ui_integration.py  # UI 集成：配列读改导出 + 仪表盘真机推送
python test_tray_close.py      # 关闭 → 托盘驻留 → 托盘恢复 全链路
python test_auto_refresh.py    # 打开即自动刷新 6 场景（静默等待/设备就绪/常驻/手动停止/三连败恢复）
python test_sched_due.py       # 仪表盘调度推送 due 路径（状态机归位，无需真机）
python test_eink_bits.py       # 墨水屏图案位语义（bit=1=白，与图片推送路径一致性）
python test_visual_mapping.py  # 配列编辑矩阵/视觉视图 HID 映射（无需真机）
python test_concurrent_usb.py  # 并发 USB 回归：自动刷新推送 × Dynamic 页活动（需真机，历史崩溃场景）
python -m core.mimo            # MiMo 查询模块离线自检（Key 分流/解析/日期区间，不联网）
```

真机验证（需接好键盘 + Dynamic 模块）：版本查询、旋钮 5 层配置回读、
RGB 开关/精确写入、指示灯写读、电机实时角度、墨水屏棋盘格/图片推送、
仪表盘 5 分区局部刷新（含和风天气实时数据）、清屏 4 帧，
均已在 HW-75 实机通过。

## 界面设计

视觉语言对齐 RayKey for HW75 配置台，键帽配色取自瀚文75 实物：

- 顶栏 `#132e32`（品牌徽标 + 区域导航「主页 / 键盘 / 扩展 / 工具」+ 设备状态）
- 下划线标签页切换页面；页面底 `#f1f5f4`，卡片纸白 `#ffffff` + 细描边 `#cbd8d6`
- 主色薄荷 `#00776a`，选中态 `#d9f1e9`；焦点环 `#ed9e49`
- 键帽：奶油字母键 `#f4efe3`、藏蓝修饰键 `#3f5f8a`、薄荷空格 `#86d9bd`
- 组件全部自绘（`ui/theme.py`）：圆角按钮、分段控制器、拨动开关、下划线标签、立体键帽

## 墨水屏三屏

| 屏 | 内容 | 数据来源 |
| --- | --- | --- |
| 第 1 屏 | 仪表盘：CPU/内存、时钟、日历、今日天气 | 本机 psutil + 和风天气实况 |
| 第 2 屏 | 大模型用量与余额：可用余额/现金/赠金/授信、近 N 天 token 与请求数、7 日柱状图；套餐 Key 显示剩余积分与周期进度 | 小米 MiMo 平台 OpenAPI |
| 第 3 屏 | 未来 5 天天气：最高/最低温趋势折线 + 每日天气图标与温度区间 | 和风天气 `/v7/weather/7d`（失败回退 3d） |

- **设备端不存页**：固件 `eink_app.c` 收到图直接 `display_write`，`EinkImage.id` 只被回显，
  所以同一时刻只有一张图；「刷新当前屏」只重推当前显示的那一屏。
- **旋钮翻页（电脑侧代翻）**：固件里旋钮只发主机按键、模块按键只喂 OLED 小屏，都接不到墨水屏。
  开启后软件把旋钮切到静默模式（`demo=true` → `knob_set_encoder_report(false)`，
  旋钮不再发音量/滚轮等按键、手感不变），以 40Hz 轮询 `MOTOR_GET_STATE` 的 `current_angle`，
  累计满「每格角度」（默认 30°）翻一屏，可反转方向；关闭时还原 `demo=false` 并回写各层手感配置。
- **换页前自动清屏 4 次**：每次整屏推送（推送此页 / 刷新当前屏 / 旋钮翻页）之前，
  先执行 4 次黑白交替全刷（黑→白→黑全刷→白全刷，同 `core.eink.clean_frames`）清除上一屏残影；
  界面「换页前自动清屏 4 次」复选框可关闭，配置落 `settings.ini [eink] clean_before_push`。
  因此单次换页约需 15~20 秒（清屏约 12 秒 + 整屏刷新约 3 秒）。
- 自动刷新运行时每 10 分钟（可在界面修改，60~86400 秒）重推一次当前屏；
  分区局部刷新只在当前屏是仪表盘时生效，避免画到别的屏上。
- 第 2 屏数据在推送前自动补齐（MiMo Key 未配置时显示「尚未查询」占位）。

## 运行时行为

- **打开软件即自动刷新仪表盘**：启动 400ms 后静默预建仪表盘页并启动调度，
  无需手动点按钮、无需切到仪表盘页；设备未连接时不弹任何对话框，
  转入「等待 Dynamic 模块连接」，模块连上后自动开始刷新；
  连续 3 次推送失败会自动停止并在设备恢复后自动重启；
  用户手动停止后不再自动拉起（切页/离开页面不会中断刷新）。
- **仪表盘翻页**：页头右侧 ‹ 1/2 › 切换两页，第 1 页（墨水屏刷新）功能与
  布局完全不变；MiMo 查询在后台线程执行、走既有串行任务队列，不阻塞界面。
- **MiMo 用量查询**：Key 存 `settings.ini` `[mimo]` 段（与天气配置共存、仅本机）；
  按前缀自动分流——`tp-`/`ttp-` 查套餐积分与计费周期，`sk-` 查余额 +
  区间每日 token 用量（UTC 自然日，最早 2026-09-01，单次 ≤31 天）；
  两种 Key 官方不可混用，填错前缀会在请求前直接拒绝。
- **开机自动启动**：已写入注册表 `HKCU\...\CurrentVersion\Run`
  （值名 `HW-75 Studio`，指向 `dist\HW-75 Studio.exe`），登录 Windows 后自动运行。
  取消方法：`reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "HW-75 Studio" /f`
  （或在任务管理器「启动应用」中禁用）。
- **点击窗口关闭按钮不会退出程序**：窗口隐藏并驻留系统托盘，
  设备轮询与仪表盘自动刷新继续在后台运行。
- 托盘**左键**或右键菜单「打开 HW-75 Studio」恢复窗口。
- 托盘**右键菜单「退出程序」**才会真正停止线程并退出。

## 打包为 exe

```powershell
build_exe.bat        # 或直接运行其中的 pyinstaller 命令
```

产物：`dist\HW-75 Studio.exe`（单文件、无控制台窗口、内嵌键盘图标，约 21 MB）。

打包要点：

- **单文件 onefile + `--windowed`**：解包到临时目录运行，无黑框。
- **图标**：`--icon assets\app_icon.ico` 嵌入 exe（资源管理器/快捷方式），
  运行时窗口与系统托盘同样使用该键盘图样
  （窗口 `iconphoto`/`iconbitmap`，托盘 `LoadImageW` 从 ico 加载）。
- **路径适配**（`core/paths.py`）：只读资源（天气素材、默认配置、图标）从
  解包目录 `sys._MEIPASS` 读取；可写配置（`settings.ini`、`data/config.json`）
  放在 **exe 同目录**，首次启动自动把随包默认配置迁移过去（幂等、不覆盖已有），
  因此升级替换 exe 不丢用户配置。
- **体积**：`--exclude-module numpy`（Pillow 可选依赖，本程序不用），
  35 MB → 21 MB。
- **验证**：`python test_tray_close.py "dist\HW-75 Studio.exe"` 对打包产物跑
  关闭转后台 + 托盘恢复 + 窗口图标断言。

## 已知限制

- YDKB 固件的 Fn 层具体键位由 ydkb.io 生成时决定，软件无法读取
  （速查页收录的是固件内置、免配置的快捷键）。
- 改键注入在部分安全软件环境下可能被拦截（钩子仍能拦截到按键）。
- 墨水屏全屏刷新需 3–8 秒（电子纸物理特性），期间界面显示进度提示。

## 配置与密钥安全

本软件需要两个 API Key，**均只保存在本机 `settings.ini`，不会上传**：

| 配置项 | 用途 | 获取 |
| --- | --- | --- |
| `[weather] key` | 和风天气 API Key | https://dev.qweather.com/ 控制台 |
| `[weather] location` | 城市 Location ID | 软件内「搜索城市…」 |
| `[mimo] key` | 小米 MiMo API Key（`sk-` 按量 / `tp-` 套餐） | https://platform.xiaomimimo.com/ |

首次使用：

```powershell
copy settings.ini.example settings.ini   # 然后填入自己的 Key
python tools/fetch_city_list.py          # 下载和风城市列表（可选，用于城市搜索）
```

> `settings.ini`、`data/config.json`、`error.log` 已被 `.gitignore` 排除。
> **切勿把真实 API Key 提交到公开仓库**——一旦泄露请立即到对应平台吊销重置。

## 许可证

本项目以 **[MIT 许可证](LICENSE)** 发布。

仓库中包含的第三方组件（缝合像素字体 OFL-1.1、UpdateWeather 素材 MIT、
和风天气图标 CC BY 4.0 等）采用各自的许可证，**完整清单与署名要求见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**。

本项目在开发过程中参考了以下开源项目（**未包含其源码**）：

| 项目 | 许可证 | 参考内容 |
| --- | --- | --- |
| [peng-zhihui/HelloWord-Keyboard](https://github.com/peng-zhihui/HelloWord-Keyboard) | GPL-3.0 | HW-75 硬件规格 |
| [xingrz/zmk-config_helloword_hw-75](https://github.com/xingrz/zmk-config_helloword_hw-75) | MIT | Dynamic 模块 `usb_comm` 协议 |
| [HellSakura/UpdateWeather](https://github.com/HellSakura/UpdateWeather) | MIT | 仪表盘分区布局、天气素材 |
| [Huiyicc/hw75-tools](https://github.com/Huiyicc/hw75-tools) | 无许可证 | 仅参考功能形态，未复制代码 |
| [qwd/Icons](https://github.com/qwd/Icons) | MIT / CC BY 4.0 | 天气图标设计 |
| [TakWolf/fusion-pixel-font](https://github.com/TakWolf/fusion-pixel-font) | OFL-1.1 | 像素字体（已随仓库分发） |

### 数据来源署名

天气数据来自 **和风天气（QWeather）** —— https://www.qweather.com
天气图标来自 **和风天气图标 QWeather Icons** · © QWeather · CC BY 4.0

> 使用本软件即表示你同意遵守
> [和风天气开发者许可协议](https://staticpages.qweather.com/legal/developers-eula.html)：
> 不得将服务用于违反法律法规的行为、不得干扰其服务器、
> 不得将许可服务组成与其开发服务类似的产品。

### 商标声明

「瀚文」「HelloWord」「HW-75」「和风天气®」「QWeather®」「小米」「MiMo」
均为各自权利人的产品名称或商标。本项目为独立的第三方开源工具，
与上述权利人无任何关联，也未获其赞助、担保或认可。
