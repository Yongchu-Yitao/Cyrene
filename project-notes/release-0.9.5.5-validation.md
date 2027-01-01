# 0.9.5.5 release validation

Includes the latest completed plugin UI review: scaffold mount selection and settings pages, live widget settings, multi-topic authoring guidance, module validation, content-versioned hot reload, runtime diagnostics, stale error/load cleanup, and message-menu stacking fixes. Preserve existing and newly added feature behavior during release preparation.

## Local checks

- Full Python suite: 4,518 passed, 3 skipped; unhandled thread warnings treated as errors.
- WebUI suite: 710 passed. Electron suite: 196 passed.
- Android buildSrc version tests: passed.
- Python lint, compilation and structure checks: passed.
- JavaScript structure/complexity, generated frontend build and patch formatting: passed.
- No complexity or dependency baseline expansion; no application behavior changed for validation.

## Requested republication

The user requested inclusion of a new context-detail spacing fix while the initial release was still building. Cancelled the old workflow and temporarily drafted that incomplete release. The additional change gives collapsible detail contents horizontal breathing room without changing behavior. Full local validation and CI will run again before moving the version tag and replacing all platform packages.

### Republication local validation

- Full Python suite after the additional style fix: 4,518 passed, 3 skipped.
- WebUI: 710 passed; Electron: 196 passed; Android buildSrc version tests: passed.
- Lint, compilation, Python/JavaScript structure, build and formatting checks: passed.
