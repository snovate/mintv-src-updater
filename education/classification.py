"""Conservative classification shared by education collectors and reports."""
import re

GRADES = tuple(n + "年级" for n in "一二三四五六七八九") + ("高一", "高二", "高三")
ALIASES = {"高一年级": "高一", "高二年级": "高二", "高三年级": "高三"}
ALIASES.update(dict(zip(("初一", "初二", "初三"), GRADES[6:9])))
ALIASES.update({str(index) + "年级": name for index, name in enumerate(GRADES[:9], 1)})
ALIASES.update({"高" + str(index): name for index, name in enumerate(GRADES[9:], 1)})
RANGES = {"一至二年级": GRADES[:2], "三至四年级": GRADES[2:4],
          "五至六年级": GRADES[4:6]}
SUBJECT_ALIASES = {"生物": "生物学", "政治": "思想政治", "体育": "体育与健康",
                   "艺术·美术": "美术", "艺术·音乐": "音乐"}


def grade(value):
    return ALIASES.get(str(value or "").strip(), str(value or "").strip())


def title_grade(title):
    """Only explicit single-grade labels qualify; stages/topics are insufficient."""
    if re.search(r"[一二三四五六七八九1-9]\s*(?:至|到|[-—~～])\s*"
                 r"[一二三四五六七八九1-9]\s*年级", title):
        return ""
    labels = re.findall(r"(?<![一二三四五六七八九十\d])"
                        r"(?:[一二三四五六七八九1-9]年级|初[一二三]|高[一二三123](?:年级)?)", title)
    names = {grade(label) for label in labels}
    return names.pop() if len(names) == 1 else ""


def applicable_grades(course):
    raw = grade(course.get("grade"))
    explicit = course.get("applicableGrades")
    if isinstance(explicit, list):
        return [g for g in GRADES if g in {grade(v) for v in explicit}]
    return list(RANGES.get(raw, (raw,) if raw in GRADES else ()))


def normalize(course):
    """Never infer a school year, local adoption, or grade from a stage alone."""
    row = dict(course)
    row["grade"] = grade(row.get("grade"))
    row["applicableGrades"] = applicable_grades(row)
    row.setdefault("rawClassification", {k: course.get(k, "") for k in
                                        ("grade", "subject", "edition", "term")})
    subject = str(row.get("subject") or "").strip()
    row["subject"] = SUBJECT_ALIASES.get(subject, subject)
    text = str(row.get("title", ""))
    if row["grade"] == "学生读本":
        row.setdefault("resourceType", "student-reader")
    else:
        row.setdefault("resourceType", "teaching-course")
    if any(word in text for word in ("串讲", "复习", "高考")):
        row.setdefault("courseType", "review")
    else:
        row.setdefault("courseType", "unclassified")
    row.setdefault("stage", ("小学" if any(g in GRADES[:6] for g in row["applicableGrades"])
                            else "初中" if any(g in GRADES[6:9] for g in row["applicableGrades"])
                            else "高中" if row["applicableGrades"]
                            else row["grade"] if row["grade"] in ("小学", "初中", "高中") else ""))
    return row


def title_volume(title):
    match = re.search(r"([上下])\s*册", title)
    if match:
        return match.group(1) + "册"
    if "全一册" in title:
        return "全一册"
    match = re.search(r"(选择性必修|必修|选修)\s*([一二三四五六七八九十\d]+)", title)
    return "".join(match.groups()) if match else ""
