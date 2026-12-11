# ONLINEMANIA Chess Validator

Mobile-friendly chess puzzle validator MVP. Current version checks FEN and legal SAN/UCI move replay using chess.js in the browser. It does not yet perform Stockfish best-move verification in the browser.

## Daily puzzle pack

The GitHub Actions workflow builds six daily puzzle categories from the official Lichess open puzzle database:

1. Checkmate Challenge (Mate in 1/2/3)
2. Fork & Double Attack
3. Pin & Skewer
4. Brilliant Sacrifice & Attack
5. Endgame Technique, Quiet Move & Zugzwang
6. Trick Mate & Special Mates

Candidate ranking favors Lichess popularity, logarithmic play count, an accessible rating band, and relevant tactical themes. Ranking is only a selection preference: every published puzzle must still pass legal replay and Stockfish 19 top-move / principal-variation checks. Duplicate puzzle IDs, positions, and solutions are excluded using the persistent ledger.

The public challenge image and reel keep the answer hidden until the reveal. Private answer text is stored separately inside the ZIP; do not publish that file as a public challenge asset.

## GitHub Actions schedule

The daily workflow runs at 07:00 Asia/Kolkata and can also be started manually from the Actions tab. It publishes the date-stamped ZIP, updates `downloads/latest.json`, and persists the duplicate ledger.

## GitHub Pages

Settings → Pages → Deploy from a branch → `main` → `/ (root)` → Save.
