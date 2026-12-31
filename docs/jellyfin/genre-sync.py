#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
One-command daily Jellyfin Movie Genre sync.

Flow:
1. Run the read-only incremental planner.
2. Stop for manual review if unknown or unresolved Genres exist.
3. Run the writer's full DryRun preflight.
4. Ask for an explicit Y before setting APPLY=1 for the write subprocess.

Runtime reports, plans, backups and journals remain local under reports/.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"


def run_script(script_name, args=(), *, apply=False):
    env = os.environ.copy()
    # Never inherit an APPLY=1 from the shell into planning or DryRun.
    env.pop("APPLY", None)
    if apply:
        env["APPLY"] = "1"
    command = [sys.executable, str(BASE_DIR / script_name), *map(str, args)]
    result = subprocess.run(
        command,
        cwd=str(BASE_DIR),
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.returncode != 0:
        raise RuntimeError("{} 执行失败，退出码 {}".format(script_name, result.returncode))
    return result.stdout


def report_path_from_output(output):
    match = re.search(r"^报告：(.+?)\s*$", output, re.MULTILINE)
    if not match:
        raise RuntimeError("未能从增量计划输出中定位本次 JSON 报告")
    path = Path(match.group(1).strip())
    if not path.is_absolute():
        path = BASE_DIR / path
    path = path.resolve()
    if path.parent != REPORT_DIR.resolve() or not path.is_file():
        raise RuntimeError("增量报告路径无效或不在本地 reports 目录")
    return path


def plan_path_from_report(report):
    raw = report.get("PlanFile")
    if not raw:
        raise RuntimeError("增量报告缺少 PlanFile")
    path = Path(raw)
    if not path.is_absolute():
        path = BASE_DIR / path
    path = path.resolve()
    if path.parent != REPORT_DIR.resolve() or not path.is_file():
        raise RuntimeError("计划 CSV 路径无效或不在本地 reports 目录")
    return path


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    print("===== Jellyfin Genre 日常同步 =====")
    print("步骤 1/3：扫描 Movie 库并生成只读增量计划……")
    planner_output = run_script("genre-incremental.py")
    report_path = report_path_from_output(planner_output)
    with report_path.open("r", encoding="utf-8") as stream:
        report = json.load(stream)

    changed = int(report.get("ChangedMovieCount", -1))
    unknown = int(report.get("UnknownGenreMovieCount", -1))
    unresolved = int(report.get("UnresolvedMovieCount", -1))
    if min(changed, unknown, unresolved) < 0:
        raise RuntimeError("增量报告缺少有效统计字段")

    print("\n本次扫描摘要：")
    print("  需要更新：{} 部".format(changed))
    print("  含未知 Genre：{} 部".format(unknown))
    print("  含不明确映射：{} 部".format(unresolved))
    print("  本地报告：{}".format(report_path))

    if unknown or unresolved:
        print("\n<停止> 发现未知 Genre 或不明确映射，本次不会写入 Jellyfin。")
        print("请把本地报告提供给 ChatGPT，先审核并更新词典/规则。")
        return 2

    if changed == 0:
        print("\n<完成> 所有电影 Genre 已符合当前词典，无需更新。")
        return 0

    plan_path = plan_path_from_report(report)
    print("\n步骤 2/3：执行 writer DryRun 和全量预检……")
    dry_output = run_script("genre-write.py", ("--mode", "apply", "--plan", plan_path))
    expected_line = "全量预检通过：{} 部".format(changed)
    if expected_line not in dry_output or "DRY RUN：未写入" not in dry_output:
        raise RuntimeError("DryRun 未明确证明全部 {} 部预检通过；拒绝进入写入确认".format(changed))

    print("\n步骤 3/3：等待本次写入授权")
    print("计划：{}".format(plan_path))
    print("目标：{} 部电影；备份和逐项日志将保存在 reports/。".format(changed))
    if not sys.stdin.isatty():
        print("当前不是交互终端，出于安全考虑不执行写入。")
        return 3
    answer = input("确认正式更新这 {} 部电影？输入 Y 执行，其它输入取消：".format(changed))
    if answer.strip().upper() != "Y":
        print("已取消。本次只生成计划并完成 DryRun，没有写入 Jellyfin。")
        return 0

    print("\n已收到本次明确确认，开始正式写入……")
    write_output = run_script(
        "genre-write.py",
        ("--mode", "apply", "--plan", plan_path),
        apply=True,
    )
    match = re.search(r"执行结束。成功验证：\s*(\d+)\s*/\s*(\d+)", write_output)
    if not match:
        raise RuntimeError("Writer 未返回完整的成功验证统计；请检查本地 journal 和备份")
    succeeded, total = map(int, match.groups())
    if succeeded != changed or total != changed:
        raise RuntimeError(
            "写入未全部完成：成功验证 {}/{}，计划目标 {}。请检查 journal；不要自动重跑。".format(
                succeeded, total, changed
            )
        )
    print("\n<成功> {} 部电影全部写入并通过 GET 验证。".format(succeeded))
    print("请保留上方输出的完整对象备份和 journal。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n用户中断。请检查本次 writer journal，确认已写入状态后再决定后续操作。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print("ERROR：{}".format(exc), file=sys.stderr)
        sys.exit(1)
