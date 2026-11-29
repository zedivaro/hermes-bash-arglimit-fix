# hermes-bash-arglimit-fix

修复 Windows 版 Hermes 在 Git for Windows 上的终端截断问题：不再把生成的 wrapper
塞进 `bash -c`，而是写入临时脚本文件，用 `bash <file>` 执行。

## 症状

- 每次 `terminal` 调用都以 `bash: -c: line N: unexpected EOF ...` 结束，exit code 2
- 命令之间 `export` 不持久化，函数/别名不保留
- 偶发 “Working directory ... no longer exists”（cwd marker 被截掉）
- 命令稍长时只执行一半，或整条命令静默不执行

## 根因

Hermes 把每条终端命令包进一个生成的 bash 脚本（含环境快照、passthrough 变量、
cwd marker、退出码处理），再以 `bash -c <脚本>` 交给 Git-Bash。

Git for Windows 的 MSYS 运行时会把 `-c` 的脚本**整体硬截断在 8186 字节**：

- 空命令的 wrapper 约 8.2 KB，`echo hi` 约 8.3 KB
- 截断点落在 wrapper 中部，尾部的快照重写、cwd marker、`exit` 全部丢失
- 截断落在引号内时，bash 报 `unexpected EOF while looking for matching `'`
- 即使命令本身很短，只要 wrapper 超限就会触发；旧版“压缩 passthrough”方案下，
  单条用户命令超过约 5.7 KB 仍会触发。v3 不再依赖压缩 wrapper。

注意：`BASH_EXECUTION_STRING` 也显示为 8186 字节，但这只是结果，不是原因；实际执行的
脚本同样被截断。截断后如果最后一个完整命令恰好是 `echo`，退出码仍可能是 0，所以不能
只看退出码判断是否发生截断。

## 修复方式

插件在 `register()` 时（进程内）替换 `tools.environments.local` 模块的 `subprocess`
对象，拦截 Hermes 唯一使用的那种调用：

```text
[bash, ("-l"), "-c", script]   ->   [bash, ("-l"), /c/.../hermes-bash-XXXX.sh]
```

脚本写入临时 `.sh` 文件，argv 只包含短路径，不再受 8186 字节限制。只有精确匹配
bash + `-c` 的调用会被转换；其他程序、非 bash 的 `Popen`、非 `-c` 的调用都原样透传。
补丁幂等、fail-open：写文件或 spawn 失败时回退到原来的 `bash -c`。

临时脚本在子进程退出后由后台线程删除；Hermes 自身异常崩溃时可能残留在系统临时目录，
由操作系统清理。

### 为什么统一用脚本文件，而不是 `bash -s`

`bash -s` 把脚本和脚本内命令的 stdin 合并成同一个管道。直接送脚本时，`read` 会吃掉
下一行脚本；包成 `{ ... } </dev/null` 可以规避，但带 `stdin_data` 的命令又需要真正的
stdin（`sudo -S`、`cat > file`），只能再分出一条“写临时文件”的路径。

统一用 `bash <file>` 更简单：

- 脚本从文件读取，命令的 stdin 保持调用方设置的值（普通命令是 `DEVNULL`，
  带 `stdin_data` 时是 `PIPE`），与 `bash -c` 完全一致
- 不需要 brace group、不需要 `-s`、不需要区分两条 spawn 路径
- 文件本身没有 8186 字节限制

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

插件位于用户插件目录：

```text
%LOCALAPPDATA%\hermes\plugins\hermes-bash-arglimit-fix\
```

并已在 `%LOCALAPPDATA%\hermes\config.yaml` 的 `plugins.enabled` 中启用。
修改插件文件后需要**重启 Hermes** 才会重新加载；当前运行中的进程仍持有旧实现。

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

- `-c` 调用形状识别（含 `-l`、非 bash、非 `-c`）
- spawn 使用临时脚本文件、argv 不含 `-c`、文件被清理
- 脚本内 `read` 的 stdin 是 `/dev/null`，与 `bash -c` 一致
- 带 `stdin_data` 时 `cat` 收到输入
- 超过 8186 字节的脚本完整执行
- 非 bash 的 `Popen` 不受影响、`apply()` 幂等
- `LocalEnvironment` 端到端：`BASH_EXECUTION_STRING` 为 UNSET、9 KB 命令、跨命令 export、
  `false` 退出码、管道、`stdin_data`、`pwd`
- 原版 `bash -c` 的 8186 字节截断复现（未来 bash 修复时自动 skip）

## 已知限制

- 默认只在 Windows 启用；其他平台需要 `HERMES_BASH_SCRIPT_FORCE=1` 才会转换。
- `$0`/`BASH_SOURCE` 会指向临时脚本路径而不是 `bash`；Hermes 生成的 wrapper 不使用
  这两个变量，但用户命令若依赖它们会看到差异。
- 临时脚本在 Hermes 异常崩溃时可能残留于系统临时目录。
- 不修改 Hermes 源码、配置或快照文件；只替换当前进程内 `tools.environments.local`
  的 `subprocess` 引用。
