import { Chess } from "https://cdn.jsdelivr.net/npm/chess.js@1.4.0/+esm";

const $ = (id) => document.getElementById(id);
const boardEl=$("board"), stateEl=$("engineState"), statusEl=$("statusText");
const glyph={wk:"♔",wq:"♕",wr:"♖",wb:"♗",wn:"♘",wp:"♙",bk:"♚",bq:"♛",br:"♜",bb:"♝",bn:"♞",bp:"♟"};
let chess=null, moves=[], cursor=0, timer=null, title="Puzzle solution";

function setState(kind,text){stateEl.className="state "+kind;stateEl.textContent=text;}
function setProof(legal,engine,line){$("legalCheck").textContent="Legal move replay: "+legal;$("engineCheck").textContent="Stockfish best move: "+engine;$("lineCheck").textContent="Solution line: "+line;}
function render(lastMove=null){
 const matrix=chess.board(); boardEl.innerHTML="";
 matrix.forEach((row,r)=>row.forEach((p,c)=>{
  const sq=document.createElement("div");sq.className="sq "+((r+c)%2===0?"light":"dark");
  const file="abcdefgh"[c],rank=8-r;sq.dataset.square=file+rank;
  if(lastMove&&(sq.dataset.square===lastMove.from||sq.dataset.square===lastMove.to))sq.classList.add("last");
  if(p){const span=document.createElement("span");span.className="piece";span.textContent=glyph[p.color+p.type];sq.append(span);}
  boardEl.append(sq);
 }));
 $("moveCounter").textContent=cursor+" / "+moves.length;
 $("moveText").textContent=cursor?moves[cursor-1].san+"  ("+moves[cursor-1].uci+")":"Starting position";
 $("prev").disabled=cursor===0;$("next").disabled=cursor>=moves.length;$("play").disabled=!moves.length;
}
function loadVerified(data){
 stop();
 if(!data||data.schema!=="onlinemania.solution.v1"||data.stockfish?.verified!==true||!data.stockfish?.engine||!data.stockfish?.bestMove||!Array.isArray(data.moves)||!data.moves.length)throw Error("Missing Stockfish verification proof or move sequence.");
 const replay=new Chess(data.fen);
 const validated=[];
 for(const item of data.moves){
  if(!item.uci||!/^([a-h][1-8]){2}[qrbn]?$/.test(item.uci))throw Error("Invalid UCI move in solution line.");
  const from=item.uci.slice(0,2),to=item.uci.slice(2,4),promotion=item.uci[4];
  const result=replay.move({from,to,...(promotion?{promotion}:{})});
  if(!result)throw Error("Illegal move rejected: "+item.uci);
  if(item.san&&item.san!==result.san)throw Error("SAN does not match replayed move: "+item.uci);
  validated.push({uci:item.uci,san:result.san,from,to});
 }
 if(data.stockfish.bestMove!==validated[0].uci)throw Error("First move does not match Stockfish best move.");
 chess=new Chess(data.fen);moves=validated;cursor=0;title=data.title||"Puzzle solution";
 $("puzzleTitle").textContent=title;setProof("PASS","PASS · "+data.stockfish.engine,"PASS · "+moves.length+" legal moves");
 setState("ok","STOCKFISH VERIFIED");statusEl.textContent="Verification proof accepted. Play the exact legal move sequence below.";
 render();
}
function step(){
 if(cursor>=moves.length){stop();statusEl.textContent="Solution complete.";return;}
 const m=moves[cursor];const result=chess.move({from:m.from,to:m.to,...(m.uci[4]?{promotion:m.uci[4]}:{})});
 if(!result){stop();setState("bad","PLAYBACK STOPPED");statusEl.textContent="Move replay failed; animation halted.";return;}
 cursor++;render(m);
 if(chess.isCheckmate())statusEl.textContent="Checkmate — verified solution complete.";
 else if(chess.isCheck())statusEl.textContent="Check — next move follows.";
}
function stop(){if(timer){clearInterval(timer);timer=null;}$("play").textContent="▶ Play solution";}
$("prev").addEventListener("click",()=>{if(!chess||!cursor)return;const target=cursor-1;chess.reset();chess.load(moves.startFen||chess.fen());cursor=target;for(let i=0;i<target;i++){const m=moves[i];chess.move({from:m.from,to:m.to,...(m.uci[4]?{promotion:m.uci[4]}:{})});}render();});
$("next").addEventListener("click",()=>{stop();if(cursor<moves.length)step();});
$("play").addEventListener("click",()=>{if(timer){stop();return;}if(cursor>=moves.length){chess=new Chess(moves.startFen||initialFen);cursor=0;render();} $("play").textContent="Ⅱ Pause";timer=setInterval(step,1050);});
$("jsonInput").addEventListener("change",async e=>{const file=e.target.files?.[0];if(!file)return;try{loadVerified(JSON.parse(await file.text()));}catch(err){stop();setState("bad","VERIFICATION REJECTED");statusEl.textContent=err.message;setProof("FAIL","FAIL","NOT PLAYED");}});
const initialFen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
setState("waiting","WAITING FOR VERIFIED DATA");render();
