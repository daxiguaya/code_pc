#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Jellyfin Movie Genre writer with guarded APPLY and ROLLBACK modes.

Default: DRY RUN only. Writes require APPLY=1.
This script changes only the Genres field in a freshly fetched full BaseItemDto.
Never upload runtime reports/backups: they contain private library paths and IDs.
"""
import argparse
import ast
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_SCRIPT = os.path.join(BASE_DIR, "jellyfin-auto-tags.py")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
PAGE_DELAY = 0.05

def read_config():
    with open(CONFIG_SCRIPT, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=CONFIG_SCRIPT)
    wanted = {"JELLYFIN_URL", "API_KEY", "USER_ID"}
    found = {}
    for node in ast.walk(tree):
        targets = []
        value_node = None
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
    missing = wanted - found.keys()
    if missing:
        raise RuntimeError("配置缺少常量：" + ", ".join(sorted(missing)))
    return str(found["JELLYFIN_URL"]).rstrip("/"), str(found["API_KEY"]), str(found["USER_ID"])

class Jellyfin:
    def __init__(self, base, token, user_id):
        self.base, self.token, self.user_id = base, token, user_id

    def request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": 'MediaBrowser Token="{}"'.format(self.token),
            "Accept": "application/json",
            "User-Agent": "Jellyfin-Genre-Writer/1.0",
        }
        # Content-Type is only meaningful when sending a JSON request body.
        # Keep GET headers aligned with the proven read-only planner requests.
        if data is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers,
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            raw = response.read()
            if not raw:
                return None
            return json.loads(raw.decode("utf-8"))

    def get_item(self, item_id):
        path = "/Items/" + urllib.parse.quote(item_id, safe="")
        # Match the proven read pattern used by genre-plan.py: item detail
        # requests must carry the configured Jellyfin userId on this server.
        path += "?" + urllib.parse.urlencode({"userId": self.user_id})
        return self.request("GET", path)

    def update_item(self, item_id, dto):
        return self.request("POST", "/Items/" + urllib.parse.quote(item_id, safe=""), dto)

def norm_genres(value):
    return list(value or [])

def load_plan(path):
    rows = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"Id", "OriginalGenres", "PlannedGenres", "Changed"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise RuntimeError("计划 CSV 缺少列：" + ", ".join(sorted(required)))
        for row in reader:
            item_id = (row.get("Id") or "").strip()
            if not item_id or item_id in rows:
                raise RuntimeError("计划 CSV 存在空/重复 ItemId：" + repr(item_id))
            original = json.loads(row["OriginalGenres"])
            planned = json.loads(row["PlannedGenres"])
            if not isinstance(original, list) or not isinstance(planned, list):
                raise RuntimeError("Genres 必须是 JSON 数组，ItemId=" + item_id)
            rows[item_id] = {
                "original": original, "planned": planned,
                "changed": (row.get("Changed") or "").strip() == "是",
            }
    if not rows:
        raise RuntimeError("计划 CSV 为空")
    return rows

def atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def append_jsonl(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())

def load_jsonl(path):
    result = []
    with open(path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if line.strip():
                try:
                    result.append(json.loads(line))
                except Exception as exc:
                    raise RuntimeError("日志第 {} 行损坏：{}".format(line_no, exc))
    return result

def run_apply(api, plan, user_id, do_write, max_items=None):
    targets = {k: v for k, v in plan.items() if v["changed"]}
    if max_items is not None:
        if max_items < 1:
            raise RuntimeError("--max-items 必须是大于 0 的整数")
        targets = dict(list(targets.items())[:max_items])
    if not targets:
        raise RuntimeError("计划中没有需要变更的电影")
    print("目标电影：{}；模式：{}".format(len(targets), "APPLY" if do_write else "DRY RUN"))
    # Full preflight: fetch every target and compare Genres before any write.
    snapshots = {}
    for index, (item_id, entry) in enumerate(targets.items(), 1):
        try:
            dto = api.get_item(item_id)
        except Exception as exc:
            raise RuntimeError("读取电影详情失败，ItemId={}：{}".format(item_id, exc)) from exc
        if not isinstance(dto, dict) or str(dto.get("Id") or "") != item_id:
            raise RuntimeError("详情 DTO 无效或 Id 不匹配：" + item_id)
        current = norm_genres(dto.get("Genres"))
        if current != entry["original"]:
            raise RuntimeError("预检冲突，整批中止：{} 当前 Genres 与计划不一致".format(item_id))
        snapshots[item_id] = dto
        if index % 100 == 0:
            print("预检：{} / {}".format(index, len(targets)))
    print("全量预检通过：{} 部".format(len(snapshots)))
    if not do_write:
        print("DRY RUN：未写入。确认后设置 APPLY=1 再运行。")
        return

    os.makedirs(REPORT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(REPORT_DIR, "genre-full-backup-{}.json".format(stamp))
    journal_path = os.path.join(REPORT_DIR, "genre-write-journal-{}.jsonl".format(stamp))
    backup = {
        "CreatedAt": datetime.now().isoformat(timespec="seconds"),
        "LibraryType": "Movie",
        "ItemCount": len(snapshots),
        "Items": snapshots,
        "Plan": {k: {"OriginalGenres": v["original"], "PlannedGenres": v["planned"]} for k, v in targets.items()},
    }
    # Persist and fsync the complete full-object backup before the first POST.
    atomic_json(backup_path, backup)
    print("完整对象备份已落盘：{}".format(backup_path))
    print("逐项写入日志：{}".format(journal_path))

    success = 0
    for index, (item_id, entry) in enumerate(targets.items(), 1):
        try:
            current_dto = api.get_item(item_id)
            if norm_genres(current_dto.get("Genres")) != entry["original"]:
                raise RuntimeError("写前冲突：Genres 已变化")
            updated = dict(current_dto)
            updated["Genres"] = entry["planned"]
            # Record intent durably before POST: POST may succeed even if the
            # response or subsequent verification is lost.
            append_jsonl(journal_path, {
                "ItemId": item_id, "Status": "write-attempted",
                "OriginalGenres": entry["original"], "PlannedGenres": entry["planned"],
                "At": datetime.now().isoformat(timespec="seconds"),
            })
            api.update_item(item_id, updated)
            verified = api.get_item(item_id)
            if norm_genres(verified.get("Genres")) != entry["planned"]:
                raise RuntimeError("POST 后 GET 验证失败")
            append_jsonl(journal_path, {
                "ItemId": item_id, "Status": "success",
                "OriginalGenres": entry["original"], "PlannedGenres": entry["planned"],
                "VerifiedAt": datetime.now().isoformat(timespec="seconds"),
            })
            success += 1
        except Exception as exc:
            append_jsonl(journal_path, {
                "ItemId": item_id, "Status": "failed",
                "Error": str(exc), "At": datetime.now().isoformat(timespec="seconds"),
            })
            print("失败，停止后续写入：{}：{}".format(item_id, exc), file=sys.stderr)
            break
        if index % 25 == 0 or index == len(targets):
            print("写入验证：{} / {}；成功 {}".format(index, len(targets), success))
        time.sleep(PAGE_DELAY)
    print("执行结束。成功验证：{} / {}。".format(success, len(targets)))
    print("备份：{}".format(backup_path))
    print("日志：{}".format(journal_path))

def run_rollback(api, backup_path, journal_path, do_write):
    with open(backup_path, "r", encoding="utf-8") as f:
        backup = json.load(f)
    original_items = backup.get("Items") or {}
    plan = backup.get("Plan") or {}
    journal = load_jsonl(journal_path)
    # Include every item for which a POST was attempted, even if the POST
    # response or post-write GET failed. The latest library state decides:
    # planned => restore; original => already safe; anything else => stop.
    attempted = set()
    for record in journal:
        if record.get("Status") in ("write-attempted", "success"):
            attempted.add(record["ItemId"])
    if not attempted:
        raise RuntimeError("日志中没有 POST 尝试记录，无需回滚")
    current_dtos = {}
    already_original = 0
    for item_id in attempted:
        if item_id not in original_items or item_id not in plan:
            raise RuntimeError("备份缺少项目：" + item_id)
        dto = api.get_item(item_id)
        if not isinstance(dto, dict) or str(dto.get("Id") or "") != item_id:
            raise RuntimeError("回滚详情 DTO 无效或 Id 不匹配：" + item_id)
        current_genres = norm_genres(dto.get("Genres"))
        expected = plan[item_id]["PlannedGenres"]
        original = norm_genres(original_items[item_id].get("Genres"))
        if current_genres == expected:
            current_dtos[item_id] = dto
        elif current_genres == original:
            already_original += 1
        else:
            raise RuntimeError("回滚预检冲突，整批中止：{} 当前 Genres 既非本次写入值也非备份原值".format(item_id))
    print("回滚目标：{}；已是原值：{}；模式：{}".format(len(current_dtos), already_original, "ROLLBACK" if do_write else "DRY RUN"))
    if not do_write:
        print("回滚预检通过；DRY RUN 未写入。设置 APPLY=1 才会执行回滚。")
        return
    journal_rollback = journal_path + ".rollback.jsonl"
    restored = 0
    for index, (item_id, dto) in enumerate(current_dtos.items(), 1):
        try:
            fresh = api.get_item(item_id)
            expected = plan[item_id]["PlannedGenres"]
            if norm_genres(fresh.get("Genres")) != expected:
                raise RuntimeError("回滚写前冲突：Genres 已变化")
            updated = dict(fresh)  # preserve all current non-Genres fields
            updated["Genres"] = norm_genres(original_items[item_id].get("Genres"))
            api.update_item(item_id, updated)
            verified = api.get_item(item_id)
            if norm_genres(verified.get("Genres")) != updated["Genres"]:
                raise RuntimeError("回滚后 GET 验证失败")
            append_jsonl(journal_rollback, {
                "ItemId": item_id, "Status": "rollback-success",
                "At": datetime.now().isoformat(timespec="seconds"),
            })
            restored += 1
        except Exception as exc:
            append_jsonl(journal_rollback, {
                "ItemId": item_id, "Status": "rollback-failed",
                "Error": str(exc), "At": datetime.now().isoformat(timespec="seconds"),
            })
            print("回滚失败，停止后续：{}：{}".format(item_id, exc), file=sys.stderr)
            break
        time.sleep(PAGE_DELAY)
    print("回滚验证成功：{} / {}".format(restored, len(current_dtos)))
    print("回滚日志：{}".format(journal_rollback))

def main():
    parser = argparse.ArgumentParser(description="Jellyfin Movie Genre guarded writer")
    parser.add_argument("--mode", choices=("apply", "rollback"), default="apply")
    parser.add_argument("--plan", help="DryRun 生成的 genre-plan-*.csv（apply 必填）")
    parser.add_argument("--backup", help="apply 生成的完整对象备份 JSON（rollback 必填）")
    parser.add_argument("--journal", help="apply 生成的 JSONL 写入日志（rollback 必填）")
    parser.add_argument("--max-items", type=int, help="仅处理计划中前 N 部待变更电影；适合先做单部写入验证")
    args = parser.parse_args()
    base, token, user_id = read_config()
    api = Jellyfin(base, token, user_id)
    do_write = os.environ.get("APPLY", "0") == "1"
    if args.mode == "apply":
        if not args.plan:
            parser.error("--mode apply 必须提供 --plan")
        run_apply(api, load_plan(args.plan), user_id, do_write, args.max_items)
    else:
        if not args.backup or not args.journal:
            parser.error("--mode rollback 必须提供 --backup 和 --journal")
        run_rollback(api, args.backup, args.journal, do_write)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR：{}".format(exc), file=sys.stderr)
        sys.exit(1)
