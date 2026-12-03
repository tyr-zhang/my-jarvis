# CLAUDE.md — 跨平台 Python AI 项目规范

> 本文件约束 Claude Code 在本仓库中的所有代码生成与修改行为。
> 核心目标：**代码必须在 Windows / Linux / macOS 三平台行为一致且测试通过。**

---

## 1. 项目基本信息

- **语言**: Python（版本范围 `>=3.10,<3.13`，未经确认不得扩大）
- **包管理**: `uv`（禁止使用 pip/poetry/conda 直接操作环境）
- **测试框架**: `pytest`
- **本地开发机**: macOS —— 因此**严禁假设 Unix 行为在 Windows 上成立**
- **CI**: GitHub Actions，矩阵覆盖 `ubuntu-latest / windows-latest / macos-latest`

---

## 2. 硬性规则（违反即视为 bug，必须当场修正）

### 2.1 文件与路径

1. **路径一律用 `pathlib.Path`**。禁止 `os.path.join` 拼路径、禁止字符串拼接 `/` 或 `\`。
2. **所有文件 I/O 必须显式指定 `encoding="utf-8"`**（Windows 默认 GBK/cp1252，不指定必炸）。
   ```python
   path.read_text(encoding="utf-8")
   path.write_text(text, encoding="utf-8")
   open(p, "r", encoding="utf-8", newline="")  # CSV 等需要控制换行时加 newline=""
   ```
3. 不要假设路径分隔符、大小写敏感性、路径长度限制（Windows 传统上限 260 字符）。

### 2.2 进程与命令

4. **`subprocess` 一律使用参数列表形式，禁止 `shell=True`**：
   ```python
   subprocess.run(["git", "status"], check=True)  # ✅
   subprocess.run("git status", shell=True)       # ❌
   ```
5. **禁止在代码中调用 Unix 专属命令**（`ls` `grep` `sed` `awk` `curl` `rm` `chmod` …）。用标准库替代：
   - 列目录 → `Path.iterdir()` / `glob`
   - 文本搜索 → `re` / 字符串方法
   - 删除 → `path.unlink()` / `shutil.rmtree()`
   - HTTP → `httpx` / `urllib`
6. **禁止 Unix-only API**：`os.fork`、`fcntl`、`pwd`、`grp`、`os.chown`、`signal.SIGKILL`（跨平台用 `signal.SIGTERM`）。
7. 平台差异必须显式分支，禁止用 try/except 猜：
   ```python
   if sys.platform == "win32":
       ...
   ```

### 2.3 并发与多进程

8. **`multiprocessing` 入口必须有 `if __name__ == "__main__":` 保护**（Windows/macOS 默认 spawn，没有保护会递归起进程）。
9. 不依赖 fork 语义（全局变量继承、写时复制）。需要共享状态时显式传参或用 `Queue`/`Manager`。
10. 临时文件用 `tempfile` 模块，不写死 `/tmp`。

### 2.4 AI / ML 专项

11. **模型保存/加载必须可跨平台、跨设备**：
    ```python
    torch.save(model.state_dict(), path)                      # 存 state_dict，不存整个模型
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    ```
12. 不假设 CUDA 存在：设备选择统一走一个工具函数（`cuda > mps > cpu` 探测），禁止散落各处的 `.cuda()`。
13. 随机性：需要可复现的测试必须显式 `seed`（`random` / `numpy` / `torch` 三处）。
14. 数据集/模型缓存路径走环境变量或配置项，默认用 `platformdirs` 取各平台标准缓存目录，**禁止写死 `~/.cache`**。

### 2.5 依赖

15. 加依赖用 `uv add <pkg>`；平台专属依赖必须带 environment marker：
    ```toml
    # pyproject.toml
    dependencies = [
        "pywin32>=306; sys_platform == 'win32'",
    ]
    ```
16. 禁止引入只支持单一平台的包，除非有 marker 隔离且在 CI 全平台验证过。
17. 锁文件必须 `uv lock` 后提交，`uv.lock` 不允许手工编辑。

---

## 3. 测试与验证

18. **每个功能改动必须附带 pytest 测试**；涉及文件路径、编码、子进程的改动，测试必须覆盖。
19. 路径相关测试用 `tmp_path` fixture，禁止用真实用户目录。
20. 平台相关逻辑的测试用 `monkeypatch.setattr(sys, "platform", "win32")` 之类手段模拟分支，不能只测当前平台路径。
21. 本地提交前至少跑：
    ```bash
    uv run pytest
    uv run ruff check .
    uv run ruff format --check .
    ```
22. **CI 三平台矩阵是全平台正确性的唯一权威来源**。Windows 相关 bug 不要试图在 Mac 上"脑补修复"后猜测提交——在 PR 里看 Windows runner 的真实输出迭代。

### CI 参考配置（`.github/workflows/test.yml`）

```yaml
name: test
on: [push, pull_request]
jobs:
  test:
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, windows-latest, macos-latest]
        python: ["3.10", "3.12"]
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true
      - run: uv python install ${{ matrix.python }}
      - run: uv sync --python ${{ matrix.python }}
      - run: uv run pytest -x -q
```

---

## 4. Git 与仓库卫生

23. 仓库必须含 `.gitattributes`，首行：
    ```
    * text=auto eol=lf
    ```
    禁止提交 CRLF 源文件（`.bat`/`.cmd` 除外）。
24. `.gitignore` 必须覆盖三平台垃圾文件：`.DS_Store`、`Thumbs.db`、`__pycache__/`、`.venv/`、模型 checkpoint（除非有意用 Git LFS）。
25. 提交信息用英文、祈使句；结尾附：
    ```
    Co-Authored-By: Claude Code <noreply@anthropic.com>
    ```

---

## 5. Claude Code 工作方式约定

26. **生成代码前**：若功能涉及文件系统、子进程、并发、模型序列化，先自查第 2 节对应规则，在代码评审视角确认无平台假设后再写。
27. **修改他人/旧代码时**：发现违反本文件规则的存量代码（裸 `open()`、`shell=True`、`/tmp` 硬编码等），在改动范围内顺手修复，并在提交信息中注明。
28. 不确定某 API 是否跨平台时，先查 Python 官方文档的 "Availability" 标注，或优先选标准库中标注跨平台的方案；禁止凭记忆假设。
29. Windows 专属问题无法在本地复现时：写一个最小复现测试推到 CI，根据 Windows runner 的报错修复，不要靠猜。
30. 新增第三方依赖前，说明理由并确认其声明支持 `win32`（查 PyPI classifiers / CI badge）。

---

## 6. 快速自查清单（提交前过一遍）

- [ ] 所有 `open` / `read_text` / `write_text` 都带了 `encoding="utf-8"`
- [ ] 没有字符串拼路径，全部 `pathlib`
- [ ] 没有 `shell=True`，没有 Unix 命令调用
- [ ] 没有 Unix-only API（fork/fcntl/pwd/…）
- [ ] 多进程入口有 `__main__` 保护
- [ ] 模型加载带 `map_location` + `weights_only=True`
- [ ] 新增依赖有 marker（如平台专属）且 `uv.lock` 已更新提交
- [ ] 本地 `pytest` + `ruff` 全绿
- [ ] CI 三个 OS 全绿（PR 合并前确认）
