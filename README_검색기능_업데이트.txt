KR Theme Radar - Search UX Update
Date: 2026-12-09

Included patch files (extract into the existing kr-theme-radar project root):
- project1/web/index.html
- project2/web/performance.html
- project3/web/index.html
- project3/scripts/storage.py

Changes:
1) Search results update only after clicking the Search button or pressing Enter.
2) P1 theme search and P2/P3 theme search also match constituent company names and stock codes.
3) P1's selected-theme constituent search also uses explicit Search/Enter submission.
4) P3 /api/themes now includes each theme's constituent stock code/name list for local client-side company lookup.

Install:
1) Stop P1, P2, and P3 server windows (Ctrl+C).
2) Back up the four matching files listed above.
3) Extract this ZIP into the existing kr-theme-radar root and allow these four files to be replaced.
4) Do NOT replace .env, .gitignore, data/, API credentials, or BAT launchers.
5) Restart P1, P2, P3. For P3, click "P1 데이터 동기화" once if the member snapshot is stale.

Search behavior:
- Typing does not change results.
- Search button or Enter applies the current text.
- Empty search followed by Search/Enter restores all themes.
- Company search returns every theme that contains that company.

Safety:
This is a four-file patch, not a complete project replacement. Existing databases, CSV data, API keys, and launchers are not included.
