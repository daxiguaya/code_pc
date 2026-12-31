#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Jellyfin Movie Genre incremental planner.

Read-only: GET only. Produces a writer-compatible CSV containing ONLY movies
whose Genres need to change. Never writes to Jellyfin.

Normal additions:
    python3 genre-incremental.py

Dictionary translation changes:
    python3 genre-incremental.py --previous-dictionary reports/previous-dictionary.csv

The previous dictionary must be the exact CSV used before the translation change.
It is used only to recognize old ChineseName values and map them back through
OriginalGenre to the current dictionary. Ambiguous legacy mappings are not changed.
"""
import argparse
import ast
import csv
import json
import os
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_SCRIPT = os.path.join(BASE_DIR, "jellyfin-auto-tags.py")
DICTIONARY = os.path.join(BASE_DIR, "Jellyfin-Genre-Mapping-NSFW-Reviewed.csv")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
PAGE_SIZE = 200
COMPOUND_SOURCE = "hardcore, milf, bigtits, roleplay, family, stepmom, creampie, pornstars"


def read_literal_config(path):
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    wanted = {"JELLYFIN_URL", "API_KEY", "USER_ID"}
    found = {}
    for node in ast.walk(tree):
        targets, value_node = [], None
        if isinstance(node, ast.Assign):
            targets, value_node = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value_node = [node.target], node.value
        if value_node is None:
            continue
        try:
            value = ast.literal_eval(value_node)
        except Exception:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in wanted:
                found[target.id] = value
    missing = wanted - set(found)
    if missing:
        raise RuntimeError("无法从 jellyfin-auto-tags.py 解析配置常量：" + ", ".join(sorted(missing)))
    return str(found["JELLYFIN_URL"]).rstrip("/"), str(found["API_KEY"]), str(found["USER_ID"])


def api_get(base, token, path, params=None):
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={
        "Authorization": 'MediaBrowser Token="{}"'.format(token),
        "Accept": "application/json",
        "User-Agent": "Jellyfin-Genre-Incremental/1.0",
    }, method="GET")
    with urllib.request.urlopen(req, timeout=45) as response:
        if response.status != 200:
            raise RuntimeError("Jellyfin GET HTTP {}".format(response.status))
        return json.loads(response.read().decode("utf-8"))


def load_dictionary(path):
    by_original = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"OriginalGenre", "ChineseName", "Category", "Action"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise RuntimeError("词典缺少必要列：" + ", ".join(sorted(required)))
        for row in reader:
            original = (row.get("OriginalGenre") or "").strip()
            if not original:
                continue
            key = original.casefold()
            if key in by_original:
                raise RuntimeError("词典存在重复 OriginalGenre（忽略大小写）：" + original)
            by_original[key] = {
                "original": original,
                "chinese": (row.get("ChineseName") or "").strip(),
                "action": (row.get("Action") or "").strip(),
            }
    return by_original


def build_legacy_index(previous):
    """old ChineseName -> original keys; keep ambiguity for safe resolution."""
    index = defaultdict(set)
    for key, row in previous.items():
        if row["action"] != "删除" and row["chinese"]:
            index[row["chinese"].casefold()].add(key)
    return index


def map_original_to_current(original_key, current):
    row = current.get(original_key)
    if row is None:
        return None, "旧译名对应的 OriginalGenre 已不在当前词典"
    if row["action"] == "删除":
        return None, None
    if row["action"] == "拆分":
        return None, "目标词条需要专用拆分规则，不能按普通旧译名迁移"
    if not row["chinese"]:
        return None, "当前词典 ChineseName 为空"
    return row["chinese"], None


def translate_compound(current):
    result = []
    missing = []
    for token in [x.strip() for x in COMPOUND_SOURCE.split(",")]:
        row = current.get(token.casefold())
        if row is None:
            missing.append(token)
        elif row["action"] != "删除":
            if row["action"] == "拆分" or not row["chinese"]:
                missing.append(token)
            else:
                result.append(row["chinese"])
    if missing:
        return None, "复合标签拆分缺少有效映射：" + ", ".join(missing)
    return list(dict.fromkeys(result)), None


def transform_genres(genres, current, current_names, legacy_index, previous_supplied):
    output, reasons, unknown, unresolved = [], [], [], []
    for raw in genres or []:
        source = str(raw).strip()
        if not source:
            continue
        key = source.casefold()

        if key == COMPOUND_SOURCE.casefold():
            values, problem = translate_compound(current)
            if problem:
                output.append(source)
                unresolved.append({"Genre": source, "Reason": problem})
            else:
                output.extend(values)
                reasons.append("专用复合标签拆分")
            continue

        row = current.get(key)
        if row is not None:
            if row["action"] == "删除":
                reasons.append("{}：按当前词典删除".format(source))
            elif row["action"] == "拆分":
                output.append(source)
                unresolved.append({"Genre": source, "Reason": "词条标记为拆分，但没有专用拆分规则"})
            elif not row["chinese"]:
                output.append(source)
                unresolved.append({"Genre": source, "Reason": "当前词典 ChineseName 为空"})
            else:
                output.append(row["chinese"])
                if source != row["chinese"]:
                    reasons.append("{} → {}".format(source, row["chinese"]))
            continue

        if key in current_names:
            output.append(source)
            continue

        if previous_supplied and key in legacy_index:
            original_keys = legacy_index[key]
            targets, problems = set(), []
            for original_key in original_keys:
                target, problem = map_original_to_current(original_key, current)
                if problem:
                    problems.append(problem)
                elif target is not None:
                    targets.add(target)
            if problems or len(targets) > 1:
                output.append(source)
                detail = "; ".join(sorted(set(problems))) if problems else "旧译名对应多个不同的新译名"
                unresolved.append({"Genre": source, "Reason": "旧译名映射不明确：" + detail})
            elif len(targets) == 1:
                target = next(iter(targets))
                output.append(target)
                reasons.append("{} → {}（旧词典译名迁移）".format(source, target))
            else:
                # All matched old entries are now deleted by the current dictionary.
                reasons.append("{}：当前词典对应项均已标记删除".format(source))
            continue

        output.append(source)
        unknown.append(source)

    deduped, seen = [], set()
    for value in output:
        k = value.casefold()
        if k not in seen:
            seen.add(k)
            deduped.append(value)
        else:
            reasons.append("最终去重：{}".format(value))
    return deduped, deduped != list(genres or []), reasons, unknown, unresolved


def fetch_movies(base, token, user_id):
    items, start, expected = [], 0, None
    while True:
        payload = api_get(base, token, "/Items", {
            "userId": user_id,
            "IncludeItemTypes": "Movie",
            "Recursive": "true",
            "Fields": "Genres,Path",
            "StartIndex": start,
            "Limit": PAGE_SIZE,
        })
        batch = payload.get("Items") or []
        total = int(payload.get("TotalRecordCount") or (len(items) + len(batch)))
        if expected is None:
            expected = total
        items.extend(batch)
        print("读取电影：{} / {}".format(len(items), expected))
        if not batch or len(items) >= expected:
            break
        start += len(batch)
    if expected is not None and len(items) != expected:
        raise RuntimeError("分页读取数量不一致：实际 {}，服务端报告 {}".format(len(items), expected))
    ids = [str(x.get("Id") or "") for x in items]
    if len(ids) != len(set(ids)):
        raise RuntimeError("分页结果包含重复 ItemId，拒绝生成计划")
    return items


def main():
    parser = argparse.ArgumentParser(description="只读发现需要更新的 Jellyfin Movie Genre")
    parser.add_argument(
        "--previous-dictionary",
        help="词典变更前使用的 CSV；用于识别旧中文译名。普通新增电影无需提供。",
    )
    args = parser.parse_args()

    for path in (CONFIG_SCRIPT, DICTIONARY):
        if not os.path.isfile(path):
            raise RuntimeError("找不到文件：" + path)
    if args.previous_dictionary and not os.path.isfile(args.previous_dictionary):
        raise RuntimeError("找不到旧词典：" + args.previous_dictionary)

    base, token, user_id = read_literal_config(CONFIG_SCRIPT)
    current = load_dictionary(DICTIONARY)
    previous = load_dictionary(args.previous_dictionary) if args.previous_dictionary else {}
    legacy_index = build_legacy_index(previous)
    current_names = {
        row["chinese"].casefold()
        for row in current.values()
        if row["action"] != "删除" and row["chinese"]
    }

    movies = fetch_movies(base, token, user_id)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    os.makedirs(REPORT_DIR, exist_ok=True)
    plan_path = os.path.join(REPORT_DIR, "genre-incremental-plan-{}.csv".format(stamp))
    report_path = os.path.join(REPORT_DIR, "genre-incremental-report-{}.json".format(stamp))

    plan_rows, unknown_rows, unresolved_rows = [], [], []
    unchanged = 0
    for item in movies:
        item_id = str(item.get("Id") or "")
        original = list(item.get("Genres") or [])
        planned, changed, reasons, unknown, unresolved = transform_genres(
            original, current, current_names, legacy_index, bool(args.previous_dictionary)
        )
        if unknown:
            unknown_rows.append({
                "ItemId": item_id, "Name": item.get("Name"), "Path": item.get("Path"),
                "Genres": unknown,
            })
        if unresolved:
            unresolved_rows.append({
                "ItemId": item_id, "Name": item.get("Name"), "Path": item.get("Path"),
                "Items": unresolved,
            })
        if changed:
            plan_rows.append({
                "Id": item_id,
                "Name": str(item.get("Name") or ""),
                "Path": str(item.get("Path") or ""),
                "OriginalGenres": json.dumps(original, ensure_ascii=False),
                "PlannedGenres": json.dumps(planned, ensure_ascii=False),
                "Changed": "是",
                "Status": "待增量变更",
                "Reasons": "；".join(reasons),
            })
        else:
            unchanged += 1

    with open(plan_path, "w", encoding="utf-8-sig", newline="") as f:
        fields = ["Id", "Name", "Path", "OriginalGenres", "PlannedGenres", "Changed", "Status", "Reasons"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(plan_rows)

    report = {
        "CreatedAt": datetime.now().isoformat(timespec="seconds"),
        "Mode": "READ ONLY - GET ONLY",
        "MovieCount": len(movies),
        "DictionaryEntries": len(current),
        "PreviousDictionaryProvided": bool(args.previous_dictionary),
        "ChangedMovieCount": len(plan_rows),
        "UnchangedMovieCount": unchanged,
        "UnknownGenreMovieCount": len(unknown_rows),
        "UnknownGenres": unknown_rows,
        "UnresolvedMovieCount": len(unresolved_rows),
        "UnresolvedMappings": unresolved_rows,
        "PlanFile": plan_path,
        "WritesPerformed": 0,
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n===== 增量计划完成（只读）=====")
    print("电影总数：{}".format(len(movies)))
    print("需要变更：{}".format(len(plan_rows)))
    print("无需变更：{}".format(unchanged))
    print("含未知 Genre 的电影：{}".format(len(unknown_rows)))
    print("含不明确映射的电影：{}".format(len(unresolved_rows)))
    print("计划：{}".format(plan_path))
    print("报告：{}".format(report_path))
    print("写入操作：0")
    print("没有向 Jellyfin 发送任何写入请求。")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR：{}".format(exc), file=sys.stderr)
        sys.exit(1)
