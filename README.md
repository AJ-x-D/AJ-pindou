# AJ-pindou / make-pindou-pattern

一个可以直接下载运行的拼豆图案 Skill，支持 Codex 和 Claude Code。

[中文](#中文) · [English](#english)

## 中文

![AJ-pindou 中文拼豆图案工作流](docs/assets/aj-pindou-workflow-zh.png)

### 一句话说明

这个项目有三部分：

- **Skill**：告诉 Codex 或 Claude Code 如何理解需求、什么时候询问用户、按什么顺序执行。
- **`pindou-core`**：真正完成网格、颜色、豆子数量、质量检查和文件导出的本地程序。
- **`pindou-ai`**：可选的 API 自动化 adapter；负责隐私/费用审批、调用和 manifest，不得写制造真源。会员内生图下载物直接走 `pindou-core` 的 `local-file` 流程，不需要它。

`pindou-core` 不是别人提供的外部软件，而是本项目自己的核心代码。发布版 Skill 会携带这个核心 wheel，并在首次使用时创建私有运行环境；用户无需安装全局 `pindou` 命令。

### 下载后你会得到什么

- Codex Skill 和 Claude Code 入口；
- `pindou-core` 核心程序；
- 程序运行需要的规则文件、板型和色板数据；
- 制作图纸所需的内置资源；
- 四个首批风格配置：忠实扁平、Q 版头像、宠物萌系吉祥物和复古粗轮廓；
- 本地候选登记、目标网格/当前色板双代理预览、候选对照图和人工选稿；
- 支持把 ChatGPT/Codex 会员或工作区内含生图产生的下载图片作为 `local-file` 候选，不触发 AJ-pindou 的 Platform API 调用，也不消耗 Platform API 余额；
- 可附加并确认人物/宠物 feature map，在网格适配时转成确定性保护区；
- OpenAI Images 真实 Provider 与完全离线的 fake Provider；真实调用严格执行 plan → 双批准 → execute → register；
- 本地 Studio：逐格画/擦、同色替换、区域锁定、Undo/Redo、revision 快照和制作进度；
- 许可证与参考致谢。

公开调研报告见 [照片转拼豆产品、Q 版化方法与候选系统调研](docs/research/2026-08-09-photo-to-fuse-bead-and-chibi-design-research.md)。私有审核记录和内部讨论文件不放在公开仓库中。

### 快速开始

安装 `make-pindou-pattern` Skill 后，直接上传图片并说“做成拼豆图”即可。原图可直接进入确定性流程；需要 Q 版或其他照片风格时，Skill 会先展示候选和目标网格代理，等你选稿后再生成网格图、分板图和颜色用量表。

需要 AI 候选时，默认推荐以下路径：

1. 在 ChatGPT/Codex 中使用当前会员方案或工作区包含的生图能力生成候选；
2. 下载生成图片；
3. 用 AJ-pindou 的 `candidate register`（`local-file`）登记、预演、选稿和制作。

这种路径使用 ChatGPT/Codex 方案内含的生图额度，不扣 Platform API 余额；具体可用性和限制以当前方案/工作区为准。ChatGPT/Codex 内含使用额度与 Platform API 计费相互独立。

如果宿主报告会员/工作区内含生图额度已耗尽、受限或不可用，AJ-pindou 必须先停止并报告：观察到的原因、宿主实际显示的剩余额度或重置时间（不可读取时写 unknown）、`api_called=false` 和 `api_cost_usd=0`。随后可提议等待恢复、使用已有图片或改用 API，但绝不自动切换 API。用户明确选择 API 后仍要先看 plan，再单独批准上传和最高费用。

只有需要程序化、全自动或批量生成时，才选择 OpenAI Images API Provider。它不会被偷偷调用：真实 `provider plan` 必须显式确认 API opt-in；若内含额度耗尽、限流或不可用，还必须先确认已向用户报告，否则在创建 job 前拒绝。plan 随后展示上传范围、隐私说明、API 计费模式和费用上限；只有用户同时批准图片上传与最高费用后才允许 `execute`。除非 API 账户还有免费或推广 credits，否则这条路径会产生额外 API 费用。`provider register` 仍只把图片送入既有候选 QC，需要人工选稿，AI 不能直接生成 `grid.json`。

量化完成后可启动本地 Studio：

```powershell
python skills/make-pindou-pattern/scripts/run_pindou.py studio start --project projects/example --json
python skills/make-pindou-pattern/scripts/run_pindou.py studio serve --project projects/example
```

Studio 只绑定 `127.0.0.1`，编辑保存在可恢复 session 中；提交会创建新的 grid revision，并强制重新分析和批准后才能正式导出。

首次使用会自动准备当前用户的私有运行环境，不修改全局 Python 或 PATH；需要 Python 3.11+，且首次补齐第三方依赖时需要网络。

### 在两个宿主中使用

- 在 Codex 或 Claude Code 中安装本项目的 `make-pindou-pattern` Skill。
- 两边调用同一个 `pindou-core`，因此不会因为换了宿主而换一套计算规则。

### 许可证与参考致谢

代码采用 [MIT License](LICENSE)。第三方代码、资料和许可说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## English

![AJ-pindou fuse-bead workflow](docs/assets/aj-pindou-workflow-en.png)

### In one sentence

This project has three parts:

- **The Skill**: tells Codex or Claude Code how to understand the request, ask for confirmation, and follow the workflow.
- **`pindou-core`**: the local program that actually calculates the grid, colors, bead counts, quality checks, and exported files.
- **`pindou-ai`**: optional API automation adapters that own privacy/cost approval, provider calls, and manifests, but never manufacturing truth. Images downloaded from plan-included generation use the core `local-file` flow instead.

`pindou-core` is not a tool made by someone else. It is the core code of this project. The released Skill includes its core wheel and prepares a private runtime on first use, so users do not need a global `pindou` command.

### What is included

- The Codex Skill and Claude Code entry point;
- the `pindou-core` engine;
- the rules, board profiles, and palette data required by the engine;
- built-in resources needed to produce patterns;
- four initial style packs: Faithful Flat, Chibi Bust, Pet Mascot, and Retro Outline;
- local candidate registration, target-grid and project-palette proxies, contact sheets, and explicit candidate selection;
- registration of images downloaded from ChatGPT/Codex plan- or workspace-included image generation as `local-file` candidates, without triggering AJ-pindou Platform API calls or consuming Platform API balance;
- attach/confirm feature maps that become deterministic protected regions during grid fitting;
- an OpenAI Images Provider plus a fully offline fake Provider, with plan, upload/cost approval, execute, and registration stages;
- a local Studio with cell edits, colour replacement, locked regions, Undo/Redo, revision snapshots, and production progress;
- the license and third-party acknowledgements.

The public research report is available at [Photo-to-fuse-bead products, chibi methods, and candidate-system research](docs/research/2026-08-09-photo-to-fuse-bead-and-chibi-design-research.md). Private reviews and internal discussion notes remain excluded from the public repository.

### Quick start

After installing the `make-pindou-pattern` Skill, upload an image and ask to “make a fuse-bead pattern.” Original images can use the deterministic path directly. Stylized requests first show candidates and target-grid proxies for explicit selection, then generate the grid, board splits, and colour bill of materials.

For AI candidates, the default recommendation is to generate images with image generation included in the current ChatGPT/Codex plan or workspace, download them, and register them through the AJ-pindou `local-file` flow. This consumes the host surface's included usage rather than Platform API balance; availability and limits remain plan- and workspace-dependent.

If the host reports that included image generation is exhausted, rate-limited, or unavailable, AJ-pindou must stop and report the observed reason, any actually displayed remaining allowance/reset time (or `unknown`), `api_called=false`, and `api_cost_usd=0`. It may then propose waiting, using an existing image, or choosing the API, but it must never switch to API billing automatically. Explicit API selection still leads to a plan review followed by separate upload and maximum-cost approval.

The OpenAI Images API Provider is only for explicit programmatic or batch automation. ChatGPT/Codex included usage and Platform API billing are separate. Unless free or promotional API credits are available, this path adds API charges. It is never invoked implicitly: planning discloses the API billing mode, upload/privacy terms, and an estimated ceiling; execution requires separate upload and maximum-cost approvals; registration still stops for explicit candidate selection. AI outputs cannot bypass the deterministic core or write `grid.json`.

After quantization, the loopback-only Studio can edit a recoverable session and commit a child grid revision. Every committed edit invalidates the prior quality report and approval, so analysis and approval must run again before formal export.

On first use, it automatically prepares a private runtime for the current user without changing global Python or PATH. Python 3.11+ is required, and the first dependency setup may need network access.

### Use with both hosts

- Install this repository's `make-pindou-pattern` Skill in Codex or Claude Code.
- Both hosts call the same `pindou-core`, so changing hosts does not change the calculation rules.

### License and acknowledgements

The code is released under the [MIT License](LICENSE). Third-party code, materials, and license information are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
