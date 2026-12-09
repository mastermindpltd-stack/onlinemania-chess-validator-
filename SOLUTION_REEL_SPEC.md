# ONLINEMANIA Stockfish-Verified Solution Reel

## Current branch
`feature/stockfish-solution-reel`

## What this prototype does
- Provides a dedicated mobile-friendly solution-reel studio page.
- Accepts a JSON solution package only when it contains an explicit successful Stockfish verification record.
- Replays every UCI move through chess.js before enabling playback.
- Checks SAN consistency and requires the first move to match the Stockfish best move.
- Animates each piece by rendering the board after each legal move; captures are removed by the chess rules engine.
- Stops playback on any invalid move or failed replay.

## JSON contract
```json
{
  "schema": "onlinemania.solution.v1",
  "title": "Puzzle solution",
  "fen": "FEN position before the puzzle",
  "stockfish": {
    "verified": true,
    "engine": "Stockfish 19",
    "bestMove": "g7g8"
  },
  "moves": [
    { "uci": "g7g8", "san": "Qh8#" }
  ]
}
```

The values above are an illustrative schema only, not a verified puzzle.

## Important verification boundary
The browser player validates the proof fields and independently checks legal move replay. It does **not** run Stockfish itself and must not be treated as the source of engine verification. The daily puzzle-generation workflow must produce the `stockfish.verified`, engine version, best move, and complete move line only after a successful Stockfish 19 analysis. The workflow integration and automated tests are the next implementation step. Never set `verified: true` manually or publish the private answer JSON alongside the public challenge.

## Open the prototype
GitHub Pages: `/solution-reel.html` after this branch is merged/deployed.
