---
name: make-pindou-pattern
description: >-
  Create deterministic fuse-bead patterns from photos, text-generated candidates,
  or known-grid pixel art. Use for 拼豆、豆豆图纸、像素图、网格图、perler beads,
  fuse beads, bead pattern, and pixel art pattern requests.
---

# make-pindou-pattern

本文件是 Codex 与 Claude Code 共用的 canonical Skill 指令。两种宿主都必须调用同一版本的 `pindou-core` CLI；宿主只负责对话编排、候选确认、图片展示和把用户确认后的参数传给 CLI，不得在 Skill、Prompt 或宿主脚本中重写量化、坐标、BOM 或导出算法。

## 启动与依赖

先定位包含本 `SKILL.md` 的 `<skill-root>`，再执行 Skill 内置启动器：

```powershell
python <skill-root>/scripts/run_pindou.py doctor --json
```

启动器会在**首次调用时**把随 Skill 分发的核心 wheel 安装到当前用户缓存目录下的私有虚拟环境；不改全局 Python、PATH 或 Skill 目录，用户无需手动安装 `pindou` 命令。首次引导需要 Python 3.11+，且依赖 wheel 不在本机缓存时需要网络。若启动器报告校验、Python 或网络错误，明确报告实际缺失项；不得回退为全局 `pip install`。

当前兼容范围：`pindou-core >=0.1.0,<1.0.0`。Codex 的 `agents/openai.yaml` 只提供 UI 元数据；Claude Code 的入口位于 `.claude/skills/make-pindou-pattern/SKILL.md`，该入口必须继续读取本 canonical 文件。

## 固定工作流

```text
规格 → 候选确认（如需要） → project init → grid fit → regions attach
→ palette validate/quantize → analyze → export
```

用户未确认 AI 候选前，不进入网格适配；AI 不可用时，有本地图片就继续确定性模式，只有文字而没有候选 Provider 时停止，不产生费用。没有用户保护区或 Studio 精修时，人物/宠物特征只能标记为 `best-effort`。

P0 只承诺矩形正交豆板、`exact-board` 和 `known-grid`。P0 不做 FastAPI、Studio、自动 `detect-grid`、抖动、连通性自动修图或未经授权的官方品牌色板。

## 确定性项目链路

```powershell
python <skill-root>/scripts/run_pindou.py project init --spec spec.json --out projects/<project-id>
python <skill-root>/scripts/run_pindou.py grid fit --project projects/<project-id> --input source.png --mode exact-board
python <skill-root>/scripts/run_pindou.py regions attach --project projects/<project-id> --file protected-regions.json
python <skill-root>/scripts/run_pindou.py palette quantize --project projects/<project-id>
python <skill-root>/scripts/run_pindou.py analyze --project projects/<project-id>
python <skill-root>/scripts/run_pindou.py export --project projects/<project-id> --formats svg,png,bom --approve-warnings
```

每一步都要检查 JSON envelope 的 `status`、`artifacts` 和 `warnings`。`--json` 时 stdout 只能有一个 JSON envelope；人类日志在 stderr。失败时根据退出码处理：2 参数/schema、3 依赖/数据、4 输入不可读、5 约束冲突、6 质量门禁、7 导出失败、8 内部错误。

## 必须暂停并让用户选择

- 需要额外 AI 费用或候选与语义要求明显不一致。
- 目标尺寸与豆板 profile 冲突。
- palette version 变化、颜色授权未解决或 required assignment/excluded/max_colors 冲突。
- 质量报告有 error，或要应用会改变现有 `grid.json` 的清理建议。
- warning 需要正式导出时，必须让用户显式批准并把批准动作传给 `--approve-warnings`。

## 产物与真源

- `source-grid.npz` 是可重建中间矩阵，读取必须 `allow_pickle=False`。
- 量化后的 `revisions/rev-XXXX/grid.json` 是制造输出唯一真源。
- `quality-report.json` 必须与目标 grid payload hash 完全匹配。
- 正式导出由质量门禁控制；默认不覆盖项目、revision 或导出目录。
- 绝对路径只用于宿主展示和本地审计，不写入可移植 `project.json`。

## 双宿主一致性

Codex 和 Claude Code 的行为验收必须使用同一个项目 fixture 和同一组 CLI 命令，比较：

1. `grid_payload_sha256`；
2. `quality-report.json` 的 summary 和 checks；
3. `manifest.json` 中的输出列表；
4. BOM 计数和分板覆盖。

如果两宿主的自然语言编排不同，以 CLI 产物和 hash 为准；不能为了某一宿主单独放宽约束或创建第二套算法。
