# ONLINEMANIA Animated Puzzle Reel — V1

## Isolation / non-regression
- This is a new, separate production path.
- Do not modify `.github/workflows/daily-puzzles.yml`, `scripts/generate_daily.py`, Famous Game, or Mixed Trap workflows/scripts.
- New workflow must be manual-dispatch first; do not add a daily schedule until the sample is approved.
- Publish no files to the existing daily-puzzle download path.

## Visual reference
Match the supplied chess-explainer Reel:
- 9:16 vertical video, dark forest-green canvas.
- Large, complete 8x8 board centered, muted sage-green and warm cream squares.
- Clean white chess pieces, visible coordinates where they remain legible.
- Short step heading above the board, warm yellow emphasis for key words.
- Small numbered step badge near the board.
- Thin mint/yellow move arrows, highlighted squares, and highlighted zones.
- Short subtitle / coach narration line below the board.
- Animate legal piece movement smoothly; captured pieces disappear only after the capture move lands.
- End with a clear checkmate / solution reveal and a concise CTA.
- The visual language is an explainer, not the existing Famous Game or Mixed Trap style.

## Pipeline
1. Select a fresh candidate from the official Lichess puzzle database, using a separate ledger.
2. Rebuild the exact puzzle FEN and solution line with python-chess.
3. Verify using the repository's pinned Stockfish.js 19.0.1 single-threaded WASM engine.
4. Fail closed unless the first move matches the engine best move, every move is legal, the full line is engine-consistent, and mate claims actually end in checkmate.
5. Require a uniqueness / best-move margin check appropriate to the puzzle type. Record depth, engine version, best move, PV, and verification timestamp.
6. Generate public challenge segment without revealing the solution; generate private reveal segment / answer key separately.
7. Render the animated explainer with board state, move arrows, step number, captions, and sound cues.
8. QA dimensions (1080x1920), frame rate, audio, board visibility, move legality, duration, ZIP integrity, and public/private separation.
9. Upload preview artifact only. Do not publish automatically in V1.

## Deliverables
- Preview MP4
- Public challenge image/video without answer
- Private solution JSON and reveal render, kept out of public challenge artifact
- Manifest with FEN, source puzzle ID, themes, rating, engine version, depth, best move, PV, and validation results
- QA report and contact sheet

## Acceptance gates
- Existing production workflows and files unchanged.
- Every displayed move is legal and matches the verified solution.
- Board remains full-frame and readable on mobile.
- No solution leaks into the public challenge segment.
- Sample preview must be visually approved before enabling schedule or publication.

## Clean visual / minimalism rules (mandatory)
- Keep the frame calm, premium, and uncluttered. Every element must help solve, understand, or follow the puzzle.
- The chessboard is the hero: one large, complete, centered 8x8 board with generous clear space around it.
- Use only one short headline at a time and one concise explanation line at a time.
- Show only the current move arrow/highlight; remove old arrows and highlights when the next move begins.
- No decorative badges, floating icons, emoji, stickers, unnecessary borders, card stacks, fake UI, gradients behind the board, or visual filler.
- No persistent move list, statistics, ratings, hashtags, or extra labels on the video.
- Coordinates should be subtle and shown only if they remain legible without shrinking the board.
- Use one consistent typeface family, restrained weights, and a maximum of two text sizes per scene.
- Keep captions short, with enough contrast and safe margins. Never cover squares or pieces.
- Use sound only when it reinforces a move, capture, check, or checkmate. No loud or repetitive effects.
- Transitions must be simple and smooth; no zoom shake, flashy particle effects, or distracting camera movement.
- CTA appears once at the end, small and clear.
- If an element does not improve puzzle comprehension or viewer retention, omit it.

