# hermes-bash-arglimit-fix v3.1.0

[![Windows tests](https://github.com/zedivaro/hermes-bash-arglimit-fix/actions/workflows/tests.yml/badge.svg)](https://github.com/zedivaro/hermes-bash-arglimit-fix/actions/workflows/tests.yml)

修复 Windows 版 Hermes 在 Git for Windows 上的终端截断问题：不再把生成的 wrapper
塞进 `bash -c`，而是写入临时脚本文件，用 `bash <file>` 执行。

- 对 Hermes 透明：不修改源码、配置或快照文件
- 只改写精确的 `bash [-l] -c <script>` 调用
- 长脚本 fail-closed，绝不执行被截断的前缀
- 19 个回归/集成测试

## 兼容性

- Windows 11 + Git for Windows（MSYS）
- Hermes Agent v0.23.5 实测；依赖 `tools.environments.local` 的 `subprocess` 接口
- Python 3.11–3.14（随 Hermes 支持范围）
- 非 Windows 默认不启用；开发/测试可设置 `HERMES_BASH_SCRIPT_FORCE=1`

## 症状

- 每次 `terminal` 调用都以 `bash: -c: line N: unexpected EOF ...` 结束，exit code 2
- 命令之间 `export` 不持久化，函数/别名不保留
- 偶发 “Working directory ... no longer exists”（cwd marker 被截掉）
- 命令稍长时只执行一半，或整条命令静默不执行

## 根因

Hermes 把每条终端命令包进一个生成的 bash 脚本（含环境快照、passthrough 变量、
cwd marker、退出码处理），再以 `bash -c <脚本>` 交给 Git-Bash。

Git for Windows 的 MSYS 运行时会把 `-c` 的脚本**整体硬截断在 8186 个字符**：

- 当前 Hermes 的空命令 wrapper 约 1.2 KB，`echo hi` 约 1.2 KB
- wrapper 加上用户命令超过 8186 字符时，截断点落在用户命令或 wrapper 尾部，
  尾部的快照重写、cwd marker、`exit` 全部丢失
- 截断落在引号内时，bash 报 "unexpected EOF while looking for matching '" 错误
- 因此单条用户命令超过约 7 KB 就会触发；v3 不再依赖压缩 wrapper。

注意：`BASH_EXECUTION_STRING` 也显示为 8186 个字符，但这只是结果，不是原因；实际执行的
脚本同样被截断。截断后如果最后一个完整命令恰好是 `echo`，退出码仍可能是 0，所以不能
只看退出码判断是否发生截断。

## 修复方式

插件在 `register()` 时（进程内）替换 `tools.environments.local` 模块的 `subprocess`
对象，拦截 Hermes 唯一使用的那种调用：

```text
[bash, ("-l"), "-c", script]   ->   [bash, ("-l"), /c/.../hermes-bash-XXXX.sh]
```

脚本写入临时 `.sh` 文件，argv 只包含短路径，不再受 8186 个字符限制。只有精确匹配
bash + `-c` 的调用会被转换；其他程序、非 bash 的 `Popen`、`shell=True`、非 bash 的
`executable=`、非 `-c` 的调用都原样透传。补丁幂等，并会解包旧版本插件留下的代理。

写文件或 spawn 失败时采用 fail-closed：只有脚本长度不超过 8000 个字符才回退到原来的
`bash -c`；更长的脚本会抛出 `RuntimeError`，绝不执行被截断的前缀。Popen 成功后的记账、
诊断和清理线程启动全部是 best-effort，不会因异常触发第二次 spawn。包含 NUL 的脚本直接
拒绝。

临时脚本通常由后台线程在子进程退出后删除；Hermes 崩溃或清理线程启动失败时可能残留在系统临时目录。
Windows 不会在崩溃后自动清空 `%TEMP%`，这些文件需要手动删除，或由 Storage Sense / 磁盘清理
等系统维护机制移除。

### 为什么统一用脚本文件，而不是 `bash -s`

`bash -s` 把脚本和脚本内命令的 stdin 合并成同一个管道。直接送脚本时，`read` 会吃掉
下一行脚本；包成 `{ ... } </dev/null` 可以规避，但带 `stdin_data` 的命令又需要真正的
stdin（`sudo -S`、`cat > file`），只能再分出一条“写临时文件”的路径。

统一用 `bash <file>` 更简单：

- 脚本从文件读取，命令的 stdin 保持调用方设置的值（普通命令是 `DEVNULL`，
  带 `stdin_data` 时是 `PIPE`），与 `bash -c` 完全一致
- 不需要 brace group、不需要 `-s`、不需要区分两条 spawn 路径
- 文件本身没有 8186 字符限制

### `stdin_data` 在 Hermes 中确实存在

不是边缘分支：

- sudo：`tools/terminal_tool_sudo.py` 改写成 `sudo -S -p ''` 后返回 `sudo_stdin`，
  `base.py` 合并成 `effective_stdin` 传给 `_run_bash`
- 文件操作：`tools/file_operations.py:238` 的 `_exec()` 支持 `stdin_data`，
  原子写入用 `cat > "$tmp"` 接收内容
- 搜索结果/大结果落盘：`file_operations_search.py` 的 `git check-ignore --stdin`、
  `tool_result_storage.py` 的 `cat > <path>`
- 远程后端同样使用该接口（不经过本地 `_run_bash`）

脚本文件模式对这些调用完全透明。

## 安装与启用

### 从 GitHub 安装（推荐）

```bash
hermes plugins install zedivaro/hermes-bash-arglimit-fix --enable
```

`--enable` 会在安装后立即启用。若安装时没有启用：

```bash
hermes plugins enable hermes-bash-arglimit-fix
hermes plugins doctor hermes-bash-arglimit-fix
```

更新已安装版本：

```bash
hermes plugins update hermes-bash-arglimit-fix
```

安装或更新后必须**重启 Hermes**（尤其是 `hermes serve`）；当前进程仍持有旧模块。

### 手动安装（开发/离线）

在 `cmd.exe` 中：

```bat
git clone https://github.com/zedivaro/hermes-bash-arglimit-fix.git "%LOCALAPPDATA%\hermes\plugins\hermes-bash-arglimit-fix"
hermes plugins enable hermes-bash-arglimit-fix
```

仓库根目录本身就是插件目录；`plugin.yaml` 的 `name` 必须保持为
`hermes-bash-arglimit-fix`。手动安装的副本不会自动更新，更新时重新执行 `git pull`。

## 验证

重启后：

1. 任意 `terminal` 调用退出码为 0，输出不再带 `unexpected EOF`
2. 一次调用 `export ARGLIMIT_PROBE=ok`，下一次 `printf '%s' "$ARGLIMIT_PROBE"` 输出 `ok`
3. 执行一条超过 9 KB 的命令（如 `echo` + 9000 个字符），输出完整、不被截断
4. 带 stdin 的命令（如 `cat` 配 `stdin_data`）仍能收到输入
5. `printf '%s\n' "${BASH_EXECUTION_STRING-UNSET}"` 输出 `UNSET`（证明不再走 `-c`）

## 测试

```bash
python tests/test_bash_script_file.py
```

环境变量：

- `HERMES_AGENT_SRC`：Hermes 源码树，默认 `%LOCALAPPDATA%\hermes\hermes-agent`
- `HERMES_BASH`：要测试的 bash.exe，默认在 `%LOCALAPPDATA%\hermes\tools\git-*\usr\bin\bash.exe`

测试覆盖：

- `-c` 调用形状识别（含 `-l`、`-x`、非 bash、非 `-c`、非字符串脚本）
- spawn 使用临时脚本文件、argv 不含 `-c`、文件被清理
- 脚本内 `read` 的 stdin 是 `/dev/null`，与 `bash -c` 一致
- 带 `stdin_data` 时 `cat` 收到输入
- 超过 8186 字符的脚本完整执行
- 非 bash 的 `Popen`、`shell=True`、非 bash `executable=` 原样透传
- `apply()` 幂等，并能解包带旧标记的代理
- 写文件失败：长脚本 fail-closed，短脚本回退；清理线程启动失败不会重复执行
- NUL 脚本被拒绝；`fdopen` 失败时原始 fd 被关闭
- UNC 与扩展长度路径转成 MSYS 形式
- `LocalEnvironment` 端到端：`BASH_EXECUTION_STRING` 为 UNSET、9 KB 命令、跨命令 export、
  `false` 退出码、管道、`stdin_data`、`pwd`
- 原版 `bash -c` 的 8186 字符截断复现（未来 bash 修复时自动 skip）

共 19 个测试；非 Windows 平台在未设置 `HERMES_BASH_SCRIPT_FORCE=1` 时会跳过转换、清理 watcher、路径和集成用例，仍会运行 8 个不依赖 bash 的单元、透传、apply 和 fd 清理用例。

## 已知限制

- 默认只在 Windows 启用；其他平台需要 `HERMES_BASH_SCRIPT_FORCE=1` 才会转换。
- 转换失败时，超过 8000 字符的脚本会直接报错而不是回退，这是为了避免执行截断前缀。
- `$0`/`BASH_SOURCE` 会指向临时脚本路径而不是 `bash`；Hermes 生成的 wrapper 不使用
  这两个变量，但用户命令若依赖它们会看到差异。
- 临时脚本在 Hermes 异常崩溃或清理线程启动失败时可能残留于系统临时目录。
- 不修改 Hermes 源码、配置或快照文件；只替换当前进程内 `tools.environments.local`
  的 `subprocess` 引用。
- `hermes plugins validate .` 会报告 `no core override` 和私有核心 import；这是本插件
  必须替换 `tools.environments.local.subprocess` 的设计代价，不影响加载和运行。

## 开发与贡献

```bash
git clone https://github.com/zedivaro/hermes-bash-arglimit-fix.git
cd hermes-bash-arglimit-fix
python tests/test_bash_script_file.py
```

测试默认从 `%LOCALAPPDATA%\hermes\hermes-agent` 加载 Hermes 源码；其他位置用
`HERMES_AGENT_SRC` 指定。提交前请同时运行：

```bash
python -m py_compile __init__.py tests/test_bash_script_file.py
git diff --check
```

详见 [CONTRIBUTING.md](CONTRIBUTING.md)。CI 在 Windows runner 上执行同一套测试：
`.github/workflows/tests.yml`。

## 许可证

MIT，见 [LICENSE](LICENSE)。
