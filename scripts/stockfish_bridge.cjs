const stockfish = require("stockfish");
const readline = require("node:readline");

// Stockfish.js 19 full-strength, single-threaded WASM build.
// UCI is proxied over stdin/stdout for python-chess.
const engine = stockfish("single", line => {
  process.stdout.write(String(line) + "\n");
});
const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", line => {
  try { engine.processCommand(line); }
  catch (error) { process.stderr.write(String(error) + "\n"); }
});
input.on("close", () => {
  try { engine.terminate(); } catch (_) {}
});
