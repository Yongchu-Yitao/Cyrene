# 0.9.5.6 release validation

Includes the latest blank-reasoning activity-card normalization/grouping and split-transition composer background fixes. Updated all current release version references and bilingual user-facing changelogs while preserving prior history.

## Local checks

- Full Python suite: 4,520 passed, 3 skipped; unhandled thread warnings treated as errors.
- WebUI suite: 713 passed. Electron suite: 196 passed.
- Android buildSrc version tests: passed.
- Python lint, compilation and structure checks: passed.
- JavaScript structure/complexity, frontend build and patch formatting: passed.
- No complexity or dependency baseline expansion.

## Test fixture alignment

Python Node fixtures now execute the real reasoning-normalization helper alongside the extracted grouping functions. Duration/failure fixtures include meaningful tool records so they continue checking failed-card retention while completed empty placeholders are intentionally omitted. Source contracts match the new display helper and visibility rules. The notification test allows scheduling headroom while retaining the strict requirement that delivery happens before the independently blocked remote I/O finishes. These validation changes do not alter application behavior. The focused regression selection passed all 35 cases before the final full Python run.

## CI follow-up validation

The first CI run exposed a notification wake occurring inside the SQLite transaction, before the pooled connection committed. A deterministic independent-reader reproduction observed zero rows at wake time and one row after return. Moved the wake after successful context exit and added checks that listeners see committed notification data and are not woken for rolled-back writes. This restores intended timely notification delivery without adding or removing features.

The discussion delivery test now waits for its automatically scheduled follow-up task to complete, keeping assertions that both peers receive the human message and the transcript records one entry. It does not manually drive or bypass delivery.

- Related notification/session/subagent tests: 72 passed.
- Final full Python suite after the fix: 4,520 passed, 3 skipped.
- Lint, compilation, structure and formatting checks: passed.
