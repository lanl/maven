"""Ask an LLM to describe each change in the provenance diff and give its reason, with a checked source quote.

Usage:
    python annotate_provenance.py provenance/genesis_v2.0_diff.json --sources FILE [FILE ...]
        [--manifest provenance/versions_v2.0.yaml] [-o provenance/genesis_v2.0_provenance.json]
        [--step v8_final] [--batch 25] [--dry-run]

The LLM settings are MAVEN's (~/.maven_config/ai_api_keys.txt: AI_MODEL, AI_API_URL, AI_API_KEY).
Sources can be .md/.yaml/.txt or .docx. Each entry gets a description, documented_in (where the change is
written down) and a reason (why, if a source says it). A quote not found word for word in its source is
dropped, and its reason becomes "not recorded". Re-running skips entries already annotated in the output file.
"""
import argparse
import json
import os
import re
from pathlib import Path

import yaml

from build_provenance_diff import git

HERE = Path(__file__).parent
PROMPT = HERE / "provenance" / "provenance_prompt.md"
NOT_RECORDED = "not recorded"


def read_source(path):
    p = Path(path)
    if p.suffix == ".docx":
        import docx
        return "\n".join(par.text for par in docx.Document(p).paragraphs)
    return p.read_text(encoding="utf-8")


def squash(s):
    return " ".join(str(s).replace("‘", "'").replace("’", "'").replace("“", '"')
                    .replace("”", '"').split())


def commits_source(manifest):
    """Full commit messages of the chain, as one more source the LLM can quote."""
    out = []
    for v in manifest["versions"]:
        c = v.get("commit") or v.get("added_in")
        if c:
            out.append(f"{v['id']} ({c}): " + git("log", "-1", "--format=%an, %ad: %B", "--date=short", c).strip())
    return "\n".join(out)


def versions_text(manifest):
    return "\n".join(f"- {v['id']}: {v.get('description', '')} ({v.get('commit') or v.get('file')})"
                     for v in manifest["versions"])


def config_lines(field, config_text):
    """Config lines naming this field or one of its parents (exact dotted path), so the LLM need not search."""
    parts = field.split(".")
    paths = {".".join(parts[:i]) for i in range(2, len(parts) + 1)}
    out, section = [], None
    for ln in config_text.splitlines():
        top = re.match(r"^([A-Za-z_]\w*):", ln)
        if top:
            section = top.group(1)  # hidden, exclude, overrides, ...
        if any(re.search(rf"(?<![\w.]){re.escape(p)}(?![\w.])", ln) for p in paths):
            out.append({"section": section, "line": ln.strip()})
    return out


def entries_of(diff, step=None, config_text=""):
    out = []
    for field, es in diff["fields"].items():
        for e in es:
            if step and not e["step"].endswith(f"-> {step}"):
                continue
            data = {k: e[k] for k in ("attributes", "before", "after") if k in e}
            lines = config_lines(field, config_text) if config_text else []
            out.append({"id": f"{field} | {e['step']}", "field": field, **{k: e[k] for k in (
                "step", "label", "by", "commit", "date", "change")}, **data,
                **({"config_lines": lines} if lines else {})})
    return out


def parse_reply(text):
    m = re.search(r"\[.*\]", text, re.S)  # tolerate code fences or a sentence around the array
    return json.loads(m.group(0)) if m else []


def quoted(ref, sources):
    """True if ref = {file, quote} and the quote is really in that source (whitespace and quote marks ignored)."""
    return isinstance(ref, dict) and ref.get("file") in sources and bool(ref.get("quote")) \
        and squash(ref["quote"]) in squash(sources[ref["file"]])


def help_text(entry):
    """The field's new description: text the user reads in the form, never a reason for the change."""
    if "after" in entry:
        return entry["after"].get("description") or ""
    return ((entry.get("attributes") or {}).get("description") or {}).get("to") or ""


def check(ann, sources, help_txt=""):
    """Drop any quote that is not in its source; a reason without a checked quote, or one copied from the
    field's own help text, becomes "not recorded"."""
    if ann.get("documented_in") is not None and not quoted(ann["documented_in"], sources):
        ann["dropped_documented_in"], ann["documented_in"] = ann["documented_in"], None
    ann.setdefault("documented_in", None)
    in_help = bool(help_txt) and ann.get("reason") not in (None, "", NOT_RECORDED) \
        and squash(ann["reason"]) in squash(help_txt)
    if in_help or not quoted(ann.get("reason_source"), sources):
        if ann.get("reason") not in (None, "", NOT_RECORDED):
            ann["dropped_reason"] = ann["reason"]  # kept for review, never used as a reason
        ann["reason"], ann["reason_source"] = NOT_RECORDED, None
    return ann


INFERRED_KEYS = ("inferred_reason", "evidence", "confidence")


def apply_reasons(done, entries, groups, sources):
    """Add the hand-written reasons of reasons_<version>.yaml (first matching group wins). Re-runnable: what an
    earlier run added (marked `reason_added_by`) is cleared first."""
    for ann in done.values():
        if ann.pop("reason_added_by", None):
            for k in INFERRED_KEYS:
                ann.pop(k, None)
            ann["reason"], ann["reason_source"] = NOT_RECORDED, None
    taken = set()
    for g in groups:
        hits = [e for e in entries if e["id"] in done and e["id"] not in taken
                and e["step"].split(" -> ")[1] in g["steps"]
                and (g["fields"] == "*" or e["field"] in g["fields"])
                and (not g.get("only") or set(e.get("attributes") or ["<added/removed>"]) <= set(g["only"]))]
        if g["fields"] != "*":  # a typo in a field path must not pass silently
            missing = set(g["fields"]) - {e["field"] for e in hits}
            assert not missing, f"{g['id']}: no entry for {sorted(missing)}"
        for e in hits:
            ann, rec = done[e["id"]], g.get("recorded")
            if rec:
                ann.update(reason=rec["reason"], reason_source={"file": rec["source"], "quote": rec["quote"]})
                ann.pop("dropped_reason", None)
                check(ann, sources)
                assert ann["reason"] == rec["reason"], f"{g['id']}: quote not found in {rec['source']}"
            else:
                inf = g["inferred"]
                ann.update(inferred_reason=inf["reason"], evidence=inf["evidence"], confidence=inf["confidence"])
            if g.get("decided_by"):
                ann["decided_by"] = g["decided_by"]
            ann["reason_added_by"] = g["id"]
            taken.add(e["id"])
    return taken


def make_llm():
    for line in (Path.home() / ".maven_config" / "ai_api_keys.txt").read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k.strip() and v.strip():
            os.environ.setdefault(k.strip(), v.strip())
    from langchain.chat_models import init_chat_model
    return init_chat_model(model=os.getenv("AI_MODEL"), base_url=os.getenv("AI_API_URL"),
                           api_key=os.getenv("AI_API_KEY"), temperature=0,
                           max_tokens=int(os.getenv("AI_MODEL_MAX_TOKENS", "8000")))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("diff")
    ap.add_argument("--sources", nargs="+", required=True)
    ap.add_argument("--manifest", default="provenance/versions_v2.0.yaml")
    ap.add_argument("-o", "--out", default="provenance/genesis_v2.0_provenance.json")
    ap.add_argument("--step", help="only the step that leads to this version id, e.g. v8_final")
    ap.add_argument("--batch", type=int, default=25)
    ap.add_argument("--dry-run", action="store_true", help="print the first prompt and stop")
    ap.add_argument("--reasons", help="hand-written reasons to add, e.g. provenance/reasons_v2.0.yaml")
    a = ap.parse_args()

    diff = json.loads(Path(a.diff).read_text(encoding="utf-8"))
    manifest = yaml.safe_load(Path(a.manifest).read_text(encoding="utf-8"))
    sources = {Path(s).name: read_source(s) for s in a.sources}
    sources["commit messages"] = commits_source(manifest)
    template = PROMPT.read_text(encoding="utf-8").split("\n---\n", 1)[1]
    head = (template.replace("{{VERSIONS}}", versions_text(manifest))
            .replace("{{SOURCES}}", "\n\n".join(f"### SOURCE: {n}\n{t}" for n, t in sources.items())))

    out_path = Path(a.out)
    done = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    config_text = next((t for n, t in sources.items() if n.startswith("config_")), "")
    entries = entries_of(diff, a.step, config_text)
    for e in entries:  # re-apply the checks to earlier output (no LLM call), so rule fixes reach old entries
        if e["id"] in done:
            check(done[e["id"]], sources, help_text(e))
    todo = [e for e in entries if e["id"] not in done]
    if done and not a.dry_run:
        out_path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(todo)} entries to annotate ({len(done)} already done), batches of {a.batch}")
    llm = None if a.dry_run or not todo else make_llm()
    for i in range(0, len(todo), a.batch):
        batch = todo[i:i + a.batch]
        prompt = head.replace("{{ENTRIES}}", json.dumps(batch, indent=1, ensure_ascii=False))
        if a.dry_run:
            print(prompt[:3000], "\n...\n", f"[{len(prompt):,} characters]")
            return
        reply = parse_reply(llm.invoke(prompt).content)
        by_id = {r.get("id"): r for r in reply if isinstance(r, dict)}
        for e in batch:
            if e["id"] in by_id:  # a missing id stays undone and is retried on the next run
                done[e["id"]] = check(by_id[e["id"]], sources, help_text(e))
        out_path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"  batch {i // a.batch + 1}: {sum(e['id'] in by_id for e in batch)}/{len(batch)} annotated")
    if a.reasons and not a.dry_run:
        groups = yaml.safe_load(Path(a.reasons).read_text(encoding="utf-8"))
        print(f"{len(apply_reasons(done, entries, groups, sources))} entries got a reason from {a.reasons}")
        out_path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    kept = sum(v["reason"] != NOT_RECORDED for v in done.values())
    documented = sum(v.get("documented_in") is not None for v in done.values())
    inferred = sum("inferred_reason" in v for v in done.values())
    print(f"wrote {out_path}: {len(done)} annotated, {documented} documented in a source, {kept} with a checked "
          f"reason, {inferred} with an inferred reason")


if __name__ == "__main__":
    main()
