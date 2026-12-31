# Jellyfin Genre 中文映射（NSFW）审核版

- 来源：用户审核维护的 645 条映射表。
- 本目录维护审核后的 Genre 词典及配套只读计划、审计和受控写入工具；更新词典本身不会自动修改 Jellyfin。
- 翻译原则：成人标签采用自然、简短、直白的中文；单条原文对应一个中文名称，不堆叠近义词，不添加解释性括号。
- 保留原始四列结构：OriginalGenre、ChineseName、Category、Action。
- 修复了原文件中复合英文标签包含逗号导致的 CSV 列错位。
- 对明显的标签分类进行了归类；其余分类保留原值。
- 将「無修正」统一为「无码」，「叔母さん」暂译为「婶婶」。
- 「フルハイビジョン(FHD)」独立为「全高清（FHD）」并改为保留，不再错误合并到普通高清（HD）。
- 「4時間以上作品」归为时长属性。
- 对原中文名中明显的同义词堆叠，采用单一简短名称；用户原有删除/合并/拆分标记除上述 FHD 修正外均保留。
- 注意：复合标签、地区/人物语义、部分成人行业术语仍需结合来源站点语境人工复核。尤其「8k Vr Blowjob」同时包含规格与题材，暂不自动拆分。

共 645 条映射（原 640 条 + 5 条复合标签别名）。

## 日常一键同步（推荐）

新增电影后，或希望检查是否有电影需要按当前词典更新时，只需在 NAS 工作目录执行：

```bash
cd /volume1/mysysdir/jellyfin-auto-tags
python3 genre-sync.py
```

`genre-sync.py` 会自动完成只读增量扫描、未知项检查和 writer 全量 DryRun 预检：

- **没有需要更新的电影**：提示已是最新并退出。
- **发现未知 Genre 或不明确映射**：立即停止，不写入；把本地 JSON 报告交给 ChatGPT 审核词条。
- **存在可安全更新的电影**：先对全部目标执行 writer DryRun，全部预检通过后显示数量并等待输入 `Y`。
- **只有本次明确输入 `Y`**：才会设置子进程的 `APPLY=1` 正式写入；其它输入均取消。
- 正式写入仍由 `genre-write.py` 执行完整对象备份、逐项写前检查和写后 GET 验证。发生异常会停止，不自动重试。

报告、计划、备份和 journal 均保留在 NAS 本地 `reports/`，不要上传 GitHub。若运行环境不是交互终端，脚本会安全停止而不会写入。

#### 已完成的首次运行验证（2026-12-31）

NAS 上实际执行 `python3 genre-sync.py`，全流程正常结束：

| 项目 | 结果 |
|---|---:|
| Movie 扫描总数 | 1,759 |
| 需要变更 | 0 |
| 无需变更 | 1,759 |
| 含未知 Genre 的电影 | 0 |
| 含不明确映射的电影 | 0 |
| Jellyfin 写入请求 | 0 |

本次扫描生成的计划和 JSON 报告均保存在 NAS 本地 `reports/`。结果表明当时全库 Genre 均符合当前词典，无需进入 writer 或执行写入。此记录是一次运行验证，不代表以后新增电影无需再次扫描。

`genre-sync.py` 只用于**日常新增电影/按当前词典同步**。已有译名变更需要旧词典迁移时，仍按下方“修改已有中文译名”流程手动执行增量计划和 writer。

## 复合 Genre 拆分规则

- 对唯一的复合原始值 `hardcore, milf, bigtits, roleplay, family, stepmom, creampie, pornstars`，按逗号拆分为 8 个独立标签，再逐项查词典并映射。
- 对应中文 Genre：硬核、熟女、巨乳、角色扮演、家庭幻想、继母、内射、色情片明星。
- 为拆分提供的别名映射：`milf`→熟女、`bigtits`→巨乳、`family`→家庭幻想、`stepmom`→继母、`pornstars`→色情片明星。
- 其它 Genre 不做逗号拆分；拆分仅对上述完整原始字符串精确生效。
- 计划阶段默认只读，不向 Jellyfin 写入。

## 正式写入与回滚工具

脚本：[`genre-write.py`](./genre-write.py)

该脚本默认只执行 DryRun。只有显式设置环境变量 `APPLY=1` 才会发送写入请求。它从同目录的 `jellyfin-auto-tags.py` 读取 Jellyfin 连接配置（只解析字面量，不执行该脚本）。

### 执行前准备

1. 将 `genre-write.py`、`genre-plan.py`、词典 CSV 放在 NAS 的同一工作目录。
2. 确认该目录存在本地的 `jellyfin-auto-tags.py`，且其中配置仍为字面量常量。
3. 使用最新 DryRun 生成的计划 CSV；不要使用旧报告。
4. 先运行下面的 DryRun 命令，确认全量预检通过：

```bash
python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv
```

### 单部电影试写（推荐）

全量 DryRun 通过后，不建议第一次就直接修改全部电影。先用 `--max-items 1` 将范围限制为计划 CSV 中第一部待变更电影：

```bash
# 先确认单部预检仍通过（只读）
python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv --max-items 1

# 确认后，才对这一部电影执行试写
APPLY=1 python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv --max-items 1
```

单部试写成功后，记录输出的完整备份 JSON 和写入 JSONL 日志。先用 rollback DryRun 检查回滚条件，再按回滚章节执行单部回滚并验证。确认 Jellyfin 接受 POST、Genre 更新正确且回滚正常后，再考虑全量执行。

### 正式执行

确认 DryRun 输出无冲突后，再显式开启写入：

```bash
APPLY=1 python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv
```

执行行为：
- 写入前先对所有待变更电影 GET 完整对象，并将当前 Genres 与计划中的 OriginalGenres 逐项比对；任一冲突则整批停止。
- 全量预检通过后，先将所有目标的完整 BaseItemDto 写入本地 JSON 备份，再开始第一笔写入。
- 每部电影写入前再次 GET，并重新核对原 Genres。
- 以完整对象 POST 到 `/Items/{itemId}`，只修改对象中的 Genres 字段。
- 每次 POST 后再次 GET 验证；任何异常或验证失败都会停止后续项目。
- 逐项写入日志并立即 flush/fsync，便于识别部分执行状态。

### 回滚

使用正式执行输出的完整备份和 JSONL 日志。先 DryRun：

```bash
python3 genre-write.py --mode rollback --backup reports/genre-full-backup-YYYYMMDD-HHMMSS.json --journal reports/genre-write-journal-YYYYMMDD-HHMMSS.jsonl
```

确认回滚预检通过后执行：

```bash
APPLY=1 python3 genre-write.py --mode rollback --backup reports/genre-full-backup-YYYYMMDD-HHMMSS.json --journal reports/genre-write-journal-YYYYMMDD-HHMMSS.jsonl
```

回滚只处理日志中已验证成功的项目。回滚前要求当前 Genres 仍等于本次计划写入的 PlannedGenres；任一项目不一致则整批停止。回滚时重新 GET 当前完整对象，只把 Genres 恢复为备份值，其它字段保留回滚时的当前值，并逐项 GET 验证。

### 重要注意

- **不要把 `reports/` 下的计划 CSV、备份 JSON、日志上传到公开 GitHub**：它们包含媒体名称、NAS 完整路径、ItemId 或完整媒体对象。
- 词典和通用脚本可以放入仓库；运行产生的个人媒体库数据只保存在 NAS。
- 这些脚本已在目标 Jellyfin 环境完成 canary 写入、回滚验证及批量写入验证。后续每次执行仍必须针对当次最新计划重新 DryRun；不要复用旧计划。
- 建议先保留 Jellyfin 数据库/系统级备份。此脚本的 Genre 备份不能替代 Jellyfin 整库备份。


## 只读审计工具\n\n脚本：[`genre-audit.py`](./genre-audit.py)\n\n该脚本只对 Jellyfin 发起 GET 请求，并对词典与 Movie 库做重复、近似名称和未覆盖项检查。报告只写入本地 `reports/`，不要公开上传。\n\n## 长期维护流程

仓库中的词典是 Genre 映射的唯一维护来源；Jellyfin 保存最终中文 Genre。Genre 只负责题材/筛选分类，资源属性（例如 4K、无码、中文字幕）继续由既有 Tags 流程管理，不要把 Genre 自动迁移到 Tags。原有 `jellyfin-auto-tags.py` 保持独立，不需要为 Genre 维护而修改它。

### 目录布局

将以下文件放在 NAS 同一个工作目录（例如 `/volume1/mysysdir/jellyfin-auto-tags`）：

- `jellyfin-auto-tags.py`：现有本地配置来源；Genre 工具只通过 AST 读取三个字面量配置，不导入、不执行、不修改它。
- `Jellyfin-Genre-Mapping-NSFW-Reviewed.csv`：从仓库同步的审核词典。
- `genre-plan.py`：只读生成转换计划。
- `genre-write.py`：带预检、完整对象备份、逐项验证和回滚的写入工具。
- `genre-audit.py`：只读重复/覆盖审计工具。
- `genre-incremental.py`：只读增量计划工具。
- `genre-sync.py`：日常增量同步入口，负责扫描、异常映射拦截、DryRun 和交互授权。
- `reports/`：本机运行报告、计划、备份和日志目录；不要上传 GitHub。

### 每次新增电影或词典变更后的例行检查

先同步仓库中审核过的词典和脚本，再在 NAS 工作目录执行：

```bash
cd /volume1/mysysdir/jellyfin-auto-tags
python3 genre-audit.py
```

审计脚本只调用 Jellyfin GET 接口，检查：

- 词典 OriginalGenre 完全重复和忽略大小写重复；
- 多个原始 Genre 映射到相同中文名的情况（同义词汇聚不自动视为错误）；
- Action 的“合并到”目标是否与该行 ChineseName 一致；
- 单部电影内部的精确、忽略大小写、以及 NFKC/标点/空格归一化重复；
- 全库近似 Genre 名称组；
- Jellyfin 当前 Genre 是否被词典覆盖（唯一配置的复合标签拆分规则单独处理）。

审计结果写入本地 `reports/genre-audit-*.json`。报告包含媒体名称、ItemId 和路径等库内信息，只留在 NAS，不要上传公开仓库。

### 词典调整后的计划与写入

词典变更后，重新生成计划：

```bash
python3 genre-plan.py
```

检查最新的 `reports/genre-plan-*.csv` 和摘要 JSON，重点确认：

- 未知 Genre 数量为 0，未解决拆分数量为 0；
- Changed 数量符合预期；
- 删除、合并、拆分规则与审核结果一致；
- 没有意外的大范围变化。

然后先执行 writer DryRun（命令中不要设置 `APPLY=1`）：

```bash
python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv
```

首次执行新规则或有较大词典变更时，建议先单部 canary：DryRun 与正式执行都带 `--max-items 1`，完成后按前文流程验证回滚，再考虑全量执行。全量正式执行必须明确设置：

```bash
APPLY=1 python3 genre-write.py --mode apply --plan reports/genre-plan-YYYYMMDD-HHMMSS.csv
```

执行后核对备份、journal、成功/失败数量，再运行：

```bash
python3 genre-audit.py
```

**不要重跑旧计划。** 每次词典变化或 Jellyfin 数据变化后，都重新运行 planner 生成新计划。writer 的预检会拒绝与计划 OriginalGenres 不一致的项目；任何冲突都应先调查，不要绕过预检。

### 维护边界与安全原则

- 默认所有检查和计划生成均为只读；writer 默认 DryRun，只有显式 `APPLY=1` 才写入。
- 正式写入前必须完成全量预检，并先将完整 BaseItemDto 备份落盘。
- writer 只修改 Genres 字段；写入后逐项 GET 验证。发生异常即停止后续项目。
- 回滚先 DryRun；执行时重新 GET 当前 DTO，只恢复 Genres，保留其它字段，并验证回滚结果。
- 不做通用逗号拆分。仅对词典/Planner 明确配置的完整复合原始值执行专用拆分。
- 词典多对一是允许的同义词归并；只有同一部电影内出现重复 Genre 才是电影数据重复。
- 不把任何 `reports/` 内容、完整 Jellyfin DTO、媒体路径、ItemId、API Key 或运行日志提交到 GitHub。
- 词典修改只改变后续计划的转换规则，不会自动修改 Jellyfin；需要同步现有库时，必须重新 Planner、审核计划并走完整写入流程。

## 增量维护工具（推荐日常使用）

脚本：[`genre-incremental.py`](./genre-incremental.py)

该脚本只对 Jellyfin 发起 GET 请求，扫描 Movie 库以发现需要变更的电影，但**输出的计划 CSV 只包含 Genres 确实发生变化的电影**。CSV 字段与 `genre-write.py` 兼容。它不会写 Jellyfin，也不会自动执行 writer。

### 新增电影或日常同步

日常新增电影请优先使用前文的 `python3 genre-sync.py` 一键流程。若需要单独查看计划而不进入交互确认，也可以直接运行底层只读工具：

```bash
python3 genre-incremental.py
```

检查摘要及本地 `reports/genre-incremental-report-*.json`：

- `ChangedMovieCount`：实际需要更新的电影数量。
- `UnknownGenreMovieCount`：包含词典未收录 Genre 的电影数。
- `UnresolvedMovieCount`：存在拆分规则缺失或映射不明确的电影数。

计划为空（需要变更为 0）时，不要运行 writer。存在未知项或不明确映射时，先审核报告并更新词典/规则，不要猜测翻译。

计划非空且审核通过后，使用本次生成的计划文件执行 writer DryRun：

```bash
python3 genre-write.py --mode apply --plan reports/genre-incremental-plan-YYYYMMDD-HHMMSS.csv
```

确认预检通过、目标数量和计划内容符合预期后，才显式授权写入：

```bash
APPLY=1 python3 genre-write.py --mode apply --plan reports/genre-incremental-plan-YYYYMMDD-HHMMSS.csv
```

writer 仍执行全目标预检、完整对象备份、逐项写前检查和写后 GET 验证；任何冲突或异常都会停止后续写入。首次采用新规则时仍建议先用 `--max-items 1` 做 canary。

### 修改已有中文译名

如果词典中的 `ChineseName` 发生变化，Jellyfin 已保存的旧中文值不会自动变成新值。必须提供变更前实际使用的旧词典 CSV，脚本才能建立：

`旧 ChineseName → 旧 OriginalGenre → 当前 ChineseName`

执行示例：

```bash
python3 genre-incremental.py --previous-dictionary reports/Jellyfin-Genre-Mapping-before-change.csv
```

旧词典必须是修改前的准确版本。可从 Git 历史中取回当时版本，保存到 NAS 本地；不要把媒体库报告、计划、备份或日志提交到公开仓库。

如果旧中文译名对应多个原始词条，且这些词条在新词典中指向不同译名，脚本会将其列为不明确映射并保持原值，不会自行选择。旧词典未覆盖的历史译名也不会被猜测转换。

### 全库审计与增量写入的分工

- 日常新增电影、日常同步：优先运行 `genre-sync.py`；需要单独查看只读计划时运行 `genre-incremental.py`。
- 词典翻译改动：提供旧词典运行增量脚本，只计划受影响电影。
- 定期健康检查：继续运行 `genre-audit.py` 做全库只读审计。
- `genre-plan.py`：保留为全库转换计划/复核用途，不作为日常增量写入的首选。
- 所有 writer 操作仍必须使用刚生成的计划；禁止复用旧计划。

增量脚本不使用 Jellyfin 修改时间或媒体新增时间作为唯一判断依据，而是比较每部电影当前 Genres 与当前词典转换结果。因此即使旧电影后来才被重新扫描、元数据被刷新，也能被发现。全库读取仍然发生，但只对发生变化的项目生成写入计划。
