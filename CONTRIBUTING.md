# 贡献指南

感谢你改进 hermes-bash-arglimit-fix。这个项目只解决一个问题：让 Hermes 在 Windows
Git for Windows 上执行长终端脚本时不再被 `bash -c` 的 8186 字符上限截断。

## 环境

- Windows 11 + Git for Windows（MSYS bash）
- Hermes Agent 源码（默认 `%LOCALAPPDATA%\hermes\hermes-agent`）
- Python 3.11–3.14，只使用标准库

测试通过 `HERMES_AGENT_SRC` 定位 Hermes 源码，通过 `HERMES_BASH` 指定 bash.exe：

```bash
git clone https://github.com/zedivaro/hermes-bash-arglimit-fix.git
cd hermes-bash-arglimit-fix
HERMES_AGENT_SRC="C:/path/to/hermes-agent" \
HERMES_BASH="C:/Program Files/Git/bin/bash.exe" \
python tests/test_bash_script_file.py
```

没有设置时，测试会尝试 `%LOCALAPPDATA%\hermes\hermes-agent` 和 Hermes 自带的
Git-Bash。非 Windows 平台默认跳过转换/集成用例；只在明确知道自己在做什么时设置
`HERMES_BASH_SCRIPT_FORCE=1`。

## 提交前检查

```bash
python tests/test_bash_script_file.py
python -m py_compile __init__.py tests/test_bash_script_file.py
git diff --check
```

要求 19/19 通过。任何行为变更都必须同时增加或调整测试；测试必须验证真实输出，
不能只看退出码，因为截断后退出码仍可能是 0。

## 必须保持的不变量

1. 只转换精确形状 `[bash, ("-l")?, "-c", <str>]`；其他程序、非 bash、非 `-c`、
   带位置参数、`shell=True`、非 bash `executable=` 一律透传。
2. 不改变 stdin 语义：脚本从文件读取，普通命令保持 `DEVNULL`，`stdin_data` 保持
   `PIPE`。不要退回 `bash -s`、brace group 或 `</dev/null` 方案。
3. 临时脚本使用 `tempfile.mkstemp(prefix="hermes-bash-", suffix=".sh")` 并以 UTF-8
   写入；NUL 脚本拒绝；`fdopen` 失败必须关闭原始 fd；失败路径删除临时文件。
4. 转换失败时 fail-closed：脚本长度不超过 `_MAX_SAFE_C_ARG`（8000）才允许回退
   `bash -c`；更长的脚本抛错，绝不执行截断前缀。
5. Popen 成功后的记账、日志、清理线程启动必须 best-effort，不能因异常触发第二次
   spawn。
6. `apply()` 必须幂等，并能解包旧版本插件留下的代理。
7. 不修改 Hermes 源码、配置或快照文件；补丁只作用于当前进程。

修改代码导致行号变化时，同步更新 `AGENTS.md` 的“关键位置”。版本变更同时更新
`__init__.py` 的 `__version__`、`plugin.yaml` 的 `version`、`README.md` 标题和
`CHANGELOG.md`。

## Pull Request

- 从 `main` 开分支，提交信息使用 `fix:`、`test:`、`docs:`、`chore:` 前缀。
- PR 描述写清楚：问题、根因、改动、验证命令和结果。
- 不要提交 `__pycache__/`、`.bash-script-test-*/`、日志或本机路径。
- 不要包含与本次改动无关的格式化或重构。
- CI 在 Windows runner 上运行；PR 应保持 `.github/workflows/tests.yml` 通过。

提交即表示你同意以 MIT 许可证发布你的贡献。
