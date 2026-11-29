# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的结构，
版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [3.1.0] - 2026-11-29

### Fixed

- 写文件或 spawn 失败时按脚本长度分流：超过 8000 字符 fail-closed，不再执行被截断的前缀。
- Popen 成功后的记账、诊断和清理线程启动全部 best-effort，异常不会触发第二次 spawn。
- `os.fdopen` 失败时关闭原始 fd；写入或转换失败时删除临时文件。
- 热重载时解包旧版本插件留下的代理，`apply()` 保持幂等。
- 路径转换支持 UNC、`\\?\` 和 `\\?\UNC\`；拒绝无盘符的对象命名空间路径；NUL 脚本拒绝。
- `shell=True` 和非 bash 的 `executable=` 显式透传，不误改写。

### Added

- 19 个回归/集成测试，覆盖失败路径、透传、旧代理、NUL、fd 清理、UNC 路径和真实
  `LocalEnvironment` 端到端行为。
- GitHub 仓库配套：MIT 许可证、Windows CI、贡献指南、变更记录和问题模板。

## [3.0.0] - 2026-11-29

### Added

- 初始公开基线：拦截 `bash [-l] -c <script>`，改写为 `bash <script-file>`，绕过
  Git for Windows / MSYS 的 8186 字符 `-c` 参数截断。
- 临时脚本 UTF-8 写入、子进程退出后清理、stdin 语义保持。
