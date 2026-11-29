#!/usr/bin/env python3
"""Regenerate refactor/findings.json from the area docs. Usage: regen.py DIR [--check]"""
import json, re, sys, os, collections

D = sys.argv[1]
old = json.load(open(os.path.join(D, "findings.json")))
areas = []
for f in old["findings"]:
    if f["area"] not in areas:
        areas.append(f["area"])
ID = re.compile(r"\b([A-Z]+(?:-[A-Z]+)?-\d+)\b")

FIELDS = {"Problem": "problem", "Proposal": "proposal", "Dropped": "dropped",
          "Risk, compatibility, migration": "risk", "Evidence": "evidence"}
META = {"Kind": "kind", "Impact": "impact", "Effort": "effort", "Confidence": "confidence",
        "Files": "files", "Also covers": "also_covers", "Depends on": "depends_on", "See also": "see_also"}


def ids(text):
    out = []
    for m in ID.findall(text):
        if m not in out:
            out.append(m)
    return out


def parse(area):
    text = open(os.path.join(D, area + ".md")).read()
    title = text.splitlines()[0].lstrip("# ").strip()
    secs = re.split(r"^## ", text, flags=re.M)
    res = []
    for s in secs[1:]:
        head, _, body = s.partition("\n")
        m = re.match(r"([A-Z]+(?:-[A-Z]+)?-\d+) · (.*)", head)
        if m:
            e = {"id": m.group(1), "area": area, "area_name": title, "status": "canonical",
                 "title": m.group(2).strip(), "doc": f"{area}.md#{m.group(1).lower()}"}
            body = re.split(r"\n<a id=", body)[0].rstrip()
            lines = body.strip("\n").split("\n")
            i = 0
            meta = collections.OrderedDict()
            while i < len(lines) and lines[i].startswith("- **"):
                mm = re.match(r"- \*\*(.+?):\*\* (.*)", lines[i])
                k = META[mm.group(1)]
                if k == "see_also" and k in meta:
                    meta[k] = meta[k] + "; " + mm.group(2)
                else:
                    meta[k] = mm.group(2)
                i += 1
            rest = "\n".join(lines[i:]).strip("\n")
            parts = re.split(r"^\*\*(Problem|Proposal|Dropped|Risk, compatibility, migration|Evidence)\.\*\* ?", rest, flags=re.M)
            fields = {}
            for j in range(1, len(parts), 2):
                fields[FIELDS[parts[j]]] = parts[j + 1].strip("\n").strip()
            e["kind"] = meta["kind"]
            e["impact"] = meta["impact"]
            e["effort"] = meta["effort"]
            e["verdict"] = re.match(r"(\w+)", meta["confidence"]).group(1).lower()
            e["confidence"] = meta["confidence"]
            e["files"] = re.findall(r"`([^`]+)`", meta.get("files", ""))
            for k in ("also_covers", "depends_on", "see_also"):
                if k in meta:
                    e[k] = ids(meta[k])
                    e[k + "_text"] = meta[k]
            for k in ("problem", "proposal", "dropped", "risk", "evidence"):
                if k in fields:
                    e[k] = fields[k]
            res.append(e)
        elif head.startswith("Merged into other findings"):
            for row in body.splitlines():
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if len(cells) == 4 and ID.fullmatch(cells[0]):
                    res.append({"id": cells[0], "area": area, "area_name": title, "status": "merged",
                                "title": cells[1], "verdict": cells[2],
                                "merged_into": ids(re.sub(r"\]\([^)]*\)", "]", cells[3])),
                                "note": re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cells[3])})
        elif head.startswith("Refuted"):
            for row in body.splitlines():
                mm = re.match(r"- ([A-Z]+(?:-[A-Z]+)?-\d+): (.*)", row)
                if mm:
                    res.append({"id": mm.group(1), "area": area, "area_name": title,
                                "status": "refuted", "title": mm.group(2).strip(), "verdict": "refuted"})
    return res


new = []
for a in areas:
    new.extend(parse(a))
counts = collections.Counter(f["status"] for f in new)
out = dict(old)
out["counts"] = {"canonical": counts["canonical"], "merged": counts["merged"], "refuted": counts["refuted"]}
out["findings"] = new

if "--check" in sys.argv:
    o = {f["id"]: f for f in old["findings"]}
    n = {f["id"]: f for f in new}
    print("ids only old:", set(o) - set(n), "only new:", set(n) - set(o))
    for k in o:
        if k in n:
            for fld in set(o[k]) | set(n[k]):
                a, b = o[k].get(fld), n[k].get(fld)
                if isinstance(a, str): a = re.sub(r"\s*<a id=[^>]*></a>\s*$", "", a).strip()
                if isinstance(b, str): b = b.strip()
                if a != b:
                    print(k, fld, "\n  OLD", repr(o[k].get(fld))[:200], "\n  NEW", repr(n[k].get(fld))[:200])
else:
    with open(os.path.join(D, "findings.json"), "w") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print(out["counts"])
