# 安全策略 / Security Policy

## 报告漏洞

如果你发现安全漏洞，请**不要**直接提交公开 Issue。

请通过 GitHub 私密安全公告提交：
https://github.com/Ugxssy/hw75-studio/security/advisories/new

提交时请包含：

- 漏洞类型与影响范围
- 复现步骤或概念验证代码
- 受影响的版本号
- 你的建议修复方式（可选）

我会在收到报告后尽快确认并回复，修复后会在 Release 说明中致谢（除非你要求匿名）。

## 密钥安全

本项目**不会**收集、上传或内置任何 API Key。

- 和风天气 API Key、小米 MiMo API Key 只保存在你本机的 `settings.ini`，
  该文件已被 `.gitignore` 排除，不会进入版本库。
- `settings.ini.example` 只含占位值。
- **切勿**把真实 Key 提交到任何公开仓库或粘贴到 Issue / Discussion 中。
- 一旦 Key 泄露，请立即到对应平台吊销并重新生成：
  - 和风天气：https://dev.qweather.com/
  - 小米 MiMo：https://platform.xiaomimimo.com/

## 设备通信

- 软件通过 USB HID 与键盘 / Dynamic 模块通信，只使用厂商公开的 `usb_comm` 协议。
- 写屏、改键、刷写固件等操作都有明确界面入口，**不会**在后台静默执行。
- 刷写固件前请确认固件文件来源可靠，刷错固件可能导致设备无法启动。
