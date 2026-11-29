# Security Policy

## 支持的版本

安全修复进入最新的 `3.1.x` 版本。更早的版本请先升级。

## 报告漏洞

请使用 GitHub 仓库的 **Security → Report a vulnerability**（Private vulnerability
reporting）提交报告，不要在公开 issue 中粘贴利用细节、凭据或完整敏感日志。

报告中请包含：

- 受影响的版本（`plugin.yaml` 或 `__version__`）
- Hermes 版本、Windows 版本和 Git for Windows 版本
- 复现步骤与最小命令
- 影响范围（例如命令注入、任意文件写入、临时文件权限）

这是本地进程内插件，不监听网络端口；安全边界主要是 Hermes 进程内的
`subprocess` 调用、临时脚本文件和路径转换。
