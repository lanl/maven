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


if __name__ == "__main__":
    test_diff_kinds()
    test_chain_on_real_versions()
    test_handoff_equals_generator_output()
    print("ok")
