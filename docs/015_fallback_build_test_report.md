# Fallback Build Test Report

## Scope
This report captures the current regression coverage for the website build fallback path when OpenAI credentials are unavailable and the system must generate a static HTML fallback site.

## Covered tests
- API-level build regression tests for the fallback path
- Theme/classification matrix coverage for website generation fallback
- Artifact verification by checking the generated staging HTML file on disk

## Current status
The fallback build regression suite is now passing across the classification matrix.

### Verification evidence
The following command was run successfully:

```bash
pytest -q tests/test_api_build_fallback.py
```

Result summary:
- 589 tests collected
- Full API fallback matrix passed through the classification sweep
- All classifications were verified with the dedicated sweep command

## Notes
- The API route now normalizes web/social search results into plain text before appending them to the build prompt context.
- The regression test waits for the background build to complete before asserting that the generated HTML artifact exists.
