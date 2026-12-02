"""Checks for build_provenance_diff.py.
Run: python -m pytest test_provenance.py   (or: python test_provenance.py)"""
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from build_provenance_diff import build, diff, flatten, git  # noqa: E402

MANIFEST = HERE / "provenance" / "versions_v2.0.yaml"


def test_diff_kinds():
    a = {"x": {"value": 1, "visible": True}, "gone": {"value": 0}}
    b = {"x": {"value": 2, "visible": True}, "new": {"value": 3}}
    d = diff(a, b)
    assert d["x"] == {"change": "modified", "attributes": {"value": {"from": 1, "to": 2}}}
    assert d["new"]["change"] == "added" and d["gone"]["change"] == "removed"
    assert diff(a, a) == {}
    assert diff(a, a, converted=True)["x"]["change"] == "converted"  # template -> breakdown keeps every field


def test_chain_on_real_versions():
    r = build(MANIFEST)
    by_step = {}
    for p, entries in r["fields"].items():
        for e in entries:
            by_step.setdefault(e["step"], set()).add(p)
    for s in r["steps"]:  # every counted change is in the per-field log
        assert s["fields_changed"] == len(by_step.get(s["step"], ())), s["step"]
    integrity = {p for p in by_step["v7_vedant_descriptions_1127 -> v8_final"]}
    assert integrity == {"reusability.integrity"} | {f"reusability.integrity.{k}" for k in
                                                     ("checksum_available", "checksum_type", "checksum_value",
                                                      "fixity_policy")}
    typo = r["fields"]["discoverability.contact"][0]["attributes"]["comment"]
    assert "Perfer" in typo["from"] and "Prefer" in typo["to"]  # Vedant's template fix


def test_handoff_equals_generator_output():
    gen = git("show", "86cb0b6:tools/breakdown_gen/genesis_dc_v2.0_breakdown.generated.yaml")
    handoff = git("show", "fe84c6f:maven/metadata_template/genesis_dc_v2.0_breakdown.yaml")
    assert flatten(gen) == flatten(handoff)


def test_reason_needs_a_real_quote():
    from annotate_provenance import check, parse_reply
    src = {"config_v2.0.yaml": "- reusability.integrity   # 2026-11-27 (Vedant, 1477764): added back,  hidden"}
    good = {"reason": "Vedant added it back hidden.",
            "reason_source": {"file": "config_v2.0.yaml", "quote": "(Vedant, 1477764): added back, hidden"}}
    assert check(dict(good), src)["reason"] == good["reason"]  # whitespace differences are fine
    made_up = {**good, "reason_source": {"file": "config_v2.0.yaml", "quote": "Genesis requires a checksum"}}
    r = check(made_up, src)
    assert r["reason"] == "not recorded" and r["reason_source"] is None and r["dropped_reason"]
    wrong_file = {**good, "reason_source": {"file": "other.md", "quote": "added back"}}
    assert check(wrong_file, src)["reason"] == "not recorded"
    doc = check({"documented_in": {"file": "config_v2.0.yaml", "quote": "added back, hidden"},
                 "reason": "not recorded", "reason_source": None}, src)
    assert doc["documented_in"]["quote"] == "added back, hidden" and doc["reason"] == "not recorded"
    fake_doc = check({"documented_in": {"file": "config_v2.0.yaml", "quote": "removed for GDPR"}}, src)
    assert fake_doc["documented_in"] is None and fake_doc["dropped_documented_in"]
    assert parse_reply('Here it is:\n```json\n[{"id": "a"}]\n```') == [{"id": "a"}]
    help_copy = {"reason": "for clarity", "reason_source": {"file": "config_v2.0.yaml", "quote": "added back"}}
    r = check(help_copy, src, "Include a person and a group, for clarity.")  # the field's help text is no reason
    assert r["reason"] == "not recorded" and r["dropped_reason"] == "for clarity"


def test_config_lines_match_exact_paths_with_section():
    from annotate_provenance import config_lines
    cfg = "hidden:\n  - a.b          # (Vedant) hidden\n  - a.bc\noverrides:\n  a.b.c: {value: X}\n"
    got = config_lines("a.b.c", cfg)
    assert got == [{"section": "hidden", "line": "- a.b          # (Vedant) hidden"},
                   {"section": "overrides", "line": "a.b.c: {value: X}"}]  # a.bc is another field


def test_apply_reasons_recorded_inferred_and_rerun():
    from annotate_provenance import apply_reasons
    src = {"answers.md": "A1 (Vedant): Yes"}
    entries = [{"id": "a | x -> v1", "field": "a", "step": "x -> v1", "attributes": {"value": {}}},
               {"id": "b | x -> v1", "field": "b", "step": "x -> v1", "attributes": {"description": {}}}]
    groups = [{"id": "g1", "steps": ["v1"], "fields": ["a"],
               "recorded": {"reason": "R", "source": "answers.md", "quote": "A1 (Vedant): Yes"}},
              {"id": "g2", "steps": ["v1"], "fields": "*", "only": ["description"],
               "inferred": {"reason": "I", "evidence": "E", "confidence": "high"}}]
    done = {e["id"]: {"reason": "not recorded", "reason_source": None, "documented_in": None} for e in entries}
    for _ in range(2):  # running twice gives the same result
        assert apply_reasons(done, entries, groups, src) == {"a | x -> v1", "b | x -> v1"}
    assert done["a | x -> v1"]["reason"] == "R" and "inferred_reason" not in done["a | x -> v1"]
    assert done["b | x -> v1"]["reason"] == "not recorded" and done["b | x -> v1"]["confidence"] == "high"
    bad = [{**groups[0], "fields": ["typo"]}]
    try:
        apply_reasons(done, entries, bad, src)
        assert False, "a field path with no entry must fail"
    except AssertionError as err:
        assert "typo" in str(err)


def test_provenance_covers_the_diff():
    import json
    from annotate_provenance import entries_of
    prov = HERE / "provenance" / "genesis_v2.0_provenance.json"
    diff = json.loads((HERE / "provenance" / "genesis_v2.0_diff.json").read_text(encoding="utf-8"))
    ids = {e["id"] for e in entries_of(diff)}
    done = json.loads(prov.read_text(encoding="utf-8"))
    assert ids == set(done), (sorted(ids - set(done))[:5], sorted(set(done) - ids)[:5])
    assert all(v.get("description") for v in done.values())


if __name__ == "__main__":
    test_provenance_covers_the_diff()
    test_apply_reasons_recorded_inferred_and_rerun()
    test_config_lines_match_exact_paths_with_section()
    test_diff_kinds()
    test_chain_on_real_versions()
    test_handoff_equals_generator_output()
    test_reason_needs_a_real_quote()
    print("ok")
