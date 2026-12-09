# 第三方组件与参考来源声明

本项目（HW-75 Studio）以 MIT 许可证发布。下表列出仓库中包含的第三方组件、
其许可证，以及本项目在开发过程中参考但**未包含**其代码的来源。

---

## 一、仓库中包含的第三方组件

### 1. 缝合像素字体 / Fusion Pixel Font

- **文件**：`assets/weather/fusion-pixel-10px-monospaced-zh_hans.ttf`、
  `assets/weather/fusion-pixel-12px-monospaced-zh_hans.ttf`
- **作者**：TakWolf（狼人小林）等
- **来源**：https://github.com/TakWolf/fusion-pixel-font
- **许可证**：字体本体采用 **SIL Open Font License 1.1**（保留字体名称
  「缝合像素 / Fusion Pixel」）；其构建程序采用 MIT。
- **用途**：墨水屏单色渲染的中文与数字显示。

> OFL 1.1 要求：分发原始字体文件时需附带许可证全文。
> 许可证原文见 https://github.com/TakWolf/fusion-pixel-font/blob/master/LICENSE
> 该字体未作任何修改，原样分发。

### 2. UpdateWeather 的天气图标与素材

- **文件**：`assets/weather/` 下的天气图标（`100.jpg` … `515.jpg`，60 个）、
  数字图片（`0.png` … `9.png`）、装饰图（`cpu.png`、`men.png`、`nowtemp.png`、
  `wave.png`、`minus.png`、`temp_unit.png`、`line.png` 等）、
  中文天气名图片（`晴.png`、`多云.png` … 24 个）
- **来源**：https://github.com/HellSakura/UpdateWeather
- **作者**：HellSakura
- **许可证**：**MIT**（Copyright (c) 2023 HellSakura）
- **用途**：墨水屏天气区与仪表盘的图标、装饰元素。

> `core/dashboard.py`（仪表盘渲染）与 `core/weather.py`（天气获取）
> 的分区布局与部分实现思路源自该项目，已按 MIT 要求保留其版权声明。
> 本项目在此基础上做了重构：渲染与推送解耦、错误分类、缓存限流、
> 未来 5 天预报、CityList 查询等。

### 3. 和风天气图标 / QWeather Icons（间接）

上述第 2 项中的天气图标，其**图标设计**源自和风天气开源图标项目：

- **来源**：https://icons.qweather.com/ （仓库 https://github.com/qwd/Icons ）
- **版权**：© QWeather
- **许可证**：项目代码 MIT；**图标设计采用 CC BY 4.0**
- **CC BY 4.0 要求**：署名 —— 需注明来源、作者，并说明是否作过修改。

> 本项目未修改图标内容，仅按墨水屏单色屏要求转换为灰度显示。

---

## 二、本项目参考但未包含其代码的来源

以下项目的源码**不在本仓库中**，本项目仅参考其公开文档、协议定义或界面形态。
如需查看原文，请访问对应仓库。

### 4. HelloWord-Keyboard（瀚文75 键盘硬件）

- **来源**：https://github.com/peng-zhihui/HelloWord-Keyboard
- **许可证**：GPL-3.0
- **参考内容**：HW-75 硬件设计、Dynamic 扩展模块的硬件规格。
- **说明**：本项目**未复制其任何源码**，故不构成 GPL 衍生作品。

### 5. zmk-config_helloword_hw-75（Dynamic 模块 ZMK 固件）

- **来源**：https://github.com/xingrz/zmk-config_helloword_hw-75
- **许可证**：MIT（Copyright (c) 2022-2023 XiNGRZ）
- **参考内容**：`usb_comm.proto` 协议定义（Action 枚举、消息字段）、
  `handler_eink.c` / `handler_knob.c` 的行为语义。
- **说明**：`core/usbcomm.py` 与 `core/pb.py` 是本项目**独立编写的 Python 实现**
  （HID + nanopb protobuf 编解码），用于与该固件通信；
  未包含其 C 源码。固件源码仅在开发期置于本地 `ref/` 目录参考，
  该目录已被 `.gitignore` 排除，**不随本仓库分发**。

### 6. hw75-tools（瀚文键盘官方上位机）

- **来源**：https://github.com/Huiyicc/hw75-tools
- **许可证**：**无开源许可证**（保留所有权利）
- **参考内容**：仅参考其公开的协议用法与功能形态。
- **说明**：本项目**未复制其任何源码或数据**。其 `devices.cpp` / `hid_msg.proto`
  等文件仅在开发期置于本地 `ref/` 目录，**不随本仓库分发**。

### 7. RayKey for HW75（网页配置工具）

- **来源**：https://raykey.swroom.com:10443/
- **许可证**：站点未声明任何开源许可证
- **参考内容**：仅参考其**界面视觉形态**（实物键盘图形、Layer 标签、
  分配面板的布局思路），作为 UI 设计灵感。
- **说明**：本项目**未使用其任何代码、SVG 坐标数据或素材**。
  `data/keyboard_layout.json` 的键帽几何由
  `tools/gen_keyboard_layout.py` 依据标准 75% ANSI 配列的
  **键单位网格**（硬件物理事实）加本项目自定渲染参数独立生成；
  键帽配色取自瀚文75 实物。

### 8. YDKB（键盘固件与在线编辑器）

- **来源**：https://ydkb.io/
- **参考内容**：HW-75 的配列区地址（flash `0x0800F000`，镜像偏移 `0xB000`）、
  8 层 × 8 行 × 16 列的配列结构、键码表。
- **说明**：`data/ydkb_keycodes.json` 与 `data/ydkb_hw75.json`
  记录的是**硬件与固件格式的事实数据**（键码值、配列地址、物理键位顺序），
  用于解析与生成固件。YDKB 固件本身为第三方产品，本项目不包含其固件文件。

### 9. 小米 MiMo 开放平台

- **来源**：https://platform.xiaomimimo.com/
- **参考内容**：账务 / 用量查询 OpenAPI 的接口定义。
- **说明**：`core/mimo.py` 为本项目独立编写的接口客户端。

---

## 三、不随仓库分发的数据

### 和风天气城市列表

- **文件**：`assets/weather/China-City-List-latest.csv`（**已排除，不入库**）
- **来源**：https://github.com/qwd/LocationList
- **原因**：该仓库**未附带开源许可证**（默认保留所有权利），且
  [和风天气开发者许可协议](https://staticpages.qweather.com/legal/developers-eula.html)
  第 2.4.4 条禁止向第三方再分发许可服务的全部或部分。
- **获取方式**：运行 `python tools/fetch_city_list.py` 自行下载。
  未下载时城市搜索不可用，但软件会降级为手动填写 Location ID，其余功能正常。

---

## 四、数据来源署名（运行时）

本软件在运行时调用以下在线服务，展示其数据时请遵守对应条款：

| 服务 | 署名要求 |
| --- | --- |
| **和风天气 / QWeather** | 必须注明来源「和风天气」或「QWeather」，并完整展示 API 响应 `metadata.attributions` 中的全部内容（不得删减改写）。详见 https://dev.qweather.com/docs/terms/attribution/ |
| 小米 MiMo 开放平台 | 依其平台服务条款 |

> 和风天气同时要求：不得将服务用于任何违反中国法律法规的行为；
> 不得干扰其服务器；不得将许可服务组成一个与其开发服务类似的产品。

---

## 五、Python 依赖

| 包 | 许可证 | 用途 |
| --- | --- | --- |
| [hidapi](https://github.com/trez/pyhidapi) | MIT | HID 设备通信 |
| [Pillow](https://python-pillow.org/) | MIT-CMU | 墨水屏图像渲染 |
| [psutil](https://github.com/giampaolo/psutil) | BSD-3-Clause | CPU / 内存信息 |
| tkinter | Python Software Foundation License | GUI（标准库） |

---

## 六、商标

「瀚文」「HelloWord」「HW-75」为各自权利人的产品名称 / 商标；
「和风天气®」「QWeather®」为和风天气的注册商标；
「小米」「MiMo」为小米集团的商标。
本项目为独立的第三方开源工具，与上述权利人无任何关联，
也未获其赞助、担保或认可。
