# pindou-core

`pindou-core` 是 AJ-pindou 的确定性核心。0.3 在 0.2 的候选契约、双代理、feature map 和显式批准基础上，新增外部 Provider 输出登记边界，以及本地 Studio 的逐格编辑、替色、区域锁定、Undo/Redo、revision 提交和按 cell/颜色/板块制作进度。它本身仍不联网；ChatGPT/Codex 会员或工作区内含生图的下载图片应直接通过 `local-file` 候选流程登记。可选 `pindou-ai` 只用于显式 API 自动化，只能产生候选图片和 manifest，不能写制造真源 `grid.json`。

在仓库根目录运行：

```powershell
$env:PYTHONPATH = "packages/pindou-core"
python -m pindou_core doctor --json
```

正式发布前，`data/palettes/` 中的测试色板不能被描述为官方品牌色卡；数据授权门禁见仓库根目录的 `THIRD_PARTY_NOTICES.md`。
