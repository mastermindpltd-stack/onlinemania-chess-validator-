# ONLINEMANIA Chess Validator

Mobile-friendly chess puzzle validator MVP. Current version checks FEN and legal SAN/UCI move replay using chess.js in the browser. It does not yet perform Stockfish best-move verification in the browser.

## Daily puzzle pack

The daily generator produces **exactly three puzzles**: one MATE, one TACTICAL, and one ENDGAME. These are the three main categories; their **22 subsections** are nested inside them (6 Mate, 10 Tactical, 6 Endgame). Each daily pack selects one subsection from each main category, with independent fair rotation within each category. It does not select three subsections from a flat list.

Every selected puzzle must match its advertised subsection, pass legal solution replay, and pass the Stockfish top-move check before packaging. Puzzle IDs, positions, and solutions are excluded using the persistent duplicate ledger. A failed candidate is rejected; if a category has no passing candidate, generation stops without publishing a partial pack.

Each puzzle folder contains `puzzle_reel.mp4`, `hooked_cover.png`, `solution_image.png`, `animated_solution.mp4`, `caption.txt`, `answer.txt`, `posting_guidance.txt`, and `stockfish_verification.json`. The ZIP also includes `DAILY_MANIFEST.json`. Keep `answer.txt` and `stockfish_verification.json` private.

Keep the answer hidden for the first three hours; then publish the animated solution in Stories and the solution image with the answer in a pinned Reel comment.


## GitHub Actions schedule

The production schedule remains 07:00 Asia/Kolkata. The isolated feature branch also runs the daily-pack workflow on relevant code changes and supports manual dispatch for QA. The ZIP filename is `ONLINEMANIA_DAILY_YYYYMMDD.zip`, using the Asia/Kolkata calendar date. Before publishing, the workflow checks that the ZIP date matches the current India date, copies only that date-stamped ZIP to `downloads/`, writes `date`, `generated_at`, `file`, and `categories` into `downloads/latest.json`, and persists the duplicate ledger. The website enables download only when the manifest date equals today's Asia/Kolkata date and the latest generation run succeeded. If today's pack is missing, running, or failed, download links remain disabled; yesterday's ZIP is never presented as today's.

## GitHub Pages

Settings → Pages → Deploy from a branch → `main` → `/ (root)` → Save.
