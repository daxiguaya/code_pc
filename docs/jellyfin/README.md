# Jellyfin Genre 中文映射（NSFW）第二轮审核稿

- 来源：用户编辑的 640 条映射表。
- 本文件只是一份待审核词典，不会自动修改 Jellyfin。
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
- 当前脚本已提交到仓库，但尚未在用户的 Jellyfin 实例执行 APPLY。正式写入前应先在 NAS 做 DryRun，并确认 Jellyfin 版本/API 行为与当前环境相符。
- 建议先保留 Jellyfin 数据库/系统级备份。此脚本的 Genre 备份不能替代 Jellyfin 整库备份。
