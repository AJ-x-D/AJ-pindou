# pindou-core

`pindou-core` 是 AJ-pindou 的 P0 确定性核心。它提供不依赖 AI Provider、FastAPI 或 Studio 的项目初始化、网格适配、色板量化、质量检查和制造输出 CLI。

在仓库根目录运行：

```powershell
$env:PYTHONPATH = "packages/pindou-core"
python -m pindou_core doctor --json
```

正式发布前，`data/palettes/` 中的测试色板不能被描述为官方品牌色卡；数据授权门禁见仓库根目录的 `THIRD_PARTY_NOTICES.md`。
