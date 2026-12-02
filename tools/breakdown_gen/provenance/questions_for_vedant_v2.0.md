# Open reasons for the v2.0 breakdown changes: CLOSED (2026-12-02)

61 of Vedant's changes had no reason in any source after the LLM run. Four questions were asked on
2026-12-01 and answered on 2026-12-02 (`vedant_answers_2026-12-02.md`); those answers are now recorded
reasons. The rest are inferred reasons with evidence and confidence. Both are in `reasons_v2.0.yaml` and
applied to `genesis_v2.0_provenance.json` with `annotate_provenance.py --reasons`.

| Question | Answer | Recorded for |
|---|---|---|
| 1. Seven list blocks made single entries | Yes: same reason for all seven; MAVEN only creates the first version | 7 entries (`lists_single_entry`) |
| 2. "Required if you add ..." removed | Yes (to a question offering both: too long or confusing, and MAVEN cannot enforce it) | 10 entries (`required_prefix_removed`) |
| 3. software / ai_models length 2 | Lengths depend on the field; rarely 3 software tools or AI models | 2 entries (`list_length_2`) |
| 4. `reusability.integrity` back, hidden, No | Martha Dix asked for it; MAVEN computes no checksums until Tier 2 extraction is integrated | 5 entries (`integrity_back_hidden`, decided by Martha Dix) |

Inferred (high confidence): version strings, `creation_method = Hybrid`, `created_by` / URSA / change_log
summary, `object_type = Dataset`, `osti_elink2_metadata_compliant = Unknown`, and 26 editorial description
edits (37 entries).
