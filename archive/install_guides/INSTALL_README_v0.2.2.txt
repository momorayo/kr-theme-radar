P3 Intelligence Core v0.2.2 - DART Event Classification Patch

Purpose
- Recognize DART report dates in YYYYMMDD format as KST date-only values.
- Detect a conservative set of material DART report-title event classes, including treasury-stock trust agreement execution/termination/result reports.
- Preserve neutral/unassessed direction. This patch does not infer positive/negative price impact.
- Keep existing related-document retrieval and DB persistence behavior unchanged.

Install
1. Stop the P3 server.
2. Extract this ZIP into the KR Theme Radar project root and merge folders.
3. Overwrite only:
   project3/scripts/p3_intelligence/integration.py
   project3/tests/test_intelligence_integration.py (optional; test file only)
4. Do not replace project3/scripts/server.py, storage.py, requirements.txt, database, .env, API keys, or cache.
5. Restart P3 with the existing run_project3.bat.
6. Re-collect the relevant theme (e.g. code 250) so stored articles receive the updated intelligence analysis.
7. Check /api/theme?code=250 for the article's analysis.intelligence_event.

Expected sample behavior
For a DART article with:
- source_type: dart
- title: 신탁계약해지결과보고서
- published_at: 20261209
The event candidate should be classified as event_type=capital, with published_at normalized to 2026-12-09T00:00:00+09:00 and direction_status=UNASSESSED.

Important limitations
- This is a title-based event-type candidate, not a legal or financial interpretation of the complete filing.
- A trust-agreement termination/result report does not by itself establish whether shares were actually repurchased, disposed of, or canceled, nor the economic impact.
- Direction, confidence calibration, surprise, expected return, and exchange-session alignment remain unassessed.
- Unrecognized DART titles remain null rather than being forced into an event class.
