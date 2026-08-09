# 照片转拼豆产品、Q 版化方法与 AJ-pindou 候选系统调研报告

> 调研日期：2026-08-09
> 调研范围：照片转拼豆网站与 App、相邻像素/十字绣工具、Q 版与身份保持方法、相关开源项目、AJ-pindou 当前实现
> 结论性质：产品功能以官方网页、应用商店和项目仓库公开信息为依据；营销效果、价格、隐私声明和模型能力仍需在正式接入前复核。

## 1. 执行摘要

调研开始时，AJ-pindou 已经具备较可靠的确定性制造核心：规格校验、精确豆板尺寸、图片采样、色板量化、保护区域、质量报告、BOM、分板和导出均有代码与测试覆盖。当时最重要的能力缺口不是继续调整一个“Q 版提示词”，而是增加独立的候选设计层：

```text
原始照片
→ 主体分析和安全裁剪
→ 风格与板型建议
→ 多风格候选生成
→ 真实网格/色板代理预览
→ 身份特征与可制造性检查
→ 用户选择候选
→ 确定性 grid / palette / quality / export
```

在本次查看的官方产品页面中，没有发现一个产品明确同时完成“AI 多风格候选、真实板型与色板预演、候选来源/hash、制造质量检查和完整制作工作流”。因此，AJ-pindou 不应定位成另一个普通照片转像素图工具，而应定位为从设计候选到实际拼制的完整拼豆工程系统。

核心架构结论：

1. 保持一个 canonical、双宿主共用的 `make-pindou-pattern` Skill。
2. Q 版可有薄入口，但风格本身应是版本化 style pack，不应复制成多套算法 Skill。
3. 默认优先使用 ChatGPT/Codex 方案或工作区内含的生图能力，下载图片后以 `local-file` 登记；这样使用宿主内含额度，而不是 Platform API 余额。
4. OpenAI、Gemini、ComfyUI、本地模型等属于可选 Provider adapter，只产生候选和 manifest，不写制造真源 `grid.json`。
5. Subagent 只承担编排角色；候选、费用、状态、hash 和用户选择必须持久化在项目文件中。
6. 任何候选都必须在用户选择前展示目标板型小尺寸代理图，不能只比较高清风格图。

本报告随后已转入执行：Phase 1A 候选契约、Phase 1B 首个真实 Provider adapter 和 Phase 2 Studio MVP 均已落地。当前实现状态、验证结果与仍未完成的能力边界见附录 A、B；正文第 2 节保留实施前审计，便于说明这些改动为什么必要。

## 2. AJ-pindou 当前能力审计

### 2.1 实施前已实现能力

- Codex 与 Claude Code 共用 canonical Skill 和同一 `pindou-core` CLI。
- 支持 `exact-board` 与 `known-grid` 两种确定性输入路径。
- 支持 EXIF 校正、ICC 到 sRGB 转换、透明通道和背景处理。
- 使用 RGB/Lab、CIEDE2000、受保护区域、硬性指定色和颜色上限完成量化。
- `grid.json` 是制造输出真源；`source-grid.npz` 是可重建中间数据。
- 支持质量报告、SVG、PNG、PDF、分板图、BOM、采购清单和 manifest。
- 只有一个 29×29 方板 profile；58×58 通过 2×2 个 29 板组合实现。
- 当前只有 synthetic/test palette，不得宣称为官方品牌精确色板。

### 2.2 实施前真实缺口

- `design.style` 只是自由字符串，没有代码消费。
- `candidates_ready`、`candidate_selected`、`approved` 只是 schema 状态名，没有完整 CLI 转换。
- `candidate_contact_sheet` 始终初始化为 `null`。
- 没有 candidate manifest、候选登记、候选选择、Provider registry、费用与重试契约。
- 当前保护区域在 grid fit 之后介入，无法恢复缩图时已经丢失的眼睛、眼镜、耳朵、发型、花纹或饰品结构。
- 质量报告以制造约束为主，没有身份保持、特征存活、小尺寸识别和候选构图指标。
- 没有 Studio、逐格编辑、Undo/Redo、自动保存和制作进度。

### 2.3 实施前测试基线

现有 12 项测试中 11 项通过。唯一失败是随 Skill 分发的 wheel 与工作树 `__init__.py` 因 LF/CRLF 字节不同而未通过逐字节一致性门禁，不是量化算法错误。开始候选系统开发前应先恢复发布基线，并在新版本构建后重新验证 bundled wheel。

### 2.4 本轮落地后的当前状态

- `design.style` 已由版本化 style pack 消费；候选登记、双代理、QC、contact sheet、feature map、选择与状态转换已形成完整本地闭环。
- 默认候选来源是 ChatGPT/Codex 方案内含生图的下载文件或用户已有图片，统一通过 `local-file` 登记；独立 `pindou-ai` 的 OpenAI Images adapter 只用于显式 API 自动化，必须先 plan，再批准上传和最高费用，最后 register。
- `pindou-core Studio` 已实现逐格编辑、擦除、同色替换、锁定、Undo/Redo、原子 session、revision commit、制作进度和仅回环地址可访问的本地 UI/API。
- 发布验证为根仓库 23/23、Provider 包 12/12，共 35 项自动测试通过；两个 bundled wheel 的版本、内容和 SHA-256 均由测试校验。
- 当前剩余重点不再是候选/Studio 基础设施，而是身份 benchmark、自动特征检测、官方品牌色板、高级选区工具、第二 Provider 与一次受控的真实付费 canary。

## 3. 照片转拼豆网站与 App 调研

### 3.1 代表性产品

| 产品 | 公开功能 | 可借鉴点 | 注意事项 |
|---|---|---|---|
| [Perlypop](https://apps.apple.com/us/app/perlypop-perler-beads/id1450794449) | 照片转换、多品牌、多规格、PDF、原图叠加、分板制作、逐豆完成、颜色聚焦、本地处理 | 最完整的实际制作工作流；按板/颜色推进和完成豆灰显非常实用 | 商店价格和版本会变化 |
| [Beads Creator](https://play.google.com/store/apps/details?id=com.onetap.beadscreator) | 图片导入、多豆型、材料清单 | 证明移动端快速转换和材料清单是基础需求 | 非方形豆板兼容和数据安全声明需要关注 |
| [Pixel-Beads.net](https://www.pixel-beads.net/index.html) | 浏览器本地处理、宽度、颜色数、制造商、排除颜色、PDF | local-first、参数少且清楚 | 人工编辑和复杂项目状态较弱 |
| [PhotoPearls](https://www.photopearls.com/us/) | 亮度/对比度、品牌色彩生态、购物清单、打印 | 色板、材料包、采购闭环 | 不同地区页面色数不同，说明 palette 必须版本化并保留来源 |
| [BeadForge](https://www.beadforge.com/) | 精确板型、亮度/对比度/饱和度、抖动、背景移除、库存、编辑、自动保存、制作进度 | 生成、编辑、库存、制作的完整产品思路 | 产品较新，官方能力声明仍需实际验证 |
| [BeadsBuddy](https://apps.apple.com/us/app/beadsbuddy/id6757596324) | 自定义色板、多种板型、1:1 PDF、背景移除、中心/平均采样、撤销、项目库 | 自定义库存、采样方式、撤销和打印控制 | 1:1 打印仍需要物理校准 |
| [Bead Pattern Studio](https://play.google.com/store/apps/details?id=com.ydxh.beadPatternStudio) | 离线、本地处理、裁剪、生成风格、编辑、缩略图自动保存、PDF/PNG | 说明离线和风格选择可同时存在 | 产品很新，不应用其营销文字代替实测 |
| [Kandi Pad](https://kandipad.com/create) | 风格、抖动、颜色上限、边缘、简化、轮廓、透明度、编辑、自动保存、3D 预览 | 高级参数和清理工具丰富 | 高级参数不宜全部放在默认界面 |
| [Pixelizer](https://pixelizer.gitlab.io/) | 本地 ZIP 项目、裁剪、自定义/导入色板、只用已有颜色、编辑、撤销、计数 | 开放可恢复项目和库存约束 | 视觉风格生成较弱 |
| [PerlerBead Pattern Maker](https://apps.apple.com/us/app/perlerbead-pattern-maker/id6761924142) | pixel、8-bit、line、big-face、Q、flat-color、cartoon 多风格，编辑、分区和 PDF | 明确验证“多风格照片转拼豆”是产品需求 | 2026 年新产品，风格多不等于工程成熟 |

### 3.2 相邻领域产品

| 产品 | 值得借鉴的机制 |
|---|---|
| [FlossCross](https://flosscross.com/) | 原图叠加、本地存储、自动恢复、开放项目格式、WebGL、PDF |
| [Stitch Fiddle](https://www.stitchfiddle.com/en/help/1pej-wc93j/import-picture) | 网格/色数控制、逐格修复、相似色符号、行计数和制作进度 |
| [Wooltasia](https://wooltasia.app/en/) | 裁剪、尺寸、颜色、亮度/对比度、逐行制作、离线、多工艺共享工作流 |
| [Aseprite](https://aseprite.com/) | 索引色真源、像素精修、图层、Undo/Redo 和 CLI 自动化 |

### 3.3 竞品共同验证的需求

高价值需求不是继续增加转换滤镜，而是：

1. 原图、设计稿和真实网格三联预览。
2. 目标板型、颜色上限和制造商在转换前确定。
3. 只使用用户已有颜色，并显示缺货量与替代色。
4. 逐格绘制、擦除、填充、吸色、全局替换、选择、翻转、复制、Undo/Redo。
5. 针对孤立豆、小区域、细线和噪点的专用清理工具，并展示修改前后差异。
6. 分板、分区域、分颜色制作；已完成豆灰显；单色聚焦；防误触。
7. 自动保存、崩溃恢复、版本快照和可迁移项目格式。
8. 颜色之外提供色号、符号和坐标，避免相近色及色觉差异导致错误。
9. local-first，云端生成、分享、遥测和图片保存分别说明并由用户选择。

### 3.4 不应照搬的产品做法

- 人物默认使用重抖动，产生大量孤立豆和碎片。
- 把“1 像素等于 1 豆”无限放大，缺少尺寸和资源上限。
- 未给来源、版本和授权就宣称“官方精确色板”。
- 只展示高清 AI 美图，不展示 29/58 格和实际色板后的失败效果。
- 默认强制账户、云端上传或把图片存储和遥测混在同一个隐私声明中。
- 用水印、每日导出限制或 AI credits 破坏开源 Skill 的基本流程。
- 未提供打印校准，却声称 PDF 必然 1:1。
- 为每个风格复制独立 Skill、状态和算法，最终造成双宿主分叉。

## 4. Q 版化方法调研

### 4.1 Q 版不是滤镜

可靠 Q 版候选需要同时控制：

- 构图：头像、半身、全身、主体占画布比例和安全留白；
- 比例：头身比、颈部和四肢缩短幅度；
- 身份/主体：脸型、发型、眼镜、服饰主色、宠物耳朵/尾巴/花纹；
- 姿势：手势、道具、多人相对关系；
- 视觉抽象：轮廓粗细、阴影层数、颜色预算、背景复杂度；
- 制造约束：29/58/87 格、可用颜色、孤立豆、小区域和接缝。

当前“身份、风格、姿势、简化”全部挤在一个自由提示字符串中，容易互相竞争。Q 版系统应把这些约束结构化，并在候选生成前决定优先级。

### 4.2 推荐风格体系

首批 MVP 保留三个照片主线风格，并按实施复核意见加入一个小板/Logo 工具型风格：

| style_id | 设计目标 | 推荐用途 |
|---|---|---|
| `faithful-flat` | 不明显改变人体比例，减少明暗和纹理，优先保留身份 | 纪念照片、真人；58×58 更稳 |
| `chibi-bust` | 大头短颈，保留发型、眼镜、脸型标志和服饰主色 | 单人头像；29×29 可用，58×58 更好 |
| `pet-mascot` | 圆润轮廓，强化耳朵、尾巴、花纹和饰品 | 猫狗、玩偶、吉祥物；29/58 |
| `retro-outline` | 粗连接轮廓、两级阴影和大色块，压制抗锯齿与单格噪声 | Logo、游戏角色、小板；29/58 |

第二批再加入 `anime-cel`、`silhouette-icon`、`minimal-emblem`、`stained-glass` 和 `dithered-retro`。`retro-outline` 与前三个照片主线风格定位不同，默认不用于真人纪念照，但实现成本低且可直接复用同一 style-pack 契约，因此纳入首批并单列 benchmark。`dithered-retro` 建议只用于 58 格以上，且不作为人物默认风格。

这些推荐尺寸是初始产品默认值，不是已校准的硬阈值。正式声称效果前仍需用真实测试集和拼制实验校准。

### 4.3 候选不是随机抽卡

第一批候选应形成有意图的二维组合：

- 身份保持优先 / 细节简化优先；
- Q 版头像 / 萌系扁平 / 像素轮廓 / 制造优先极简；
- 29×29 / 58×58 使用不同细节预算。

每个候选 contact sheet 至少展示：

1. 原始图像；
2. 高清候选；
3. 目标格数最近邻代理；
4. 目标 palette 代理；
5. 颜色数、孤立豆、小区域、细线、接缝和库存警告；
6. 用户指定的 2–4 个身份特征是否仍可辨认。

用户必须在 contact sheet 中选择；自动评分只能解释推荐原因，不能在未校准前替用户选择。

### 4.4 技术路线

可参考：

- [InstantID](https://arxiv.org/abs/2401.07519)：单图身份保持，结合语义和弱空间/关键点条件。
- [IP-Adapter](https://ip-adapter.github.io/)：将图像条件和文本条件解耦，并可与结构控制组合。
- [PhotoMaker](https://photo-maker.github.io/)：使用一个或多个身份参考图并支持风格化。
- [UniPortrait](https://openaccess.thecvf.com/content/ICCV2025/html/He_UniPortrait_A_Unified_Framework_for_Identity-Preserving_Single-_and_Multi-Human_Image_ICCV_2025_paper.html)：单人和多人身份保持研究方向。
- [SD-πXL](https://github.com/AlexandreBinninger/SD-piXL)：直接约束精确宽高和离散色板，技术目标最接近拼豆、珠绣和刺绣制造。
- [Pixel Art Fixer](https://github.com/Retro-Diffusion/pixel-art-fixer)：将网格检测和颜色重建解耦。
- [Pixelated Image Abstraction](https://gfx.cs.princeton.edu/pubs/Gerstner_2012_PIA/)：低分辨率下联合优化区域和 palette 优于简单缩放后减色。

工程建议：

- 单人路线可实验身份 adapter + 结构控制 + style pack。
- 多人路线后置，因为人物对应和并行生成状态更复杂。
- 宠物/物体使用通用图像参考、主体 mask 和轮廓，不使用人脸 FaceID。
- 保留完全本地、可复现的 CV 基线：主体分割、超像素/区域简化、边界与显著性、联合区域和 palette 优化。
- SD-πXL 只作为实验 Provider；官方项目说明训练耗时且推荐约 24GB VRAM，不适合普通用户默认路径。架构只提供通用 Provider、精确分辨率和离散色板能力声明，不为 SD-πXL 增加专用状态或数据结构。

### 4.5 许可证和隐私边界

- 代码许可证、模型 checkpoint 许可证、基础模型许可证分别审计。
- InstantID 代码与官方 checkpoint、InsightFace 依赖的使用条款不同，不能只看仓库许可证就打包发布。
- ComfyUI、Zippland/perler-beads、LibreSprite 等 GPL/AGPL 项目只做行为和架构参考或外部黑盒集成，不复制进 MIT 核心。
- Provider 调用前展示 Provider、模型、预计费用、图片存储和遥测政策。
- 不持久化可逆人脸 embedding；儿童、公众人物和多人照片应采用更严格的同意与保存策略。

## 5. 推荐架构

### 5.1 Skill、style pack、Provider 和 subagent

| 能力 | 推荐形态 | 原因 |
|---|---|---|
| 主拼豆工作流 | canonical `make-pindou-pattern` Skill | 保持 Codex/Claude 双宿主一致性和一个制造真源 |
| Q 版专门入口 | 可选薄 subskill | 只负责触发和参数收集，不复制候选/量化/导出算法 |
| Q版、扁平、宠物、像素轮廓 | 版本化 style pack | 本质是视觉约束、默认候选计划和 QC 规则 |
| OpenAI/Gemini/ComfyUI/本地模型 | Provider adapter | 隔离认证、费用、重试、模型漂移和网络错误 |
| 候选登记、contact sheet、选择 | Candidate service + 主 Skill 编排 | 需要持久状态、hash、幂等和错误恢复 |
| 候选评价 | 独立 candidate QC | 与 Provider 解耦，输出多指标而非单一总分 |
| Subagent | 风格建议、候选生成、候选审查、制造执行 | 仅用于并行编排，不作为持久架构或数据真源 |

### 5.2 推荐目录

```text
packages/
├── pindou-core/
│   └── pindou_core/
│       └── candidates/
│           ├── register.py
│           ├── select.py
│           ├── contact_sheet.py
│           └── candidate_qc.py
└── pindou-ai/
    └── pindou_ai/
        ├── providers/
        │   ├── base.py
        │   ├── registry.py
        │   ├── host_imagegen.py
        │   ├── openai.py
        │   ├── comfyui.py
        │   └── local_file.py
        ├── jobs.py
        ├── costs.py
        ├── errors.py
        └── provider_output.py

data/style-packs/
├── faithful-flat-1.0.0.json
├── chibi-bust-1.0.0.json
├── pet-mascot-1.0.0.json
└── retro-outline-1.0.0.json

schemas/
├── style-pack.schema.json
├── candidate-request.schema.json
├── candidate-set.schema.json
├── provider-job.schema.json
├── feature-map.schema.json
└── candidate-quality-report.schema.json
```

`candidate_qc.py` 应位于 `pindou-core/candidates/`：网格代理、颜色数、孤立豆和碎片检查都是确定性规则，不能因采用某个 AI Provider 而改变。`pindou-ai` 只负责认证、调用、费用、重试、错误分类和候选文件落盘。

### 5.3 数据契约

`style-pack`：

- `style_id`、version、hash、显示名；
- 适用主体、最小/推荐 grid；
- 构图、头身比、裁剪和留白；
- abstraction、outline、shading 和 color budget；
- preserve-feature policy；
- prompt/negative constraints；
- Provider 能力要求；
- 来源、许可证和变更记录。

`candidate-set`：

- 输入图和 spec revision hash；
- 每张候选的 ID、路径、SHA-256、style ref；
- Provider/model/version/seed/parameters/attempt/实际费用；
- 网格代理、palette 代理和质量向量；
- contact sheet；
- selected candidate、选择人和选择时间。

`feature-map`：

- 使用归一化坐标、polygon/point、label、priority、confidence；
- 区分自动建议和 user-confirmed；
- 候选选定后，先映射为目标 grid 保护区域，再进入 fit/quantize。

### 5.4 状态机

候选路径：

```text
draft
→ spec_locked
→ candidates_ready
→ candidate_selected
→ features_confirmed
→ grid_fitted
→ palette_locked
→ reviewed
→ approved
→ exported
```

纯确定性图片和 known-grid 路径可以从 `spec_locked` 直接进入 `grid_fitted`，但事件日志应明确记录 candidate stages 为 skipped。禁止最后返回的并行 Provider 静默覆盖用户已经选择的候选。

## 6. 候选质量评价

MVP 不建设过重的九维评分系统，先锁定三个可解释指标：

1. **特征存活率**：用户指定的发型、眼镜、耳朵、尾巴、花纹或饰品在目标网格中保留了多少；没有人工确认或可靠 detector 时保持 `needs-user-confirmation`，不能伪造分数。
2. **孤立豆与碎片数**：报告单格孤立豆和 1–3 格小连通区，不自动删除。
3. **颜色数**：报告 style-budget 代理颜色数和最终 palette 色号数。

三个指标分别报告，不压缩成一个总分。它们经过真实用户数据校准后，再逐步扩展以下维度：

- 人物：人脸相似、归一化关键点、人工身份盲选；
- 宠物/物体：masked DINO/CLIP、耳朵/尾巴/花纹/饰品存活；
- 结构：mask IoU、轮廓 F-score/Chamfer、姿势 PCK、构图占比；
- 小尺寸：两秒辨认测试、关键特征存活、缩略图盲选；
- 色彩：平均和 P95 ΔE、颜色数；
- 制造：孤立豆率、小连通区、桥、孔洞、接缝、库存短缺；
- 实物：拼制错误、耗时、材料短缺、熨烫后辨识度。

后续 benchmark 应跨 29/58/87 格和 8/16/32 色测试。初始盲测数据集先排除儿童、公众人物和未经同意的多人图。所有阈值均通过数据校准，不预先猜测。

## 7. 开源项目架构参考

| 项目 | 可借鉴点 | 许可证边界 |
|---|---|---|
| [Zippland/perler-beads](https://github.com/Zippland/perler-beads) | 拼豆 UX、多品牌、dominant/average、手动上色/擦除/替色 | AGPL；行为参考，不复制进 MIT 主线 |
| [Piskel](https://github.com/piskelapp/piskel) | HistoryService、palette service、编辑命令、Undo 和 E2E/性能测试 | Apache-2.0；保留声明 |
| [Pixelorama](https://github.com/Orama-Interactive/Pixelorama) | Project 状态、Extensions API、Undo history、palette 子系统、可停靠 Studio UI | MIT |
| [LibreSprite](https://github.com/LibreSprite/LibreSprite) | 命令模式、Undo history、palette/quantization 边界 | GPL；仅架构参考 |
| [RgbQuant.js](https://github.com/leeoniya/RgbQuant.js) | 小而明确的量化库接口 | MIT |
| [ImageMagick](https://github.com/ImageMagick/ImageMagick) | 输入格式、资源限制、安全 policy、异常与跨格式回归测试 | 宽松自有许可证 |
| [colour-science/colour](https://github.com/colour-science/colour) | 色彩转换、色差参考实现和数值测试 | BSD-3-Clause |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI) | 节点 registry、workflow JSON、队列、执行状态、离线/付费隔离 | GPL；外部集成/行为参考 |
| [InvokeAI](https://github.com/invoke-ai/InvokeAI) | Router→service→queue 分层、style preset、workflow record、前端状态 | Apache-2.0 |
| [perfectpixel-studio](https://github.com/gykim80/perfectpixel-studio) | 统一 Provider、style/preset 真源、候选评分、有限纠错、session/manifest | MIT；项目较新，选择性借鉴 |
| [pixel-art-fixer](https://github.com/Retro-Diffusion/pixel-art-fixer) | 网格检测与颜色重建解耦、公开 benchmark | MIT |

最应吸收的架构模式：

1. Piskel/LibreSprite：编辑即命令，Undo 和测试围绕命令构建。
2. Pixelorama：项目状态、UI 工具、扩展接口和 palette 分层。
3. ComfyUI/InvokeAI：Provider 失败不能污染制造真源。
4. perfectpixel-studio：非确定性 AI 后必须有确定性检查、有限重试和 best-so-far 保底。

## 8. 实施路线

### Phase 0.5：恢复并加固发布基线

- 修复 wheel/source 行尾一致性门禁。
- 集中管理项目状态转换。
- 增加 candidate register/select 和显式 approve。
- 为项目增加 active candidate set、selected candidate 和候选 manifest 索引。
- 未实现的公开配置要么实现，要么明确标为预留。

### Phase 1A：候选契约和本地闭环

- 增加 style-pack、candidate-set 和 feature-map schema。
- 实现 `local-file`/mock Provider，不调用付费 API。
- 实现候选复制、hash、登记、contact sheet 和选择。
- 落地四个 MVP style pack；前三个服务照片主线，`retro-outline` 服务小板、Logo 和游戏角色。
- 补全 feature map attach/confirm，并在 grid fit 时转成确定性保护区。
- 同时生成 style-budget proxy 与当前项目 palette proxy；后者明确标记为近似预演。
- 用固定 fixture 测试完整候选状态机和直接确定性路径。

### Phase 1B：Provider 与 Q 版候选

- 默认把宿主内含 image generation 的下载图片接入 `local-file`，不要求宿主暴露内部计费/API bridge；外部 API 或 ComfyUI 仅作为可选自动化 Provider。
- 加费用预估、用户批准、超时、有限重试和错误分类。
- 让真实 Provider 复用现有目标 grid/palette 代理及 QC 报告，不为单一模型另写特例。
- 建立 29×29/58×58 身份和可制造性 benchmark。
- CI 只用 fake Provider；真实 Provider 只做独立 canary。

### Phase 1C：轻量人工确认

- 带坐标的候选和 grid 预览。
- 用户框选眼睛、发型、饰品和花纹保护区。
- 展示分项评分和 warning。
- 同一主体跨风格盲选。

### Phase 2：Studio

- Pixelorama/Piskel 式命令栈。
- 逐格绘制、擦除、填充、替色、选择、锁区和前后 diff。
- revision 快照、Undo/Redo、自动恢复和导出前质量门禁。
- 分板、分区域、分颜色制作模式和进度记录。

## 9. 工作量与外部调用成本估算

以下是传统单人研发的工程量级参考，不是日历承诺；现有代码质量、UI 范围、Provider 文档漂移和 benchmark 标注会显著影响实际时间。

| 阶段 | 主要工作 | 单人工程日参考 | 外部调用成本 |
|---|---|---:|---|
| Phase 0.5 | 状态转换、显式批准、wheel/source 门禁、回归测试 | 1–2 | 0 |
| Phase 1A | 四个 style pack、candidate/feature schema、local-file/mock、双代理、contact sheet、确定性 QC | 4–6 | 0 |
| Phase 1B-Provider | 第一个宿主/API Provider、费用批准、错误分类、有限重试、canary | 4–7 | 按候选张数计费 |
| Phase 1B-Benchmark | 29/58 格测试集、特征标注、盲选、阈值校准 | 5–10 | API 候选费 + 人工标注时间 |
| Phase 1C | 保护特征确认、候选横向对比和轻量人工交互 | 5–8 | 通常只有生成调用费 |
| Phase 2 | 命令栈、逐格编辑、Undo/Redo、恢复、制作模式和完整 UI | 15–30+ | 本地功能为主 |

截至 2026-08-09，官方公开价格可用于估算但必须在每次接入和调用前刷新：

- **默认零额外 API 费路径**：在 ChatGPT/Codex 中使用当前方案或工作区内含的生图功能生成候选，下载图片，再通过 `candidate register` 的 `local-file` 流程登记、预演和制作。它消耗该宿主的内含使用额度，不扣 Platform API 余额；是否可用及使用上限取决于方案和工作区。OpenAI 官方文档也明确区分内置生图的 included limits 与通过 `OPENAI_API_KEY` 发起的 API pricing。[ChatGPT/Codex image generation](https://learn.chatgpt.com/docs/image-generation#generate-or-edit-an-image)
- ChatGPT/Codex 内含使用额度不控制 Platform API billing；两者不能相互当作同一个余额。除非 API 账户仍有免费或推广 credits，否则自动化 OpenAI Provider 会产生额外 API 费用。[ChatGPT usage controls and Platform API billing](https://learn.chatgpt.com/docs/enterprise/governance#related-chatgpt-usage-controls)
- 宿主未提供剩余额度查询时，不得根据 Plus、Pro 等方案名称推算额度。如果生图调用明确返回耗尽、受限或不可用，先报告实际错误以及界面显示的剩余额度/重置时间；不可读取时标记 unknown。报告必须同时声明 `api_called=false`、`api_cost_usd=0`，再把等待恢复、已有图片和 API 作为三个选项，禁止自动付费 fallback。
- OpenAI 当前 GPT Image 2 计算表给出的 1024×1024 输出估算约为低/中/高质量 **$0.006 / $0.053 / $0.211 每张**；三张中质量候选的输出部分约 **$0.159**，尚未包含参考图片与文本输入 token。实现把价格快照和来源写入 plan，而不是把它冒充最终账单。[OpenAI image generation cost calculation](https://developers.openai.com/api/docs/guides/image-generation#calculating-costs)
- OpenAI 主价格页按 token 计价；图像响应提供 usage，但不提供权威的本次 billed USD。因此 Provider manifest 必须区分 estimate 与 billing-confirmed，最终费用以 Provider 控制台为准。[OpenAI API pricing](https://developers.openai.com/api/docs/pricing)
- Google Vertex AI 官方价格页列出的 Imagen 4 Fast / Imagen 4 / Imagen 4 Ultra 约为 **$0.02 / $0.04 / $0.06 每张**；三候选约 **$0.06 / $0.12 / $0.18**。[Vertex AI generative pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing)
- `local-file`、mock 和本地 ComfyUI 没有逐次 API 费，但存在模型下载、显存、运行时间、电费和维护成本。
- SD-πXL 的主要门槛是 24GB 级显存与训练/推理工程成本，不为它承诺低成本普通用户路径。

会员内生图默认建议生成 3 个而不是无限候选，下载后走 `local-file`；只有用户选择 API 自动化时才显示预计上限并在批准后调用，失败重试最多一次。Provider 必须记录模型、参数、输入/输出 hash、attempt、实际费用和是否收费成功。

## 10. 首轮执行验收标准

本报告批准后的第一轮实现应满足：

1. 报告进入仓库并可追溯。
2. 旧确定性流程和 58×58 分板/BOM/hash 契约继续通过。
3. bundled wheel 与工作树源码内容一致；Python/JSON 文本比较时规范化 LF/CRLF，非文本产物继续逐字节比较。
4. 四个首批 style pack 通过 schema 验证并能被 CLI 列出/读取。
5. 本地候选可以登记、复制、hash、生成 style/palette 双代理、contact sheet 和人工选择。
6. 项目状态从 `spec_locked` 到 `candidates_ready`、`candidate_selected`、可选 `features_confirmed` 有真实转换和事件日志；已确认 feature map 会被制造链消费。
7. 选择的候选才能进入候选路径的 grid fit；直接确定性路径保持可用并记录跳过候选阶段。
8. 候选系统不依赖外部模型 SDK，不产生网络请求和费用。
9. 新旧 schema 同步到可安装包资源，并随新 wheel 通过完整测试。

## 11. 最终定位建议

> AJ-pindou 不应成为另一个照片转像素图工具，而应成为“从风格设计候选到真实可拼、可检查、可购买、可制作”的完整拼豆工程系统。

## 附录 A：2026-08-09 首轮实施记录

本报告批准后已完成 Phase 0.5 与 Phase 1A 的首轮代码落地：

- `pindou-core` 首轮升级至 `0.2.0`；实施复核后补丁升级至 `0.2.1`，并重建随 Skill 分发的 wheel。
- 新增集中状态转换和显式 `project approve`；正式导出要求 revision/hash 对应的批准记录。
- 新增 `style list/show`、`candidate register/list/contact-sheet/select`、`features attach/confirm` CLI；`run` 可通过显式 `--candidate --style` 进入候选流程。
- 首批发布 `faithful-flat`、`chibi-bust`、`pet-mascot`、`retro-outline` 四个 style pack。
- 新增 style pack、candidate set、feature map 和 candidate quality report schema，并同步进可安装包资源。
- `local-file`/mock 候选可复制、hash、登记、生成 contact sheet、选择，并进入原有确定性制造链。
- 候选 QC 位于 core，只报告特征存活确认状态、孤立豆/小碎片和颜色数；同时生成 style-budget proxy 与当前项目 palette proxy，后者明确标注近似且不冒充最终制造网格。
- feature map 可登记、逐项/全部确认，并在 grid fit 时转换为带优先级权重的保护区；仍不虚报最终特征存活率。
- stylized 模式必须先选择候选；候选路径的 `grid fit` 会校验输入和所选 candidate 的 SHA-256；原图/像素图直接路径会在事件日志中记录 candidate stage 为 skipped。
- Skill 启动器除版本外还校验 wheel SHA-256，避免开发阶段同版本 wheel 更新后继续使用陈旧私有运行环境；发布测试对 Python/JSON 先规范化换行再比内容，避免 Windows checkout 的 LF/CRLF 差异制造假失败。
- 实施复核后的完整单元测试为 15/15 通过，Ruff 通过，真实 Skill 启动器的候选→特征确认→网格→量化→分析→批准→导出 smoke test 通过。

当时仍未实现并继续保持边界：外部/付费 AI Provider、自动 feature detection/最终身份评分、官方品牌色板授权、Studio 和 Undo/Redo。SD-πXL 仍只是实验 Provider 研究对象，没有任何专用适配。

## 附录 B：2026-08-09 Phase 1B Provider 与 Phase 2 Studio 实施记录

在 Phase 1A 验收后，仓库继续升级到 `pindou-core 0.3.0`，并增加独立的可选 `pindou-ai 0.1.0`；随后通过 `pindou-ai 0.1.1` 将“会员内生图下载物 → local-file”设为默认推荐，在 `0.1.2` 增加额度耗尽先报告、禁止自动 API fallback 的机器可读契约，并在 `0.1.3` 将其提升为 plan 创建前的代码门禁与回归测试。本轮完成的是可运行 MVP，不等于身份 benchmark、自动特征检测、官方品牌色板或高级选区工具全部完成。

### B.1 Provider

- 产品默认路径不是该 API adapter：优先在 ChatGPT/Codex 内使用当前方案或工作区包含的生图能力，下载候选，再走 `candidate register` 的 `local-file` 流程。API adapter 只服务于用户明确选择的自动化/批量场景。
- 内含额度耗尽、受限或不可用时，宿主必须先报告且停下；真实 `provider plan` 强制要求显式 API opt-in，对耗尽/限流/不可用状态还强制要求“已报告”确认，缺任一条件均在创建 job 目录前失败；成功 plan 仍返回 `fallback_policy=explicit-user-opt-in-only`。
- 首个真实 adapter 使用 OpenAI Images `POST /v1/images/edits`，默认模型快照为 `gpt-image-2-2026-04-21`；普通测试只使用 fake Provider 或可注入 fake HTTP transport。
- 工作流拆成 `plan → execute → register`。plan 不联网，记录 source/spec/style/model/prompt/参数 hash、隐私声明和 output-only 费用上限；execute 必须同时得到图片上传与最高费用批准，API key 只从环境读取。
- 只有 HTTP 429/5xx 最多自动重试一次。连接失败、客户端超时、HTTP 408/409 不重试，并标记 `billing_status=unknown`，避免可能已收费时重复请求。
- 成功输出先落到 provider job 目录并写 request id、usage、attempt、错误分类、输出 hash 和 manifest；`provider register` 再调用 core 的唯一桥接函数，生成正常双代理、候选 QC 和 contact sheet。
- Provider 不自动选择候选，不写 `grid.json`。`registration.json` 是幂等侧车，允许部分登记中断后续接，同时保持已被 candidate 引用的 succeeded manifest hash 不变。
- 随 Skill 分发的 launcher 同时校验并安装 core/AI 两个 wheel；用户可用同一入口执行 `provider ...`，不需要全局安装命令。

真实付费 canary 本轮没有执行。若需要验证，必须另行提供 `OPENAI_API_KEY`，使用 `count=1`、`quality=low`，重新检查当日价格与隐私条款，并由用户明确批准上传和费用。

### B.2 Studio

- 新增 Pixelorama/Piskel 式持久命令栈：逐格绘制、擦除、同色替换、cell/矩形区域锁定、Undo/Redo 与分支截断。
- Studio session 原子落盘，可在进程退出后恢复；并发陈旧操作会被拒绝，不能覆盖已变化的 cell 或 lock 状态。
- `studio commit` 只创建 base grid 的子 revision，不覆盖旧 revision。提交会清除活动质量报告和批准、回到 `palette_locked`，必须重新 `analyze → approve` 才能正式导出。
- 制作进度独立绑定 revision 与 grid hash，可按 cell、颜色或板块标记；派生的总数、已放置数和剩余数每次重算并做守恒检查，不能反向修改 grid。
- stdlib 本地 UI/API 只允许绑定 `127.0.0.1`，并检查 Host/Origin。页面显示真实色板、锁区、Undo/Redo、revision 状态以及按 cell/颜色/板块的制作进度。

### B.3 本轮验证与剩余边界

- core、Provider、Studio、schema 同步、wheel/source 内容一致性、included-first plan 门禁与 fake 全链路均进入自动测试；根仓库 23/23、Provider 包 12/12，共 35 项通过。
- 真实 CLI smoke 已验证：量化 → Studio 编辑/锁定 → Undo/Redo → commit 新 revision → 制作进度。
- 统一 Skill launcher 的全新私有运行时已验证同时安装 `pindou-core 0.3.0` 与 `pindou-ai 0.1.3`；fake Provider 的三个输出在 manifest、registration 和 candidate 元数据中一致保持 1/2/3 编号，且登记前后均未越权生成 `grid.json`。
- 浏览器视觉验收验证了 29×29 色板网格和制作模式；实际点击“完成当前颜色”后，测试 fixture 的进度从 1/676 更新为 166/676，浏览器控制台无 error/warning。
- 仍待后续阶段完成：29/58 格身份与可制造性 benchmark、自动 feature detection、Q 版身份盲评阈值、官方品牌色板授权、框选/复制粘贴/镜像等高级 Studio 工具，以及第二个 ComfyUI/本地模型 Provider。
- SD-πXL 仍只作为通用实验 Provider 候选，不增加专用状态或默认 24GB 显存路径。
