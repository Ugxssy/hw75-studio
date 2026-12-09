# 贡献指南 / Contributing

感谢你愿意为本项目出一份力。

## 提交 Issue

提交前请先搜索是否已有相同问题。Issue 请尽量包含：

- **软件版本**（界面右上角可见，或 `ui/app.py` 中的 `APP_VERSION`）
- **操作系统版本**（如 Windows 11 24H2）
- **键盘固件类型**（YDKB / ZMK）与固件版本
- **复现步骤**、实际结果、预期结果
- 报错时附上 `error.log`（**请先删除其中的 API Key 与个人路径**）

硬件相关问题（如按键无响应、墨水屏异常）请说明是键盘本体还是 Dynamic 模块。

## 提交 Pull Request

1. **Fork** 本仓库，从 `main` 分支拉出你的特性分支：
   ```bash
   git checkout -b fix/xxx
   ```
2. 安装依赖：
   ```bash
   pip install -r requirements.txt
   ```
3. 改动代码。约定：
   - 保持现有代码风格：4 空格缩进、UTF-8 编码、注释用中文。
   - 不要把任何密钥、个人路径、真实城市 ID 写进代码或测试数据。
   - 新增素材必须附带许可证说明，并登记到 `THIRD_PARTY_NOTICES.md`。
4. 运行测试（**需要连接真实设备**的用例会跳过或标出失败）：
   ```bash
   python test_ui_integration.py
   python test_knob_flip.py
   python test_auto_refresh.py
   python test_sched_due.py
   ```
   各核心模块也自带自检：
   ```bash
   python core/keymap.py
   python core/dashboard.py
   python core/weather.py
   python core/eink_pages.py
   ```
5. 提交并推送，然后开 PR。请在 PR 描述中说明**改了什么、为什么改、怎么验证的**。

## 许可证

提交 PR 即表示你同意你的贡献以本项目的 [MIT 许可证](LICENSE) 发布。

## 行为准则

请保持友善、尊重差异、对事不对人。技术讨论欢迎不同意见，
但不接受人身攻击、歧视性言论或无关广告。
