# AGENTS.md

本文件是这个仓库的代理工作约定。任何 agent（Hermes、Codex、Claude Code、OpenCode 等）在本目录工作时都应遵守。

## 项目定位

hermes-bash-arglimit-fix 是 Hermes Agent 的用户插件（v3.0.0），只做一件事：绕过 Git for Windows / MSYS 对 `bash -c` 参数约 8186 个字符的截断。

它不修改 Hermes 源码、配置或快照文件；而是在进程内把 `tools.environments.local.subprocess` 换成代理，将

    [bash, ("-l")?, "-c", script]

改写为

    [bash, ("-l")?, /c/.../hermes-bash-XXXX.sh]

脚本先以 UTF-8 写入临时文件，子进程从文件读取。这样 argv 不再受 8186 限制，同时 stdin 完全保持调用方设置：普通命令是 DEVNULL，带 `stdin_data` 时是 PIPE。

## 目录

    __init__.py                     插件实现，register() 是入口
    plugin.yaml                     manifest；name 必须等于目录名
    README.md                       中文原理、安装、验证说明
    tests/test_bash_script_file.py  9 个回归/集成测试
    AGENTS.md                       本文件

## 关键位置

    __init__.py:46   _bash_c_script()      识别 bash [-l] -c <script>
    __init__.py:62   _msys_path()          C:\... -> /c/...
    __init__.py:79   _write_script_file()  mkstemp + UTF-8
    __init__.py:90   _cleanup_when_done()  wait 后删除临时脚本
    __init__.py:101  _popen_script_file()  spawn bash <file>
    __init__.py:116  _SubprocessProxy      Popen 拦截与透传
    __init__.py:152  apply()               替换 local.subprocess
    __init__.py:176  register()            插件入口

## 不变量

修改代码时必须保持：

1. 只转换精确形状 `[bash, ("-l")?, "-c", <str>]`。其他程序、非 bash、非 `-c`、带位置参数的 Popen 一律透传。
2. 不改变 stdin 语义。不要退回 `bash -s`、brace group 或 `</dev/null` 方案；脚本从文件读，stdin 留给命令本身。
3. 临时脚本用 `tempfile.mkstemp(prefix="hermes-bash-", suffix=".sh")`，以 UTF-8 写入；路径转成 `/c/...` 形式再交给 bash。
4. 子进程退出后删除临时脚本；spawn 前失败也要删除。
5. `apply()` 必须幂等：已安装代理时不能叠加。
6. 默认只在 Windows 生效；`HERMES_BASH_SCRIPT_FORCE=1` 仅用于测试或显式启用。
7. `register()` 只调用 `apply()`，不要在导入时执行昂贵操作。

## 环境

- Windows 11 + Git for Windows bash。
- Hermes 源码默认在 `%LOCALAPPDATA%\hermes\hermes-agent`，可用 `HERMES_AGENT_SRC` 覆盖。
- bash 路径可用 `HERMES_BASH` 覆盖；否则测试从 `%LOCALAPPDATA%\hermes\tools\git-*\usr\bin\bash.exe` 查找。
- 只使用 Python 标准库，不引入第三方依赖。

## 测试

提交前必须运行：

    python tests/test_bash_script_file.py

要求 9/9 通过。测试覆盖：

- `-c` 形状识别、临时文件 spawn、argv 无 `-c`、临时文件清理；
- stdin 为 DEVNULL 时 `read` 得到空；`stdin_data` 能送达 `cat`；
- 9000 字符脚本完整执行；
- 真实 `LocalEnvironment`：`BASH_EXECUTION_STRING` 为 UNSET、`export` 跨调用、`false` 退出码、管道、`stdin_data`、`pwd`；
- 原版 `bash -c` 的 8186 字符截断复现（未来 bash 修复时自动 skip）。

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

## 当前已知缺口（v3.1 方向）

按严重度排序：

1. 转换失败时无条件回退 `bash -c`；长脚本会执行被截断的前缀。应对已匹配形状 fail-closed，或仅在脚本长度确认安全时回退。
2. Popen 成功后的记账、日志、清理线程异常会冒泡到外层 fallback，导致同一条命令执行两次。spawn 成功后的动作必须全部 best-effort。
3. `os.fdopen` 失败时原始 fd 未关闭；异常路径需要 close + unlink。
4. 热重载遇到旧代理标记只 `return False`，没有解包旧代理的 `_real`。
5. 路径转换未处理 UNC / 扩展长度路径，未拒绝 NUL 和以 `-` 开头的相对路径。
6. 未显式透传 `shell=True` 或非 bash 的 `executable=`。
7. 测试缺失败路径：写失败、post-spawn 异常、清理线程启动失败、长脚本拒绝、NUL、`executable=`、`shell=True`、旧代理替换；也缺 POSIX skip gate。

## 权限约束

默认禁止修改工作目录外的任何内容。允许的例外只有：Hermes 框架自动产生的日志、shell 快照、state.db、插件临时文件，以及记忆写入。

不要执行 `rm -Recurse` 清理用户目录；不要改动已安装插件副本、`config.yaml` 或其他项目，除非用户明确授权。

## Git 约定

- 主分支 `main`。
- 提交信息使用 `fix:`、`test:`、`docs:`、`chore:` 前缀。
- 不提交 `__pycache__/`、`*.pyc`、`.bash-script-test-*/`。
- 每次提交前跑完整测试；行为变更同时补测试。
