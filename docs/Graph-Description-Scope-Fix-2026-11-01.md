# Internal scope IDs in graph descriptions

The summary prompt requires a full entity/relation name, but the merge caller
passed storage identifiers such as `project:<32 lowercase hex digits>:洞窟`.
That caused the LLM to include the internal identifier in generated descriptions.

The shared summary entry now removes that exact prefix format from names and
input descriptions, deduplicates identical cleaned descriptions, and cleans
summary output. Storage keys and relation endpoints remain unchanged.
The shared frontend graph-description formatter also hides prefixes in legacy
descriptions without rewriting stored data.

Files: [summary pipeline](../lightrag/operate.py),
[frontend formatter](../lightrag_webui/src/utils/graphDescription.ts),
[regression tests](../tests/test_summary_display_names.py).

Restart the backend and hard-refresh the browser to use the updated pipeline and
rebuilt frontend. Existing descriptions in graph/vector stores are not migrated;
they are cleaned when displayed or subsequently passed through a merge.

Validation: 234 backend tests passed (30 skipped), 19 frontend tests passed,
targeted frontend ESLint and new-test Ruff checks passed, production build passed,
and read-only code review found no blocking issues. Existing Ruff findings in the
large pipeline module remain outside this change. Browser visual QA and a live
model call were not performed for this fix; model behavior is covered by a mock.
