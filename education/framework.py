"""Administrative browsing metadata, independent of resource discovery."""
import json
import concurrent.futures
from pathlib import Path
import urllib.request

GRADES = ["一年级", "二年级", "三年级", "四年级", "五年级", "六年级",
          "七年级", "八年级", "九年级", "高一", "高二", "高三"]
SUBJECTS = ["语文", "数学", "英语", "道德与法治", "思想政治", "历史", "地理",
            "物理", "化学", "生物学", "科学", "信息科技", "体育与健康", "音乐", "美术", "劳动"]


def load():
    return json.loads(Path(__file__).with_name("framework.json").read_text(encoding="utf-8"))


def refresh_regions(destinations, retry_only=False):
    """Read the provider's administrative hierarchy, retaining old branches on failure."""
    base = "https://geo.datav.aliyun.com/areas_v3/bound/"
    previous = load()
    rows = {r["code"]: r for r in previous["regions"]}
    failures = []

    def children(code, parent):
        url = base + code + "_full.json"
        with urllib.request.urlopen(url, timeout=15) as response:
            features = json.load(response)["features"]
        result = []
        for feature in features:
            item = feature["properties"]
            ident, name = str(item.get("adcode", "")), item.get("name", "")
            if not ident.isdigit() or not name or ident == code:
                continue
            result.append({"code": ident, "parent": parent, "name": name,
                           "source": url, "level": item.get("level", ""),
                           "childrenNum": int(item.get("childrenNum", 0))})
        if not result:
            raise ValueError("Empty administrative branch: " + code)
        return result

    if retry_only:
        pending = [(item["code"], item["code"]) for item in previous.get("geographyRefreshFailures", [])
                   if item["code"] in rows]
        provinces = []
    else:
        provinces = children("100000", "")
    for row in provinces:
        rows[row["code"]] = row
    if not retry_only:
        pending = [(p["code"], p["code"]) for p in provinces]
    for depth in range(1 if retry_only else 2):
        next_level = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            tasks = {pool.submit(children, code, parent): code for code, parent in pending}
            for future in concurrent.futures.as_completed(tasks):
                code = tasks[future]
                try:
                    branch = future.result()
                    for row in branch:
                        # Municipalities expose districts directly: add one city-level node.
                        if not retry_only and depth == 0 and row["level"] == "district":
                            synthetic = code + "-city"
                            rows[synthetic] = {"code": synthetic, "parent": code,
                                               "name": rows[code]["name"], "source": rows[code]["source"]}
                            row["parent"] = synthetic
                        rows[row["code"]] = row
                        if not retry_only and depth == 0 and row["level"] == "city" and row["childrenNum"]:
                            next_level.append((row["code"], row["code"]))
                except Exception as error:
                    failures.append({"code": code, "error": str(error)})
        pending = next_level
    if any(row["parent"] and row["parent"] not in rows for row in rows.values()):
        raise ValueError("Administrative hierarchy contains orphan records")
    previous["regions"] = [{k: r[k] for k in ("code", "parent", "name", "source")}
                           for r in sorted(rows.values(), key=lambda r: r["code"])]
    previous["geographyScope"] = "DataV行政区层级；保留来源，未声明为当年官方教材采用区域名录"
    previous["geographyRefreshFailures"] = failures
    for destination in destinations:
        path = Path(destination)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(previous, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    print(json.dumps({"regions": len(rows), "failures": failures}, ensure_ascii=False))


def generate(reference, destinations):
    """Import sourced geography only; never import unverified textbook assignments."""
    raw = json.loads(Path(reference).read_text(encoding="utf-8-sig"))
    regions = [{key: str(row.get(key, "")) for key in ("code", "parent", "name", "source")}
               for row in raw["regions"]]
    codes = {row["code"] for row in regions}
    if len(codes) != len(regions) or "420000" not in codes:
        raise ValueError("Invalid Hubei geography")
    for row in regions:
        if row["parent"] and row["parent"] not in codes:
            raise ValueError("Orphan administrative region")
        if not row["source"].startswith("https://geo.datav.aliyun.com/"):
            raise ValueError("Missing administrative provenance")
    payload = {"regions": regions, "grades": GRADES, "subjects": SUBJECTS,
               "schoolYears": ["未标注学年"],
               "terms": ["上册", "下册", "全一册"],
               "geographyScope": "湖北省；其他省份待导入有来源的行政区数据",
               "textbookAssignments": [],
               "assignmentStatus": "尚无经核验的地区教材采用表；全国教材仅供参考"}
    for destination in destinations:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    import sys
    if sys.argv[1] == "--refresh-regions":
        refresh_regions(sys.argv[2:])
    elif sys.argv[1] == "--retry-regions":
        refresh_regions(sys.argv[2:], retry_only=True)
    else:
        generate(sys.argv[1], sys.argv[2:])
