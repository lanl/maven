# Open reasons for the v2.0 breakdown changes

61 of Vedant's changes have no reason in any source (`"reason": "not recorded"` in
`genesis_v2.0_provenance.json`). Most can be inferred from the template, config and code; those will be
added as inferred reasons, kept apart from recorded ones. The four below could not be inferred and were
asked on 2026-12-01 (status: waiting for an answer).

1. **List blocks made single entries** (Vedant's template edit): `change_log`, `created_by`, `contact`,
   `identification.additional_ids`, `access.intended_repositories`, `intended_repositories.data_services`,
   `provenance.source_data`. Why one entry instead of a list; the same reason for all seven?
2. **"Required if you add ..." removed** (11-27) from the sub-field descriptions of
   `additional_contacts.person`, `facilities.name`, `related_resources.software`,
   `related_resources.ai_models` and `rights_release_records.agreement_type`. Too long or confusing, or
   because MAVEN cannot enforce "required once an entry is added"?
3. **`related_resources.software` and `ai_models`**: list length 3 -> 2. Why 2?
4. **`reusability.integrity`**: on the list of fields to drop, then added back hidden (11-27) with
   `checksum_available = No` in every datacard. Why back, and is "No" because MAVEN computes no checksums?

Inferred with high confidence (to be recorded as inferred, with evidence): version fields back to the string
`"1.0.0"` (semantic versioning, as in the template); `creation_method = Hybrid` (AI fills, a person
reviews); `created_by` pre-filled with URSA and `change_log.summary = "Initial datacard creation"` (MAVEN's
agent writes the first version); `object_type = Dataset` (MAVEN describes datasets only);
`osti_elink2_metadata_compliant = Unknown` ("Ask genesis all team if needed"); about 30 description
rewordings on 11-12 and 11-27 (editorial, commit "minor edits to breakdown v2.0 descriptions").
