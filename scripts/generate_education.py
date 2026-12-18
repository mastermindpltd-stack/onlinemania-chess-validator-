#!/usr/bin/env python3
"""Independent ONLINEMANIA educational Reel pack generator.

This pipeline never reads or writes the daily-puzzle ledger or downloads folder.
It creates one sequential A-Z lesson and one non-repeating random lesson.
"""
from __future__ import annotations
import argparse, json, random, subprocess, zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "education"
LEDGER = DATA / "used_lessons.json"
OUT = ROOT / "education_output"
W, H = 1080, 1920
BG = (16, 28, 52)
PALETTE = [(255, 197, 66), (255, 111, 97), (82, 194, 170), (119, 153, 255), (204, 133, 255)]

ALPHABET = [
("A","Attack","An attack happens when a piece threatens to capture an enemy piece.","Look for what your pieces are attacking.","Which enemy piece is attacked?"),
("B","Bishop","The bishop moves diagonally any number of empty squares.","A bishop stays on the same colour squares for the whole game.","Can your bishop reach the opposite corner?"),
("C","Check","Check means the king is under attack and must be made safe immediately.","You can answer check by moving the king, blocking, or capturing the attacker.","Is your king in check?"),
("D","Double Attack","A double attack creates two threats at the same time.","One move can threaten two valuable targets.","Can you spot both threats?"),
("E","En Passant","En passant is a special pawn capture available immediately after an enemy pawn advances two squares past your pawn.","The capture must be played on the very next move.","Which pawn can capture en passant?"),
("F","Fork","A fork is one move that attacks two or more pieces.","Knights are especially good at forks.","Which two pieces are attacked?"),
("G","Gambit","A gambit offers material, often a pawn, to gain activity or development.","Do not accept a pawn without checking the threats.","What does the gambit offer?"),
("H","Hanging Piece","A hanging piece is undefended and can often be captured safely.","Before moving, check which of your pieces are undefended.","Which piece is hanging?"),
("I","Initiative","The initiative means making threats that force your opponent to respond.","Active moves can keep your opponent on the defensive.","Who is making the threats?"),
("J","J'adoube","J'adoube means 'I adjust' and is said before adjusting a piece without making a move.","Say it before touching a piece only to centre it.","What should you say before adjusting a piece?"),
("K","King Safety","King safety means keeping your king protected from checks and attacks.","Castle when it is safe and avoid opening lines near your king.","Is your king protected?"),
("L","Luft","Luft is an escape square created for your king, often by moving a pawn near it.","A little breathing room can prevent a back-rank mate.","Does your king have an escape square?"),
("M","Pin","A pin is an attack where moving the pinned piece would expose a more valuable piece or the king.","Check whether the pinned piece is absolutely or relatively pinned.","What is behind the pinned piece?"),
("N","Knight","The knight moves in an L-shape: two squares one way and one square sideways.","Knights can jump over other pieces.","Can the knight jump to its target square?"),
("O","Outpost","An outpost is a strong square, often for a knight, that enemy pawns cannot easily chase away.","Place a piece on a protected square in enemy territory.","Can an enemy pawn chase your outpost?"),
("P","Promotion","A pawn promotes when it reaches the last rank and becomes a queen, rook, bishop, or knight.","A queen is common, but underpromotion can be useful.","Which piece would you promote to?"),
("Q","Queen","The queen moves along ranks, files, and diagonals.","The queen is powerful; develop your minor pieces before bringing it out too early.","How many directions can the queen move?"),
("R","Rook","The rook moves horizontally and vertically along clear ranks and files.","Rooks become powerful on open files.","Which file is open for your rook?"),
("S","Skewer","A skewer attacks a valuable piece first; when it moves, a piece behind it can be won.","Look for aligned pieces on the same line.","What is behind the first target?"),
("T","Tempo","A tempo is a unit of time in chess, often gained by making a useful move with a threat.","Develop pieces while making your opponent respond.","Can your move gain a tempo?"),
("U","Underpromotion","Underpromotion means promoting a pawn to a rook, bishop, or knight instead of a queen.","A knight promotion can give a special check or avoid stalemate.","Could a knight promotion be stronger?"),
("V","Vulnerable Back Rank","A weak back rank can allow a rook or queen to deliver checkmate.","Give your king luft and watch for back-rank threats.","Does the king have an escape square?"),
("W","Weak Square","A weak square is difficult to defend with pawns and can become a target.","Occupy weak squares with a well-supported piece.","Which square cannot be protected by a pawn?"),
("X","X-Ray Attack","An x-ray is a line attack through a piece toward a target behind it.","Check what is aligned behind the first blocker.","What target lies behind the blocker?"),
("Y","Your Opponent’s Threat","Before choosing a move, identify the threat your opponent is creating and what they may do next.","Ask: what changed after their last move, and what are they attacking?","What is your opponent threatening right now?"),
("Z","Zugzwang","Zugzwang is a position where any legal move worsens the player's position.","In some endgames, waiting moves can be decisive.","Would passing the move be better?")
]

RANDOM_LESSONS = [
("lesson_open_file","Open File","An open file has no pawns on it.","Use rooks to control open files and invade the seventh rank.","Which rook can claim the open file?","Strategy"),
("lesson_development","Piece Development","Develop knights and bishops toward useful squares early.","Try to develop a new piece before moving the same piece again.","Which undeveloped piece can you improve?","Opening"),
("lesson_castling","Castling","Castling moves the king two squares toward a rook and brings the rook beside it.","You cannot castle out of, through, or into check.","Is castling legal in this position?","Rules"),
("lesson_discovered_attack","Discovered Attack","A discovered attack happens when one piece moves and reveals an attack from a piece behind it.","The moving piece can create a second threat too.","What line opens after the piece moves?","Tactics"),
("lesson_deflection","Deflection","Deflection lures a defender away from an important duty.","Find the piece defending a key square or target.","Which defender can be distracted?","Tactics"),
("lesson_opposition","King Opposition","In king-and-pawn endings, opposition helps one king gain access to key squares.","Keep the kings on the same file, rank, or diagonal with a square between them.","Who has the opposition?","Endgame"),
("lesson_rook_activity","Active Rook","An active rook attacks targets, controls open files, or gets behind passed pawns.","Activity often matters more than winning a pawn.","Can your rook become more active?","Endgame"),
("lesson_piece_value","Piece Values","A common guide is pawn 1, knight 3, bishop 3, rook 5, queen 9.","Values are guides; activity and king safety can matter more.","Is the trade good in this position?","Fundamentals"),
("lesson_mate_patterns","Back-Rank Mate","Back-rank mate happens when a rook or queen checkmates a king trapped behind its own pawns.","Watch for escape squares and defenders on the back rank.","Can the king escape?","Checkmate"),
("lesson_candidate_moves","Candidate Moves","Candidate moves are the promising moves you consider before choosing.","Check forcing moves first: checks, captures, and threats.","What are your three candidate moves?","Thinking"),
("lesson_removing_defender","Remove the Defender","A removal-of-the-defender tactic captures, trades, or distracts the piece protecting an important target.","Identify what is guarding the target before calculating.","What happens if the defender disappears?","Tactics"),
("lesson_interference","Interference","Interference blocks a line between an enemy piece and the square or piece it protects.","Look for a move that cuts the defender off from its duty.","Which defensive line can you interrupt?","Tactics"),
("lesson_overloading","Overloaded Defender","An overloaded piece has more defensive duties than it can handle.","Create a second threat against a piece that is defending something else.","Which defender has too many jobs?","Tactics"),
("lesson_clearance","Clearance","A clearance move vacates a square or line so another piece can use it.","Check whether moving one of your own pieces opens a powerful route.","Which square or file must be cleared?","Tactics"),
("lesson_decoy","Decoy","A decoy lures an enemy piece onto a vulnerable square.","Offer a tempting capture only when the follow-up is sound.","Can you lure the king or defender?","Tactics"),
("lesson_mating_net","Mating Net","A mating net restricts the enemy king until checkmate becomes unavoidable.","Reduce the king’s escape squares and coordinate your pieces.","Which escape square can you control?","Checkmate"),
("lesson_passed_pawn","Passed Pawn","A passed pawn has no opposing pawn able to stop it or capture it on its route to promotion.","Advance it with support and keep enemy pieces away.","Can your king support the passer?","Endgame"),
("lesson_rook_behind_passer","Rook Behind Passed Pawn","A rook is often most effective placed behind a passed pawn, whether friendly or enemy.","Use the rook’s long-range power to support or blockade promotion.","Should your rook support or stop the pawn?","Endgame"),
("lesson_bishop_pair","Bishop Pair","Two bishops can work together across both colours and become powerful in open positions.","Open the position when your bishops have long diagonals.","Can you open lines for both bishops?","Strategy"),
("lesson_outside_passed_pawn","Outside Passed Pawn","An outside passed pawn is far from the other pawns and can draw the enemy king away.","Use the distant passer to create a second weakness.","Which king must leave the centre?","Endgame"),
("lesson_prophylaxis","Prophylaxis","A prophylactic move anticipates and reduces the opponent’s plan before it becomes dangerous.","Ask what your opponent wants to do on the next move.","What is your opponent threatening?","Thinking"),
("lesson_exchange_sacrifice","Exchange Sacrifice","An exchange sacrifice gives a rook for a minor piece to gain positional or tactical compensation.","Evaluate activity, king safety, and weaknesses before sacrificing material.","What compensation do you receive?","Strategy")
]

def font(size, bold=False):
    candidates = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for p in candidates:
        try: return ImageFont.truetype(p, size)
        except OSError: pass
    return ImageFont.load_default()

def wrap(draw, text, fnt, max_width):
    words, lines, line = text.split(), [], ""
    for word in words:
        candidate = (line + " " + word).strip()
        if draw.textbbox((0,0), candidate, font=fnt)[2] <= max_width: line = candidate
        else:
            if line: lines.append(line)
            line = word
    if line: lines.append(line)
    return lines

def draw_card(item, kind, outpath):
    letter, title, explanation, tip, challenge = item[:5] if kind == "alphabet" else ("✦", item[1], item[2], item[3], item[4])
    idx = ord(letter) - 65 if len(letter)==1 and letter.isalpha() else 2
    accent = PALETTE[idx % len(PALETTE)]
    im = Image.new("RGB", (W,H), BG); d=ImageDraw.Draw(im)
    d.rounded_rectangle((44,44,W-44,H-44), radius=54, fill=(24,42,72), outline=accent, width=8)
    d.text((92,100),"ONLINEMANIA CHESS ACADEMY",font=font(32,True),fill=(255,255,255))
    d.rounded_rectangle((86,190,W-86,530),radius=44,fill=accent)
    if kind=="alphabet":
        d.text((W//2,230),letter,font=font(240,True),fill=BG,anchor="mt")
        d.text((W//2,470),title.upper(),font=font(48,True),fill=BG,anchor="mt")
    else:
        d.text((W//2,250),"TODAY'S CHESS LESSON",font=font(38,True),fill=BG,anchor="mt")
        for i,line in enumerate(wrap(d,title.upper(),font(58,True),820)[:2]):
            d.text((W//2,340+i*72),line,font=font(58,True),fill=BG,anchor="mt")
    # Decorative chessboard strip, not a tactical position.
    bx,by,cell=310,610,58
    for row in range(4):
        for col in range(8):
            color=(246,224,184) if (row+col)%2==0 else (178,119,76)
            d.rectangle((bx+col*cell,by+row*cell,bx+(col+1)*cell,by+(row+1)*cell),fill=color)
    d.text((W//2,900),"LEARN THIS",font=font(38,True),fill=accent,anchor="mt")
    y=970
    for line in wrap(d,explanation,font(38),850):
        d.text((W//2,y),line,font=font(38),fill=(255,255,255),anchor="mt"); y+=54
    y=max(y+48,1230)
    d.rounded_rectangle((100,y,W-100,y+210),radius=32,fill=(35,62,95),outline=accent,width=4)
    d.text((145,y+28),"PRO TIP",font=font(30,True),fill=accent)
    ty=y+82
    for line in wrap(d,tip,font(29),790):
        d.text((145,ty),line,font=font(29),fill=(255,255,255)); ty+=42
    cy=y+260
    d.text((W//2,cy),"QUICK CHALLENGE",font=font(34,True),fill=accent,anchor="mt")
    for i,line in enumerate(wrap(d,challenge,font(34,True),850)):
        d.text((W//2,cy+58+i*48),line,font=font(34,True),fill=(255,255,255),anchor="mt")
    d.text((W//2,H-130),"SAVE THIS LESSON  •  FOLLOW FOR MORE",font=font(26,True),fill=accent,anchor="mm")
    im.save(outpath,quality=95)

def validate_catalog():
    assert len(ALPHABET)==26 and "".join(x[0] for x in ALPHABET)=="ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    ids=[x[0] for x in RANDOM_LESSONS]
    assert len(ids)==len(set(ids)), "Random lesson IDs must be unique"
    for item in ALPHABET+RANDOM_LESSONS:
        assert all(str(v).strip() for v in item), f"Empty lesson field: {item}"
    return True

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--date",default=datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d"))
    ap.add_argument("--output",default=str(OUT))
    args=ap.parse_args()
    validate_catalog()
    out=Path(args.output); out.mkdir(parents=True,exist_ok=True)
    LEDGER.parent.mkdir(parents=True,exist_ok=True)
    ledger=json.loads(LEDGER.read_text()) if LEDGER.exists() else {"alphabet_cursor":0,"used_random_ids":[],"history":[]}
    cursor=int(ledger.get("alphabet_cursor",0))%26
    alpha=ALPHABET[cursor]
    used=set(ledger.get("used_random_ids",[]))
    available=[x for x in RANDOM_LESSONS if x[0] not in used]
    if not available:
        raise RuntimeError("Random lesson library exhausted; add new reviewed lessons before recycling.")
    random.seed(args.date+"|education")
    random_item=random.choice(available)
    day=out/args.date
    if day.exists():
        import shutil; shutil.rmtree(day)
    (day/"01_CHESS_ALPHABET").mkdir(parents=True)
    (day/"02_RANDOM_LESSON").mkdir(parents=True)
    manifest={"date":args.date,"pipeline":"education-only","puzzle_pipeline_touched":False,"items":[]}
    for folder,kind,item in [("01_CHESS_ALPHABET","alphabet",alpha),("02_RANDOM_LESSON","random",random_item)]:
        target=day/folder
        title=item[1]
        draw_card(item,kind,target/"Cover.png")
        text=f"{title}\n\n{item[2]}\n\nPRO TIP\n{item[3]}\n\nQUICK CHALLENGE\n{item[4]}\n"
        (target/"Lesson.txt").write_text(text,encoding="utf-8")
        (target/"Caption.txt").write_text(f"{title} ♟️\n{item[2]}\n\nSave this lesson and follow ONLINEMANIA CHESS ACADEMY for more.\n#ChessLearning #ChessTips #OnlineManiaChess",encoding="utf-8")
        mp4=target/"Reel.mp4"
        subprocess.run(["ffmpeg","-y","-loop","1","-i",str(target/"Cover.png"),"-t","8","-vf","zoompan=z='min(zoom+0.00021,1.04)':d=192:s=1080x1920:fps=24,format=yuv420p","-c:v","libx264","-pix_fmt","yuv420p","-movflags","+faststart",str(mp4)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        manifest["items"].append({"series":kind,"lesson_id":item[0] if kind=="random" else "alphabet_"+item[0].lower(),"title":title,"verification":"catalog_schema_and_motion_graphics_render_passed","video_motion":"slow_zoompan_24fps_8s","stockfish":"not_applicable_no_move_sequence"})
    ledger["alphabet_cursor"]=(cursor+1)%26
    ledger.setdefault("used_random_ids",[]).append(random_item[0])
    ledger.setdefault("history",[]).append({"date":args.date,"alphabet":alpha[0],"random":random_item[0]})
    ledger["history"]=ledger["history"][-400:]
    (day/"EDUCATION_MANIFEST.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    zip_path=out/f"ONLINEMANIA_EDUCATION_{args.date}.zip"
    with zipfile.ZipFile(zip_path,"w",zipfile.ZIP_DEFLATED) as z:
        for f in day.rglob("*"):
            if f.is_file(): z.write(f,f.relative_to(day))
    with zipfile.ZipFile(zip_path) as z: assert z.testzip() is None
    LEDGER.write_text(json.dumps(ledger,indent=2),encoding="utf-8")
    print(json.dumps({"zip":str(zip_path),"date":args.date,"alphabet":alpha[0]+" - "+alpha[1],"random":random_item[1],"lessons_in_random_pool":len(RANDOM_LESSONS),"zip_integrity":"passed","puzzle_pipeline_touched":False},indent=2))

if __name__=="__main__": main()
