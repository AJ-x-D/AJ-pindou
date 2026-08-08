# AJ-pindou / make-pindou-pattern

一个可以直接下载运行的拼豆图案 Skill，支持 Codex 和 Claude Code。

[中文](#中文) · [English](#english)

## 中文

### 一句话说明

这个项目有两部分：

- **Skill**：告诉 Codex 或 Claude Code 如何理解需求、什么时候询问用户、按什么顺序执行。
- **`pindou-core`**：真正完成网格、颜色、豆子数量、质量检查和文件导出的本地程序。

`pindou-core` 不是别人提供的外部软件，而是本项目自己的核心代码。发布版 Skill 会携带这个核心 wheel，并在首次使用时创建私有运行环境；用户无需安装全局 `pindou` 命令。

### 下载后你会得到什么

- Codex Skill 和 Claude Code 入口；
- `pindou-core` 核心程序；
- 程序运行需要的规则文件、板型和色板数据；
- 制作图纸所需的内置资源；
- 许可证与参考致谢。

方案文档、审核记录和内部讨论文件不放在公开仓库中。

### 快速开始

安装 `make-pindou-pattern` Skill 后，直接上传图片并说“做成拼豆图”即可。Skill 会生成网格图、分板图和颜色用量表。

首次使用会自动准备当前用户的私有运行环境，不修改全局 Python 或 PATH；需要 Python 3.11+，且首次补齐第三方依赖时需要网络。

### 在两个宿主中使用

- 在 Codex 或 Claude Code 中安装本项目的 `make-pindou-pattern` Skill。
- 两边调用同一个 `pindou-core`，因此不会因为换了宿主而换一套计算规则。

### 许可证与参考致谢

代码采用 [MIT License](LICENSE)。第三方代码、资料和许可说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## English

### In one sentence

This project has two parts:

- **The Skill**: tells Codex or Claude Code how to understand the request, ask for confirmation, and follow the workflow.
- **`pindou-core`**: the local program that actually calculates the grid, colors, bead counts, quality checks, and exported files.

`pindou-core` is not a tool made by someone else. It is the core code of this project. The released Skill includes its core wheel and prepares a private runtime on first use, so users do not need a global `pindou` command.

### What is included

- The Codex Skill and Claude Code entry point;
- the `pindou-core` engine;
- the rules, board profiles, and palette data required by the engine;
- built-in resources needed to produce patterns;
- the license and third-party acknowledgements.

Project plans, review records, and internal discussion notes are intentionally excluded from the public repository.

### Quick start

After installing the `make-pindou-pattern` Skill, upload an image and ask to “make a fuse-bead pattern.” The Skill generates the grid, board splits, and colour bill of materials.

On first use, it automatically prepares a private runtime for the current user without changing global Python or PATH. Python 3.11+ is required, and the first dependency setup may need network access.

### Use with both hosts

- Install this repository's `make-pindou-pattern` Skill in Codex or Claude Code.
- Both hosts call the same `pindou-core`, so changing hosts does not change the calculation rules.

### License and acknowledgements

The code is released under the [MIT License](LICENSE). Third-party code, materials, and license information are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
