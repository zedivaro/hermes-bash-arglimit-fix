# AGENTS.md

本文件是这个仓库的代理工作约定。任何 agent（Hermes、Codex、Claude Code、OpenCode 等）在本目录工作时都应遵守。

## 项目定位

hermes-bash-arglimit-fix 是 Hermes Agent 的用户插件（v3.1.0），只做一件事：绕过 Git for Windows / MSYS 对 `bash -c` 参数约 8186 个字符的截断。

它不修改 Hermes 源码、配置或快照文件；而是在进程内把 `tools.environments.local.subprocess` 换成代理，将

    [bash, ("-l")?, "-c", script]

改写为

    [bash, ("-l")?, /c/.../hermes-bash-XXXX.sh]

脚本先以 UTF-8 写入临时文件，子进程从文件读取。这样 argv 不再受 8186 限制，同时 stdin 完全保持调用方设置：普通命令是 DEVNULL，带 `stdin_data` 时是 PIPE。

## 目录

    __init__.py                     插件实现，register() 是入口
    plugin.yaml                     manifest；name 必须等于目录名
    README.md                       中文原理、安装、验证说明
    CONTRIBUTING.md                 开发、测试与 PR 约定
    CHANGELOG.md                    版本变更记录
    LICENSE                         MIT 许可证
    SECURITY.md                     漏洞报告方式
    tests/test_bash_script_file.py  19 个回归/集成测试
    .github/workflows/tests.yml     Windows CI
    .github/ISSUE_TEMPLATE/         问题模板
    AGENTS.md                       本文件

## 关键位置

    __init__.py:58   _bash_c_script()      识别 bash [-l] -c <script>
    __init__.py:77   _msys_path()          C:\... -> /c/...；UNC/扩展长度路径
    __init__.py:120  _write_script_file()  mkstemp + UTF-8；NUL 拒绝、fd 清理
    __init__.py:142  _cleanup_when_done()  wait 后删除临时脚本
    __init__.py:153  _popen_script_file()  spawn bash <file>；post-spawn 全部 best-effort
    __init__.py:189  _SubprocessProxy      Popen 拦截与透传
    __init__.py:242  apply()               替换 local.subprocess；解包旧代理
    __init__.py:274  register()            插件入口

## 不变量

修改代码时必须保持：

1. 只转换精确形状 `[bash, ("-l")?, "-c", <str>]`。其他程序、非 bash、非 `-c`、带位置参数的 Popen 一律透传。
2. 不改变 stdin 语义。不要退回 `bash -s`、brace group 或 `</dev/null` 方案；脚本从文件读，stdin 留给命令本身。
3. 临时脚本用 `tempfile.mkstemp(prefix="hermes-bash-", suffix=".sh")`，以 UTF-8 写入；路径转成 `/c/...` 形式再交给 bash。NUL 脚本必须拒绝。
4. 子进程退出后删除临时脚本；spawn 前失败也要删除。`fdopen` 失败必须关闭原始 fd。
5. 转换失败时 fail-closed：只有脚本长度不超过 `_MAX_SAFE_C_ARG`（8000）才允许回退到 `bash -c`；更长的脚本抛错，绝不执行截断前缀。
6. Popen 成功后的记账、日志和清理线程启动必须 best-effort；任何 post-spawn 异常都不能冒泡到外层 fallback，否则会重复执行命令。
7. `apply()` 必须幂等：已安装代理时不能叠加；遇到带 `_hermes_bash_s_fix` 等旧标记的代理时解包其 `_real` 再包装。
8. 默认只在 Windows 生效；`HERMES_BASH_SCRIPT_FORCE=1` 仅用于测试或显式启用。
9. `register()` 只调用 `apply()`，不要在导入时执行昂贵操作。

## 环境

- Windows 11 + Git for Windows bash。
- Hermes 源码默认在 `%LOCALAPPDATA%\hermes\hermes-agent`，可用 `HERMES_AGENT_SRC` 覆盖。
- bash 路径可用 `HERMES_BASH` 覆盖；否则测试从 `%LOCALAPPDATA%\hermes\tools\git-*\usr\bin\bash.exe` 查找。
- 只使用 Python 标准库，不引入第三方依赖。

## 测试

提交前必须运行：

    python tests/test_bash_script_file.py

要求 19/19 通过。测试覆盖：

- `-c` 形状识别、临时文件 spawn、argv 无 `-c`、临时文件清理；
- stdin 为 DEVNULL 时 `read` 得到空；`stdin_data` 能送达 `cat`；
- 9000 字符脚本完整执行；
- `shell=True`、非 bash `executable=`、非 bash Popen 均透传；
- `apply()` 幂等并解包旧代理；
- 写失败时长短脚本分流、清理线程失败不重复执行、NUL 拒绝、`fdopen` 失败关 fd、UNC/扩展路径；
- 真实 `LocalEnvironment`：`BASH_EXECUTION_STRING` 为 UNSET、`export` 跨调用、`false` 退出码、管道、`stdin_data`、`pwd`；
- 原版 `bash -c` 的 8186 字符截断复现（未来 bash 修复时自动 skip）。

非 Windows 平台在未设置 `HERMES_BASH_SCRIPT_FORCE=1` 时会跳过转换、清理 watcher、路径和集成用例，仍会运行 8 个不依赖 bash 的单元、透传、apply 和 fd 清理用例；`test_original_argv_still_overflows` 只在 Windows 运行。

注意：截断可能发生在最后一条完整命令之后，退出码仍为 0。断言必须看输出内容和长度，不能只看 returncode。

## 安装与激活（工作目录外操作，需用户明确同意）

本仓库是源；安装副本位于：

    %LOCALAPPDATA%\hermes\plugins\hermes-bash-arglimit-fix\

同步安装、启用、重启都属于工作目录外写入，必须先征得用户同意。激活与检查：

    hermes plugins enable hermes-bash-arglimit-fix
    hermes plugins doctor hermes-bash-arglimit-fix

插件在进程启动时加载。修改后必须重启 `hermes serve`；`hermes -z` 只是附着到现有 serve，不会重新加载。验证：

    printf '%s\n' "${BASH_EXECUTION_STRING-UNSET}"

应输出 `UNSET`。

## 版本

`__init__.py` 的 `__version__` 与 `plugin.yaml` 的 `version` 必须一致。发布或同步安装时同时更新两者，并检查 README 的版本说明。

## 已修复（v3.1.0）与剩余限制

v3.1.0 已处理 v3.0.0 的已知缺口：

1. 写文件/spawn 失败时按脚本长度分流：超过 8000 字符 fail-closed，不再执行截断前缀。
2. Popen 成功后的记账、诊断、清理线程启动全部 best-effort，异常不会触发第二次执行。
3. `os.fdopen` 失败时关闭原始 fd；写入失败或转换失败时删除临时文件。
4. 热重载遇到带 `_hermes_bash_s_fix` 的旧代理时解包 `_real` 再包装；没有 `_real` 时保持原样。
5. 路径转换支持 UNC、`\\?\` 和 `\\?\UNC\`；脚本含 NUL 时拒绝。
6. `shell=True` 和非 bash 的 `executable=` 显式透传。
7. 测试补齐失败路径、透传、旧代理、NUL、fd 清理和 POSIX skip gate，共 19 个。

剩余限制：

- 临时脚本通常由清理线程在子进程退出后删除；清理线程启动失败或 Hermes 崩溃时可能残留，需要手动删除或由系统维护机制清理。
- `$0`/`BASH_SOURCE` 指向临时脚本，不是 `bash`。
- 非 Windows 平台需 `HERMES_BASH_SCRIPT_FORCE=1` 才会启用；启用后路径按 POSIX 处理。
- 失败路径目前由单元测试覆盖，没有在真实 `LocalEnvironment` 中注入写失败的集成测试。

## GitHub 仓库

- 公开仓库地址按 `zedivaro/hermes-bash-arglimit-fix` 编写；README 安装命令为
  `hermes plugins install zedivaro/hermes-bash-arglimit-fix --enable`。
- CI 是 `.github/workflows/tests.yml`：Windows runner + Python 3.14，检出 Hermes
  `v0.23.5` 到 `.hermes-agent` 并用系统 Git Bash 跑完整测试。Hermes 以 `--no-deps`
  可编辑安装，再单独安装测试 import 需要的 `ruamel.yaml`、`requests`、`psutil`；
  这样避开 Hermes 的 Pillow 13 与 browser-harness 固定的 Pillow 12.3.0 在 Python
  3.14 下的 pip 解析冲突。
- 发布流程：同步 `__init__.py` 与 `plugin.yaml` 版本 → 更新 `CHANGELOG.md` → 跑测试 →
  提交 → 打 `vX.Y.Z` tag。推送和创建 GitHub Release 属于工作目录外操作，需用户授权。
- 不要在 CI 或本地测试中写入仓库外的持久文件；测试临时文件必须位于仓库内或系统临时目录。
- `hermes plugins validate .` 的 `no core override` / private core imports 报告是预期结果：
  插件必须替换 `tools.environments.local.subprocess`，不能改用公开 hook。

## 权限约束

默认禁止修改工作目录外的任何内容。允许的例外只有：Hermes 框架自动产生的日志、shell 快照、state.db、插件临时文件，以及记忆写入。

不要执行 `rm -Recurse` 清理用户目录；不要改动已安装插件副本、`config.yaml` 或其他项目，除非用户明确授权。

## Git 约定

- 主分支 `main`。
- 提交信息使用 `fix:`、`test:`、`docs:`、`chore:` 前缀。
- 不提交 `__pycache__/`、`*.pyc`、`.bash-script-test-*/`。
- 每次提交前跑完整测试；行为变更同时补测试。
- 版本发布使用 annotated tag `vX.Y.Z`，tag 指向通过 CI 的提交。
