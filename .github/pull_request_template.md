## 变更

<!-- 说明问题、根因和改动。 -->

## 验证

- [ ] `python tests/test_bash_script_file.py`：19/19 通过
- [ ] `python -m py_compile __init__.py tests/test_bash_script_file.py` 通过
- [ ] `git diff --check` 通过
- [ ] 新增/修改的行为有对应测试

## 检查

- [ ] 没有提交 `__pycache__/`、`.bash-script-test-*/` 或本机路径
- [ ] 版本变更时同步了 `__init__.py`、`plugin.yaml`、`README.md`、`CHANGELOG.md`
- [ ] 代码行号变化时同步了 `AGENTS.md` 的“关键位置”
- [ ] 没有无关的格式化或重构
