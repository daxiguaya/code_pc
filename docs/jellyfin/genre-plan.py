#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Jellyfin Movie Genre DryRun planner.
- Read-only: this script NEVER sends POST/PUT/PATCH/DELETE requests.
- Reads Jellyfin URL/API_KEY/USER_ID as literal assignments from jellyfin-auto-tags.py.
- Writes a complete Genres backup and a per-movie conversion plan.
"""

import ast
import csv
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_SCRIPT = os.path.join(BASE_DIR, "jellyfin-auto-tags.py")
DICTIONARY = os.path.join(BASE_DIR, "Jellyfin-Genre-Mapping-NSFW-Reviewed.csv")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
PAGE_SIZE = 200

COMPOUND_SOURCE = (
    "hardcore, milf, bigtits, roleplay, family, stepmom, creampie, pornstars"
)

def read_literal_config(path):
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    wanted = {"JELLYFIN_URL", "API_KEY", "USER_ID"}
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            try:
                value = ast.literal_eval(node.value)
            except Exception:
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in wanted:
                    found[target.id] = value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id in wanted and node.value is not None:
                try:
                    found[node.target.id] = ast.literal_eval(node.value)
                except Exception:
                    pass
    missing = wanted - set(found)
    if missing:
        raise RuntimeError(
            "无法从 jellyfin-auto-tags.py 解析配置项："
            + ", ".join(sorted(missing))
            + "。请确认这三个配置是直接写成字符串常量。"
        )
    return str(found["JELLYFIN_URL"]).rstrip("/"), str(found["API_KEY"]), str(found["USER_ID"])

def api_get(base_url, api_key, path, params=None):
    url = base_url + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": 'MediaBrowser Token="{}"'.format(api_key),
            "Accept": "application/json",
            "User-Agent": "Jellyfin-Genre-DryRun/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=45) as response:
        if response.status != 200:
            raise RuntimeError("Jellyfin GET 返回 HTTP {}".format(response.status))
        return json.loads(response.read().decode("utf-8"))

def load_dictionary(path):
    mapping = {}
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
            if key in mapping:
                raise RuntimeError("词典存在重复 OriginalGenre（忽略大小写）：{}".format(original))
            mapping[key] = {
                "original": original,
                "chinese": (row.get("ChineseName") or "").strip(),
                "category": (row.get("Category") or "").strip(),
                "action": (row.get("Action") or "").strip(),
            }
    return mapping

def split_target(entry, mapping):
    # This one exact compound value is intentionally split; no general comma splitting.
    tokens = [x.strip() for x in entry.split(",")]
    translated = []
    missing = []
    for token in tokens:
        row = mapping.get(token.casefold())
        if row is None:
            missing.append(token)
        elif row["action"] == "删除":
            continue
        else:
            translated.append(row["chinese"])
    if missing:
        return None, missing
    return translated, []

def transform_genres(genres, mapping):
    output = []
    reasons = []
    unknown = []
    unresolved_split = []
    for raw in genres or []:
        source = str(raw).strip()
        if not source:
            continue

        if source.casefold() == COMPOUND_SOURCE.casefold():
            values, missing = split_target(source, mapping)
            if missing:
                output.append(source)
                unresolved_split.extend(missing)
                reasons.append("复合标签拆分未完成，原值保留")
            else:
                output.extend(values)
                reasons.append("复合标签拆分为 {} 项".format(len(values)))
            continue

        row = mapping.get(source.casefold())
        if row is None:
            output.append(source)
            unknown.append(source)
            reasons.append("词典未收录，原值保留")
            continue

        action = row["action"]
        if action == "删除":
            reasons.append("{}：按词典删除".format(source))
            continue
        if action == "拆分":
            output.append(source)
            unresolved_split.append(source)
            reasons.append("{}：缺少专用拆分规则，原值保留".format(source))
            continue

        output.append(row["chinese"])
        if action.startswith("合并到"):
            reasons.append("{} → {}（合并）".format(source, row["chinese"]))
        else:
            reasons.append("{} → {}".format(source, row["chinese"]))

    # De-duplicate final Chinese genres case-insensitively, preserving first-seen order.
    deduped = []
    seen = set()
    duplicates = []
    for value in output:
        key = value.casefold()
        if key in seen:
            duplicates.append(value)
            continue
        seen.add(key)
        deduped.append(value)
    if duplicates:
        reasons.append("最终去重：{}".format("、".join(duplicates)))

    changed = deduped != list(genres or [])
    return deduped, changed, reasons, unknown, unresolved_split

def main():
    for required_path in (CONFIG_SCRIPT, DICTIONARY):
        if not os.path.isfile(required_path):
            raise RuntimeError("找不到文件：" + required_path)

    base_url, api_key, user_id = read_literal_config(CONFIG_SCRIPT)
    mapping = load_dictionary(DICTIONARY)
    os.makedirs(REPORT_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(REPORT_DIR, "genre-backup-{}.json".format(timestamp))
    plan_path = os.path.join(REPORT_DIR, "genre-plan-{}.csv".format(timestamp))
    summary_path = os.path.join(REPORT_DIR, "genre-plan-summary-{}.json".format(timestamp))

    all_items = []
    start = 0
    while True:
        payload = api_get(
            base_url, api_key, "/Items",
            {
                "userId": user_id,
                "IncludeItemTypes": "Movie",
                "Recursive": "true",
                "Fields": "Genres,Path",
                "StartIndex": start,
                "Limit": PAGE_SIZE,
            },
        )
        batch = payload.get("Items") or []
        all_items.extend(batch)
        total = int(payload.get("TotalRecordCount") or len(all_items))
        print("已读取电影：{} / {}".format(len(all_items), total))
        if not batch or len(all_items) >= total:
            break
        start += len(batch)

    backup = []
    plan_rows = []
    action_counts = Counter()
    changed_count = 0
    unknown_count = 0
    unresolved_count = 0

    for item in all_items:
        item_id = str(item.get("Id") or "")
        name = str(item.get("Name") or "")
        path = str(item.get("Path") or "")
        original = list(item.get("Genres") or [])
        planned, changed, reasons, unknown, unresolved = transform_genres(original, mapping)

        backup.append({
            "Id": item_id,
            "Name": name,
            "Path": path,
            "Genres": original,
        })
        if changed:
            changed_count += 1
        if unknown:
            unknown_count += 1
        if unresolved:
            unresolved_count += 1
        status = "待变更" if changed else "无需变更"
        if unresolved:
            status += "；含待处理拆分"
        if unknown:
            status += "；含词典未收录"
        plan_rows.append({
            "Id": item_id,
            "Name": name,
            "Path": path,
            "OriginalGenres": json.dumps(original, ensure_ascii=False),
            "PlannedGenres": json.dumps(planned, ensure_ascii=False),
            "Changed": "是" if changed else "否",
            "Status": status,
            "Reasons": "；".join(reasons),
        })

    with open(backup_path, "w", encoding="utf-8") as f:
        json.dump({
            "CreatedAt": datetime.now().isoformat(timespec="seconds"),
            "LibraryType": "Movie",
            "ItemCount": len(backup),
            "Items": backup,
        }, f, ensure_ascii=False, indent=2)

    with open(plan_path, "w", encoding="utf-8-sig", newline="") as f:
        fields = [
            "Id", "Name", "Path", "OriginalGenres", "PlannedGenres",
            "Changed", "Status", "Reasons",
        ]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(plan_rows)

    summary = {
        "Mode": "DRY RUN - READ ONLY",
        "CreatedAt": datetime.now().isoformat(timespec="seconds"),
        "MovieCount": len(all_items),
        "DictionaryEntries": len(mapping),
        "ChangedMovies": changed_count,
        "UnchangedMovies": len(all_items) - changed_count,
        "MoviesWithUnknownGenres": unknown_count,
        "MoviesWithUnresolvedSplits": unresolved_count,
        "BackupFile": backup_path,
        "PlanFile": plan_path,
        "WritesPerformed": 0,
    }
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n===== DryRun 完成（只读）=====")
    for key, value in summary.items():
        print("{}：{}".format(key, value))
    print("\n没有向 Jellyfin 发送任何写入请求。")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR：{}".format(exc), file=sys.stderr)
        sys.exit(1)
