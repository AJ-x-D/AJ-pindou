# make-pindou-pattern

一个适用于 Codex 和 Claude Code 的拼豆图案 Skill。

[中文](#中文) · [English](#english)

## 中文

### 它能做什么

当用户说“把这张图做成拼豆图纸”“生成像素拼豆图”或“帮我算需要多少豆子”时，这个 Skill 会负责安排完整流程：

1. 了解图片、尺寸和豆板要求；
2. 需要时先让用户确认候选图；
3. 调用同一个 `pindou` 工具完成网格、颜色和数量计算；
4. 输出图纸、分板图、BOM 和采购清单。

Skill 本身只负责使用规则，不在对话里自行猜颜色、猜数量或改写计算方法。

### 使用前需要什么

运行前请确认电脑中已经有兼容版本的 `pindou` / `pindou-core` 命令：

```text
pindou-core >=0.1.0,<1.0.0
```

先检查：

```powershell
pindou doctor --json
```

如果工具没有安装，Skill 会告诉你缺什么，不会偷偷安装软件或修改环境。

### 两种宿主怎么用

- Codex 使用 `skills/make-pindou-pattern/SKILL.md`。
- Claude Code 使用 `.claude/skills/make-pindou-pattern/SKILL.md`。
- 两边最后调用的是同一个 `pindou` 工具，因此输出规则一致。

### 这个仓库放什么

这里只放 Skill、Codex 入口、Claude Code 入口、README、许可证和 Git 配置。

方案文档、审核记录、核心源码、测试数据和测试工程不放在这个公开 Skill 仓库中。

### 许可证

本项目采用 [MIT License](LICENSE)。

## English

### What it does

When a user asks to turn an image into a fuse-bead pattern, create pixel-bead art, or calculate the beads they need, this Skill guides the full workflow:

1. Understand the image, size, and board requirements.
2. Ask the user to confirm a candidate when needed.
3. Call the same `pindou` tool for the grid, color, and quantity calculations.
4. Return the pattern, board splits, BOM, and shopping list.

The Skill provides the workflow rules. It does not guess colors, guess quantities, or replace the calculation logic inside the CLI.

### Requirement

Before using the Skill, make sure a compatible `pindou` / `pindou-core` command is available:

```text
pindou-core >=0.1.0,<1.0.0
```

Run the preflight check:

```powershell
pindou doctor --json
```

If the CLI is missing, the Skill reports the missing dependency. It does not silently install software or change the environment.

### Host support

- Codex uses `skills/make-pindou-pattern/SKILL.md`.
- Claude Code uses `.claude/skills/make-pindou-pattern/SKILL.md`.
- Both hosts call the same `pindou` tool, so their output rules stay aligned.

### Repository scope

This repository contains only the Skill, the Codex entry point, the Claude Code entry point, this README, the license, and Git configuration.

Project plans, review records, core source code, test data, and test projects are intentionally excluded from this public Skill repository.

### License

Released under the [MIT License](LICENSE).
