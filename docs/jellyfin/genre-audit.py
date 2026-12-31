#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Jellyfin Movie Genre read-only audit.

- GET only: never sends POST/PUT/PATCH/DELETE.
- Reads Jellyfin URL/API_KEY/USER_ID from sibling jellyfin-auto-tags.py via AST
  literal parsing; the existing script is never imported or executed.
- Audits the dictionary and all Movie Genres, then writes a private JSON report
  under ./reports. Do not publish reports: they contain media names/IDs/paths.
"""
import ast
import csv
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from collections import defaultdict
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
        raise RuntimeError(
            "无法从 jellyfin-auto-tags.py 解析配置项：" +
            ", ".join(sorted(missing)) +
            "。请确认配置仍是直接字符串常量。"
        )
    return (
        str(found["JELLYFIN_URL"]).rstrip("/"),
        str(found["API_KEY"]),
        str(found["USER_ID"]),
    )


def api_get(base_url, api_key, path, params=None):
    url = base_url + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": 'MediaBrowser Token="{}"'.format(api_key),
            "Accept": "application/json",
            "User-Agent": "Jellyfin-Genre-Audit/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        if response.status != 200:
            raise RuntimeError("Jellyfin GET 返回 HTTP {}".format(response.status))
        return json.loads(response.read().decode("utf-8"))


def load_dictionary(path):
    rows = []
    by_original = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"OriginalGenre", "ChineseName", "Category", "Action"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise RuntimeError("词典缺少必要列：" + ", ".join(sorted(required)))
        for line_no, row in enumerate(reader, 2):
            original = (row.get("OriginalGenre") or "").strip()
            if not original:
                continue
            entry = {
                "line": line_no,
                "original": original,
                "chinese": (row.get("ChineseName") or "").strip(),
                "category": (row.get("Category") or "").strip(),
                "action": (row.get("Action") or "").strip(),
            }
            rows.append(entry)
            by_original.setdefault(original.casefold(), []).append(entry)
    return rows, by_original


def normalized_name(value):
    value = unicodedata.normalize("NFKC", str(value)).casefold()
    return "".join(
        ch for ch in value
        if not unicodedata.category(ch).startswith(("P", "Z", "S"))
    )


def duplicate_groups(values, key_func):
    grouped = defaultdict(list)
    for value in values:
        grouped[key_func(value)].append(value)
    return [group for group in grouped.values() if len(group) > 1]


def audit_dictionary(rows, by_original):
    exact = duplicate_groups(
        [r["original"] for r in rows], lambda x: x
    )
    folded = duplicate_groups(
        [r["original"] for r in rows], lambda x: x.casefold()
    )
    active = [r for r in rows if r["action"] != "删除" and r["chinese"]]
    translated = defaultdict(list)
    for row in active:
        translated[row["chinese"]].append(row)
    translation_duplicates = [
        {"ChineseName": name, "Count": len(group),
         "OriginalGenres": [r["original"] for r in group],
         "Actions": [r["action"] for r in group]}
        for name, group in translated.items() if len(group) > 1
    ]
    action_mismatches = []
    for row in rows:
        match = re.fullmatch(r'合并到「(.*)」', row["action"])
        if match and match.group(1) != row["chinese"]:
            action_mismatches.append({
                "Line": row["line"],
                "OriginalGenre": row["original"],
                "ChineseName": row["chinese"],
                "Action": row["action"],
                "ActionTarget": match.group(1),
            })
    return {
        "EntryCount": len(rows),
        "OriginalGenreExactDuplicateGroups": exact,
        "OriginalGenreCasefoldDuplicateGroups": folded,
        "TranslationDuplicateGroups": translation_duplicates,
        "TranslationDuplicateGroupCount": len(translation_duplicates),
        "ActionTargetMismatches": action_mismatches,
        "ActionTargetMismatchCount": len(action_mismatches),
        "OriginalGenreDuplicateCount": sum(len(x) - 1 for x in exact),
    }


def fetch_all_movies(base_url, api_key, user_id):
    items = []
    start = 0
    expected_total = None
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
        total = int(payload.get("TotalRecordCount") or (len(items) + len(batch)))
        if expected_total is None:
            expected_total = total
        items.extend(batch)
        print("读取电影：{} / {}".format(len(items), expected_total))
        if not batch or len(items) >= expected_total:
            break
        start += len(batch)
    if expected_total is not None and len(items) != expected_total:
        raise RuntimeError(
            "分页读取数量不一致：实际 {}，服务端报告 {}".format(
                len(items), expected_total
            )
        )
    return items


def audit_movies(items, rows, by_original):
    # Jellyfin already stores planner ChineseName outputs after migration.
    # Treat non-deleted dictionary ChineseName values as valid final Genres.
    # The dedicated compound split emits component ChineseName values, which
    # are covered by this same output set.
    known_final_genres = {
        row["chinese"].casefold()
        for row in rows
        if row["action"] != "删除" and row["chinese"]
    }
    exact_duplicate_movies = []
    casefold_duplicate_movies = []
    normalized_duplicate_movies = []
    observed = defaultdict(list)
    unknown = defaultdict(list)

    for item in items:
        item_id = str(item.get("Id") or "")
        name = str(item.get("Name") or "")
        path = str(item.get("Path") or "")
        genres = [str(x) for x in (item.get("Genres") or [])]
        exact = duplicate_groups(genres, lambda x: x)
        folded = duplicate_groups(genres, lambda x: x.casefold())
        normalized = duplicate_groups(
            genres, normalized_name
        )
        base = {"ItemId": item_id, "Name": name, "Path": path}
        if exact:
            exact_duplicate_movies.append(dict(base, DuplicateGenres=exact))
        if folded:
            casefold_duplicate_movies.append(dict(base, DuplicateGenres=folded))
        if normalized:
            normalized_duplicate_movies.append(dict(base, DuplicateGenres=normalized))

        for genre in genres:
            observed[genre].append(base)
            key = genre.casefold()
            if key == COMPOUND_SOURCE.casefold():
                # This one exact compound label has a dedicated planner split rule.
                parts = [x.strip() for x in genre.split(",")]
                missing = [
                    p for p in parts
                    if p.casefold() not in by_original
                ]
                if missing:
                    unknown[genre].append(dict(base, MissingParts=missing))
            elif key not in by_original and key not in known_final_genres:
                unknown[genre].append(base)

    near_groups = []
    for group in duplicate_groups(list(observed.keys()), normalized_name):
        near_groups.append({
            "Genres": group,
            "MovieCountByGenre": {
                genre: len(observed[genre]) for genre in group
            },
        })

    unknown_rows = [
        {"Genre": genre, "MovieCount": len(refs), "Movies": refs}
        for genre, refs in sorted(unknown.items(), key=lambda x: x[0].casefold())
    ]
    recognized_translated_genres = sorted(
        genre for genre in observed
        if genre.casefold() in known_final_genres
    )
    return {
        "MovieCount": len(items),
        "RecognizedTranslatedGenreCount": len(recognized_translated_genres),
        "RecognizedTranslatedGenres": recognized_translated_genres,
        "MovieExactDuplicateCount": len(exact_duplicate_movies),
        "MovieExactDuplicates": exact_duplicate_movies,
        "MovieCasefoldDuplicateCount": len(casefold_duplicate_movies),
        "MovieCasefoldDuplicates": casefold_duplicate_movies,
        "MovieNormalizedDuplicateCount": len(normalized_duplicate_movies),
        "MovieNormalizedDuplicates": normalized_duplicate_movies,
        "LibraryNearDuplicateGenreGroups": near_groups,
        "LibraryNearDuplicateGenreGroupCount": len(near_groups),
        "UnknownGenreCount": len(unknown_rows),
        "UnknownGenres": unknown_rows,
        "ObservedGenreCount": len(observed),
    }


def main():
    for path in (CONFIG_SCRIPT, DICTIONARY):
        if not os.path.isfile(path):
            raise RuntimeError("找不到文件：" + path)
    base_url, api_key, user_id = read_literal_config(CONFIG_SCRIPT)
    rows, by_original = load_dictionary(DICTIONARY)
    items = fetch_all_movies(base_url, api_key, user_id)

    dictionary_result = audit_dictionary(rows, by_original)
    movie_result = audit_movies(items, rows, by_original)
    os.makedirs(REPORT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    report_path = os.path.join(REPORT_DIR, "genre-audit-{}.json".format(stamp))
    report = {
        "CreatedAt": datetime.now().isoformat(timespec="seconds"),
        "Mode": "READ ONLY - GET ONLY",
        "WritesPerformed": 0,
        "Dictionary": dictionary_result,
        "Jellyfin": movie_result,
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n===== 只读检查结果 =====")
    print("电影总数：{}".format(movie_result["MovieCount"]))
    print("词典条目：{}".format(dictionary_result["EntryCount"]))
    print("原始词条完全重复组：{}".format(
        len(dictionary_result["OriginalGenreExactDuplicateGroups"])))
    print("原始词条忽略大小写重复组：{}".format(
        len(dictionary_result["OriginalGenreCasefoldDuplicateGroups"])))
    print("中文译名重复组：{}".format(
        dictionary_result["TranslationDuplicateGroupCount"]))
    print("Action 目标不一致：{}".format(
        dictionary_result["ActionTargetMismatchCount"]))
    print("电影内完全重复：{} 部".format(
        movie_result["MovieExactDuplicateCount"]))
    print("电影内忽略大小写重复：{} 部".format(
        movie_result["MovieCasefoldDuplicateCount"]))
    print("电影内标点/空格归一化重复：{} 部".format(
        movie_result["MovieNormalizedDuplicateCount"]))
    print("全库近似 Genre 名称组：{}".format(
        movie_result["LibraryNearDuplicateGenreGroupCount"]))
    print("已识别的中文译名 Genre：{}".format(
        movie_result["RecognizedTranslatedGenreCount"]))
    print("词典未覆盖的 Genre：{}".format(movie_result["UnknownGenreCount"]))
    print("写入操作：0")
    print("报告：{}".format(report_path))
    print("\n检查结束：没有执行任何写入。")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR：{}".format(exc), file=sys.stderr)
        sys.exit(1)
