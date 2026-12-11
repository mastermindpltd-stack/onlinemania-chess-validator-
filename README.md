# ONLINEMANIA Chess Validator

Mobile-friendly chess puzzle validator MVP. Current version checks FEN and legal SAN/UCI move replay using chess.js in the browser. It does not yet perform Stockfish best-move verification in the browser.

## Daily puzzle pack

The daily generator publishes **exactly four** puzzle categories. No extra categories are generated:

1. **Mate in 2 with Sacrifice** — a sacrifice is required to force mate in two.
2. **Brilliant Move, But Why?** — an unexpected tactical move (including underpromotion and related tactical motifs); the post asks viewers to explain why it works.
3. **Trick Mate / Pinned-Piece Twist** — a special mating pattern or a mate whose key detail is a pin.
4. **Find the Only Move / Zugzwang** — only-move, quiet-move, or zugzwang positions.

Candidate ranking favors Lichess popularity, logarithmic play count, an accessible rating band, and relevant tactical themes. Ranking is only a selection preference: every published puzzle must still pass legal replay and Stockfish 19 top-move / principal-variation checks. Duplicate puzzle IDs, positions, and solutions are excluded using the persistent ledger. Each daily pack contains four folders, one for each category.

The public challenge image and reel keep the answer hidden until the reveal. Private answer text is stored separately inside the ZIP; do not publish that file as a public challenge asset.

## GitHub Actions schedule

The daily workflow runs at 07:00 Asia/Kolkata and can also be started manually from the Actions tab. The ZIP filename is `ONLINEMANIA_DAILY_4_PUZZLES_YYYY-MM-DD.zip`, using the Asia/Kolkata calendar date. Before publishing, the workflow checks that the ZIP date matches the current India date, copies only that date-stamped ZIP to `downloads/`, writes `date`, `generated_at`, `file`, and `categories` into `downloads/latest.json`, and persists the duplicate ledger. The website enables download only when the manifest date equals today's Asia/Kolkata date and the latest generation run succeeded. If today's pack is missing, running, or failed, download links remain disabled; yesterday's ZIP is never presented as today's.

## GitHub Pages

Settings → Pages → Deploy from a branch → `main` → `/ (root)` → Save.
