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

当前兼容范围：`pindou-core >=0.3.0,<1.0.0` 与随包分发的可选 `pindou-ai`。Codex 的 `agents/openai.yaml` 只提供 UI 元数据；Claude Code 的入口位于 `.claude/skills/make-pindou-pattern/SKILL.md`，该入口必须继续读取本 canonical 文件。

## 固定工作流

```text
规格 → project init → style 选择与候选确认（如需要） → features attach/confirm（可选）
→ grid fit → regions attach（可选）
→ palette validate/quantize → Studio 精修/制作进度（可选）
→ analyze → project approve → export
```

用户未确认 AI 候选前，不进入网格适配。需要生成风格候选时，默认优先使用当前 ChatGPT/Codex 方案或工作区已经包含的生图能力，下载生成图片后走 `local-file` 候选流程；这会消耗该宿主方案的内含使用额度，不调用 AJ-pindou 的 Platform API Provider。只有用户明确要求全自动/批量生成并接受额外 API 计费时，才建议远程 Provider。远程 Provider 必须严格执行 `provider plan → 用户审核上传与费用 → provider execute → provider register → candidate select`，不得在 plan 阶段联网。没有已确认 feature map、用户保护区或 Studio 精修时，人物/宠物特征只能标记为 `best-effort`。首批 style pack 为 `faithful-flat`、`chibi-bust`、`pet-mascot` 和 `retro-outline`；style pack 是版本化配置，不是新的量化算法。

### 候选生成优先级与计费边界

1. **默认、无额外 API 费**：在 ChatGPT/Codex 内使用当前方案或工作区包含的生图能力生成 1–4 张候选，下载图片，再用 `candidate register` 登记、预演和制作。是否可用及额度以当前方案/工作区为准；这不消耗 Platform API 余额。
2. **用户已有图片**：直接走同一个 `local-file` 登记流程，AJ-pindou 不联网。
3. **可选自动化 API**：只有用户明确要求自动批量调用时才使用 `provider plan/execute/register`。ChatGPT/Codex 内含使用额度与 Platform API 计费相互独立；除非 API 账户仍有免费或推广 credits，否则真实 Provider 会产生 API 费用。

宿主内生图的下载文件视为普通候选输入；AJ-pindou 不得伪造 Provider request ID、usage 或 API 费用记录。其来源应记录为 `local-file`，候选仍必须经过同一双代理预演、QC、人工选择和确定性制造链。

### 会员生图额度状态机（强制）

会员/工作区内含生图必须先于付费 API，且只能依据宿主真实返回的信息处理：

- `included_available`：使用内含生图能力，生成后走 `local-file`；不创建 API provider job。
- `included_unknown`：如果宿主没有提供剩余额度查询能力，不得猜测 Plus、Pro 或其他方案还剩多少张，也不得声称“无限”。用户要求生图时可尝试一次内含能力；未失败前不提 API 为默认路径。
- `included_exhausted` / `included_rate_limited` / `included_unavailable`：停止生图，不自动改走 API。向用户报告当前宿主、可观察到的错误类别、界面/工具实际显示的剩余额度或重置时间；没有显示时明确写“剩余额度/重置时间不可读取”。同时说明**尚未调用 API、尚未产生 API 费用**。
- 报告后依次提供：等待额度恢复、上传/选择已有候选图片、明确选择 Platform API 三种方案。可以提议 API，但不得创建 plan、读取 `OPENAI_API_KEY` 或执行请求，直到用户明确选择 API。
- 用户明确选择 API 后，先运行本地无网络的 `provider plan` 展示上传范围和最高费用估算；仍需再次批准上传与最高费用后才允许 `provider execute`。一次“继续”或“帮我做完”不能替代费用批准。
- 这不是仅靠文档约束：真实 Provider 的 `plan` 必须带 `--confirm-api-opt-in`。若状态为 `included_exhausted`、`included_rate_limited` 或 `included_unavailable`，还必须带 `--included-status-reported`；否则代码会在创建 job 目录或复制输入前拒绝。

额度异常报告至少包含：`included_generation_status`、`observed_reason`、`remaining_or_reset`、`api_called=false`、`api_cost_usd=0`，以及可选方案。任何不确定字段必须写 `unknown`，不能根据会员名称推算。

候选层与制造层必须隔离：Provider 只产生候选文件和来源记录，不得直接写 `grid.json`。候选 QC 位于确定性 core，首轮只报告特征存活确认状态、孤立豆/小碎片和颜色数；contact sheet 同时展示 style-budget proxy 和当前项目色板的近似 proxy。色板 proxy 使用 CIEDE2000 与 `max_colors`/`excluded_codes`，但尚未应用 required assignments、库存和后续人工保护区，因此不得冒充最终制造网格。

当前只承诺矩形正交豆板、`exact-board` 和 `known-grid`。不做 FastAPI、自动 `detect-grid`、抖动、连通性自动修图或未经授权的官方品牌色板。Studio 是仅绑定 `127.0.0.1` 的本地命令栈与 stdlib UI，不引入另一套量化或导出算法。

## 确定性项目链路

```powershell
python <skill-root>/scripts/run_pindou.py project init --spec spec.json --out projects/<project-id>
python <skill-root>/scripts/run_pindou.py style list --json
# 默认候选路径：先用会员/工作区内含生图能力生成并下载 candidate.png；本步骤不调用 API Provider
python <skill-root>/scripts/run_pindou.py candidate register --project projects/<project-id> --source source.png --input candidate.png --style chibi-bust
python <skill-root>/scripts/run_pindou.py candidate select --project projects/<project-id> --candidate candidate-0001 --selected-by user
# 可选 API 自动化：plan 不联网；execute 使用 Platform API 计费，必须明确批准上传和最高费用
python <skill-root>/scripts/run_pindou.py provider plan --project projects/<project-id> --source source.png --style chibi-bust --style-version 1.0.0 --count 3 --included-generation-status included_unknown --confirm-api-opt-in --json
# 若已观察并向用户报告额度耗尽/限流/不可用，再改用对应状态并追加 --included-status-reported
python <skill-root>/scripts/run_pindou.py provider execute --project projects/<project-id> --job provider-job-0001 --approve-upload --approve-max-cost-usd <approved-limit> --approved-by user --json
python <skill-root>/scripts/run_pindou.py provider register --project projects/<project-id> --job provider-job-0001 --json
python <skill-root>/scripts/run_pindou.py features attach --project projects/<project-id> --file feature-map.json
python <skill-root>/scripts/run_pindou.py features confirm --project projects/<project-id> --all --confirmed-by user
python <skill-root>/scripts/run_pindou.py grid fit --project projects/<project-id> --input projects/<project-id>/candidates/candidate-0001.png --mode exact-board
python <skill-root>/scripts/run_pindou.py regions attach --project projects/<project-id> --file protected-regions.json
python <skill-root>/scripts/run_pindou.py palette quantize --project projects/<project-id>
python <skill-root>/scripts/run_pindou.py studio start --project projects/<project-id> --json
python <skill-root>/scripts/run_pindou.py studio serve --project projects/<project-id>
# Studio commit 后必须重新 analyze/approve；制作进度也可用 studio production 子命令记录
python <skill-root>/scripts/run_pindou.py analyze --project projects/<project-id>
python <skill-root>/scripts/run_pindou.py project approve --project projects/<project-id> --approve-warnings --approved-by user
python <skill-root>/scripts/run_pindou.py export --project projects/<project-id> --formats svg,png,bom
```

候选路径的 `grid fit --input` 必须指向 `candidate select` 返回的候选文件或同 hash 文件。确认后的 feature map 会在 `grid fit` 时转换为活动保护区；这表示“按区域加权保护”，不表示最终特征存活率已自动通过。`design.mode=stylized` 时不得跳过候选确认；`original` 和 `pixel-art` 可直接进入确定性路径，事件日志会明确记录 candidate stage 为 skipped。单命令可用 `run --candidate candidate.png --style chibi-bust` 显式走 register → select，未提供候选时不会偷偷调用 Provider。ChatGPT/Codex 内含生图下载物、用户已有候选、`local-file`/mock/fake 都不会让 AJ-pindou 调用付费 API；OpenAI Provider 是显式可选的 Platform API 能力，API key 只从环境读取，普通测试不得调用。Provider register 不选择候选，也绝不写 `grid.json`。

Studio session 是可恢复的编辑副本，支持逐格画/擦、同色替换、cell/矩形锁定和 Undo/Redo。`studio commit` 只能创建活动 grid 的子 revision；项目活动 revision 已变化时必须拒绝覆盖。提交后旧 quality report 与 approval 必须失效，重新 `analyze → project approve` 后才能导出。制作进度按 revision/hash 绑定，可按 cell、颜色或板块标记，不能反向修改 grid。

每一步都要检查 JSON envelope 的 `status`、`artifacts` 和 `warnings`。`--json` 时 stdout 只能有一个 JSON envelope；人类日志在 stderr。失败时根据退出码处理：2 参数/schema、3 依赖/数据、4 输入不可读、5 约束冲突、6 质量门禁、7 导出失败、8 内部错误。

## 必须暂停并让用户选择

- 需要额外 AI 费用或候选与语义要求明显不一致。
- 会员/工作区内含生图额度耗尽、受限、不可用或状态不明且调用失败；必须先报告，API 只能作为提议，不能自动 fallback。
- Provider 超时/连接错误导致 `billing_status=unknown`，或批准上限低于当前价格快照估算。
- 目标尺寸与豆板 profile 冲突。
- palette version 变化、颜色授权未解决或 required assignment/excluded/max_colors 冲突。
- 质量报告有 error，或要应用会改变现有 `grid.json` 的清理建议。
- warning 需要正式导出时，必须让用户显式批准，并先执行 `project approve --approve-warnings`；正式导出只接受与目标 revision/hash 匹配的批准记录。

## 产物与真源

- `source-grid.npz` 是可重建中间矩阵，读取必须 `allow_pickle=False`。
- 量化后的 `revisions/rev-XXXX/grid.json` 是制造输出唯一真源。
- `quality-report.json` 必须与目标 grid payload hash 完全匹配。
- 正式导出由质量门禁控制；默认不覆盖项目、revision 或导出目录。
- Provider job manifest、Studio session 和 production progress 都是可审计 sidecar；只有 `grid.json` 是制造真源。
- 绝对路径只用于宿主展示和本地审计，不写入可移植 `project.json`。

## 双宿主一致性

Codex 和 Claude Code 的行为验收必须使用同一个项目 fixture 和同一组 CLI 命令，比较：

1. `grid_payload_sha256`；
2. `quality-report.json` 的 summary 和 checks；
3. `manifest.json` 中的输出列表；
4. BOM 计数和分板覆盖。

如果两宿主的自然语言编排不同，以 CLI 产物和 hash 为准；不能为了某一宿主单独放宽约束或创建第二套算法。
