"""Field-by-field diff along a provenance chain (the step before the LLM writes descriptions and reasons).

Usage:
    python build_provenance_diff.py provenance/versions_v2.0.yaml [-o provenance/genesis_v2.0_diff.json]

Each version in the manifest is a file in this folder or a git commit (git show <commit>:<path>).
Templates and breakdowns are flattened to {field path: attributes}; each step diffs two consecutive versions.
"""
import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

import yaml

from compare_breakdowns import fields
from generate_breakdown import parse_template

HERE = Path(__file__).parent


def git(*args):
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                          check=True).stdout


def load_text(v):
    return (HERE / v["file"]).read_text(encoding="utf-8") if "file" in v else git("show", f"{v['commit']}:{v['path']}")


def norm(x):
    return " ".join(x.split()) if isinstance(x, str) else x  # whitespace-only edits are not changes


def is_breakdown(text):
    try:
        tree = yaml.safe_load(text)
    except yaml.YAMLError:
        return False
    return isinstance(tree, dict) and any(isinstance(n, dict) and "visible" in n for n in tree.values())


def flatten(text):
    """path -> {attribute: value}. Breakdowns keep their field keys (minus child blocks);
    templates keep the placeholder value, the [tags], the comment text and whether the key is a list."""
    if is_breakdown(text):
        return {p: {k: norm(v) for k, v in n.items() if not (k == "value" and isinstance(v, dict))}
                for p, n in fields(yaml.safe_load(text)).items()}
    nodes, _ = parse_template(text)
    return {n["path"]: {"value": norm(n["raw_value"]), "tags": n["tags"], "comment": norm(n["text"]),
                        "is_list": n["is_list"]} for n in nodes}


def diff(a, b, converted=False):
    """Changes from flat version a to flat version b, in b's field order (removed fields last).
    converted=True (template -> breakdown): attributes differ in meaning, so keep both sides whole."""
    out = {}
    for p in list(b) + [p for p in a if p not in b]:
        if p not in b:
            out[p] = {"change": "removed", "before": a[p]}
        elif p not in a:
            out[p] = {"change": "added", "after": b[p]}
        elif converted or a[p] != b[p]:
            if converted:
                out[p] = {"change": "converted", "before": a[p], "after": b[p]}
            else:
                out[p] = {"change": "modified", "attributes": {
                    k: {"from": a[p].get(k), "to": b[p].get(k)}
                    for k in list(a[p]) + [k for k in b[p] if k not in a[p]] if a[p].get(k) != b[p].get(k)}}
    return out


def build(manifest_path):
    m = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8"))
    vers = {v["id"]: v for v in m["versions"]}
    texts = {i: load_text(v) for i, v in vers.items()}
    flat = {i: flatten(t) for i, t in texts.items()}
    kind = {i: is_breakdown(t) for i, t in texts.items()}
    steps, log = [], {}
    for s in m["steps"]:
        to = vers[s["to"]]
        commit = to.get("commit") or to.get("added_in")
        meta = {"step": f"{s['from']} -> {s['to']}", "label": s["label"], "by": s["by"], "commit": commit,
                "date": git("log", "-1", "--format=%ad", "--date=short", commit).strip() if commit else None}
        d = diff(flat[s["from"]], flat[s["to"]], converted=kind[s["from"]] != kind[s["to"]])
        steps.append({**meta, "fields_changed": len(d), **Counter(x["change"] for x in d.values())})
        for p, x in d.items():
            log.setdefault(p, []).append({**meta, **x})
    last = flat[m["steps"][-1]["to"]]
    order = list(last) + [p for p in log if p not in last]  # final file order, then fields that were dropped
    return {"manifest": str(manifest_path), "steps": steps,
            "fields": {p: log[p] for p in order if p in log}}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("manifest")
    ap.add_argument("-o", "--out", default="provenance/genesis_v2.0_diff.json")
    a = ap.parse_args()
    result = build(a.manifest)
    Path(a.out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {a.out}: {len(result['fields'])} fields with at least one change")
    for s in result["steps"]:
        kinds = ", ".join(f"{k} {s[k]}" for k in ("modified", "added", "removed", "converted") if k in s)
        print(f"  {s['step']:58} {s['label']:8} {s['fields_changed']:>4} fields ({kinds})")


if __name__ == "__main__":
    main()
