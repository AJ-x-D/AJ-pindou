# AJ-pindou / make-pindou-pattern

一个可以直接下载运行的拼豆图案 Skill，支持 Codex 和 Claude Code。

[中文](#中文) · [English](#english)

## 中文

### 一句话说明

这个项目有两部分：

- **Skill**：告诉 Codex 或 Claude Code 如何理解需求、什么时候询问用户、按什么顺序执行。
- **`pindou-core`**：真正完成网格、颜色、豆子数量、质量检查和文件导出的本地程序。

`pindou-core` 不是别人提供的外部软件，而是本项目自己的核心代码。两部分都在这个仓库里，所以下载仓库后可以直接安装和运行。

### 下载后你会得到什么

- Codex Skill 和 Claude Code 入口；
- `pindou-core` 核心程序；
- 程序运行需要的规则文件、板型和色板数据；
- 示例图片、示例规格和测试；
- 许可证与参考致谢。

方案文档、审核记录和内部讨论文件不放在公开仓库中。

### 快速开始

在仓库根目录打开 PowerShell：

```powershell
python -m pip install -e packages/pindou-core
pindou doctor --json
```

如果检查成功，可以运行仓库自带的示例：

```powershell
pindou run `
  --spec fixtures/spec-basic.json `
  --out build/demo-project `
  --input fixtures/test-4x4.ppm `
  --mode known-grid `
  --formats svg,png,bom `
  --approve-warnings `
  --json
```

结果会写入 `build/demo-project`，包括图纸、分板图、BOM 和 manifest。

### 在两个宿主中使用

- Codex 使用：`skills/make-pindou-pattern/SKILL.md`
- Claude Code 使用：`.claude/skills/make-pindou-pattern/SKILL.md`
- 两边调用同一个 `pindou-core`，因此不会因为换了宿主而换一套计算规则。

### 自检

```powershell
python -m unittest discover -s tests -v
```

### 许可证与参考致谢

代码采用 [MIT License](LICENSE)。第三方代码、资料和许可说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## English

### In one sentence

This project has two parts:

- **The Skill**: tells Codex or Claude Code how to understand the request, ask for confirmation, and follow the workflow.
- **`pindou-core`**: the local program that actually calculates the grid, colors, bead counts, quality checks, and exported files.

`pindou-core` is not a tool made by someone else. It is the core code of this project. Both parts are included here, so a downloaded copy can be installed and run directly.

### What is included

- The Codex Skill and Claude Code entry point;
- the `pindou-core` engine;
- the rules, board profiles, and palette data required by the engine;
- example inputs, example specifications, and tests;
- the license and third-party acknowledgements.

Project plans, review records, and internal discussion notes are intentionally excluded from the public repository.

### Quick start

Open PowerShell in the repository root:

```powershell
python -m pip install -e packages/pindou-core
pindou doctor --json
```

If the check succeeds, run the included example:

```powershell
pindou run `
  --spec fixtures/spec-basic.json `
  --out build/demo-project `
  --input fixtures/test-4x4.ppm `
  --mode known-grid `
  --formats svg,png,bom `
  --approve-warnings `
  --json
```

The results are written to `build/demo-project`, including the pattern, board splits, BOM, and manifest.

### Use with both hosts

- Codex uses: `skills/make-pindou-pattern/SKILL.md`
- Claude Code uses: `.claude/skills/make-pindou-pattern/SKILL.md`
- Both hosts call the same `pindou-core`, so changing hosts does not change the calculation rules.

### Self-check

```powershell
python -m unittest discover -s tests -v
```

### License and acknowledgements

The code is released under the [MIT License](LICENSE). Third-party code, materials, and license information are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
