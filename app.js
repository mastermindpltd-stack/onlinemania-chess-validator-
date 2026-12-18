(()=> {
  const repo="mastermindpltd-stack/onlinemania-chess-validator-";
  const root="https://api.github.com/repos/"+repo;
  const $=id=>document.getElementById(id);
  const status=$("packStatus"), title=$("packTitle"), info=$("packInfo"), date=$("packDate");
  const meta=$("runMeta"), bar=$("progressBar");
  const links=[$("downloadMain"),$("downloadCard")].filter(Boolean);
  const parts=Object.fromEntries(new Intl.DateTimeFormat("en-GB",{timeZone:"Asia/Kolkata",day:"2-digit",month:"2-digit",year:"2-digit"}).formatToParts(new Date()).map(p=>[p.type,p.value]));
  const todayIso=new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Kolkata",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  const todayCode=parts.day+parts.month+parts.year;
  const fmt=v=>new Date(v).toLocaleString("en-IN",{dateStyle:"medium",timeStyle:"short",timeZone:"Asia/Kolkata"});
  function downloads(enabled,url,file){
    links.forEach(a=>{
      if(enabled){a.href=url;a.download=file;a.removeAttribute("aria-disabled");a.classList.remove("disabled");}
      else{a.removeAttribute("href");a.removeAttribute("download");a.setAttribute("aria-disabled","true");a.classList.add("disabled");}
    });
  }
  function unavailable(kind,run){
    downloads(false);
    status.textContent=kind;status.className="status-pill "+(kind==="GENERATING"?"running":"failed");
    title.textContent=kind==="GENERATING"?"Today's pack is being prepared":"Today's verified pack is not ready";
    info.textContent="The download unlocks only after today's three puzzles pass verification and the website publish step completes.";
    date.textContent="Today · "+todayIso;
    meta.textContent=run?"Run #"+run.run_number+" · "+run.status+" · "+(run.conclusion||""):"Daily schedule · 04:00 IST";
    bar.style.width=kind==="GENERATING"?"58%":"0%";
  }

  const famousLink=$("downloadFamous");
  const famousStatus=$("famousStatus");
  const famousTitle=$("famousTitle");
  const famousInfo=$("famousInfo");
  const famousDate=$("famousDate");
  const famousPlayers=$("famousPlayers");
  const famousResult=$("famousResult");
  function famousUnavailable(label,run){
    famousLink.removeAttribute("href");famousLink.setAttribute("aria-disabled","true");famousLink.classList.add("disabled");
    famousStatus.textContent=label;famousStatus.className="status-pill "+(label==="GENERATING"?"running":"failed");
    famousTitle.textContent=label==="GENERATING"?"Today's game is being prepared":"Today's famous game is not ready";
    famousInfo.textContent="The separate 11 AM workflow publishes the full-game Reel ZIP after legal move replay and rendering finish.";
    famousDate.textContent="Daily · 11:00 AM IST";
    famousPlayers.textContent=run?"Run #"+run.run_number+" · "+run.status:"Independent workflow";
    famousResult.textContent="Full game · 90 seconds";
  }
  Promise.all([
    fetch("downloads/famous-games/latest.json?ts="+Date.now(),{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("No famous game yet");return r.json()}),
    fetch(root+"/actions/workflows/famous-games.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("Workflow status unavailable");return r.json()})
  ]).then(([pack,data])=>{
    const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
    if(latest&&latest.status!=="completed"){famousUnavailable("GENERATING",latest);return;}
    if(latest&&latest.conclusion!=="success"){famousUnavailable("LATEST RUN FAILED",latest);return;}
    if(pack.date!==todayIso||!pack.file||pack.duration_seconds!==90||!pack.game_id){famousUnavailable("NO VERIFIED REEL",latest);return;}
    famousLink.href="downloads/famous-games/"+encodeURIComponent(pack.file)+"?v="+encodeURIComponent(pack.published_at||Date.now());
    famousLink.download=pack.file;famousLink.removeAttribute("aria-disabled");famousLink.classList.remove("disabled");
    famousStatus.textContent="READY · FULL GAME";famousStatus.className="status-pill success";
    famousTitle.textContent=pack.white+" vs "+pack.black;
    famousInfo.textContent=(pack.event||"Famous chess game")+" · "+(pack.game_date||"")+". Complete game animated from opening move to final position.";
    famousDate.textContent="Published · "+fmt(pack.published_at||pack.date);
    famousPlayers.textContent="WHITE  "+pack.white+"  ·  BLACK  "+pack.black;
    famousResult.textContent="Result "+pack.result+" · "+pack.plies+" plies · "+pack.duration_seconds+" sec";
  }).catch(()=>{
    fetch(root+"/actions/workflows/famous-games.yml/runs?per_page=8").then(r=>r.json()).then(data=>{
      const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
      famousUnavailable(latest&&latest.status!=="completed"?"GENERATING":"NO REEL YET",latest);
    }).catch(()=>famousUnavailable("STATUS UNAVAILABLE",null));
  });

  const mixedLink=$("downloadMixed"), mixedStatus=$("mixedStatus"), mixedTitle=$("mixedTitle");
  const mixedInfo=$("mixedInfo"), mixedDate=$("mixedDate"), mixedTheme=$("mixedTheme"), mixedMoves=$("mixedMoves");
  function mixedUnavailable(label,run){
    mixedLink.removeAttribute("href");mixedLink.setAttribute("aria-disabled","true");mixedLink.classList.add("disabled");
    mixedStatus.textContent=label;mixedStatus.className="status-pill "+(label==="GENERATING"?"running":"failed");
    mixedTitle.textContent=label==="GENERATING"?"Today's mixed trap is being prepared":"Today's mixed trap is not ready";
    mixedInfo.textContent="The 7 PM workflow publishes only after legal replay, Stockfish 19 verification and video QA.";
    mixedDate.textContent="Daily · 07:00 PM IST";
    mixedTheme.textContent=run?"Run #"+run.run_number+" · "+run.status:"Independent workflow";
    mixedMoves.textContent="30 FPS · 990px board";
  }
  Promise.all([
    fetch("downloads/mixed-traps/latest.json?ts="+Date.now(),{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("No mixed trap yet");return r.json()}),
    fetch(root+"/actions/workflows/mixed-trap.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("Workflow status unavailable");return r.json()})
  ]).then(([pack,data])=>{
    const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
    if(latest&&latest.status!=="completed"){mixedUnavailable("GENERATING",latest);return;}
    if(latest&&latest.conclusion!=="success"){mixedUnavailable("LATEST RUN FAILED",latest);return;}
    if(pack.date!==todayIso||!pack.file||pack.duration_seconds!==30||pack.fps!==30||pack.board_size!==990){mixedUnavailable("NO VERIFIED REEL",latest);return;}
    mixedLink.href="downloads/mixed-traps/"+encodeURIComponent(pack.file)+"?v="+encodeURIComponent(pack.published_at||Date.now());
    mixedLink.download=pack.file;mixedLink.removeAttribute("aria-disabled");mixedLink.classList.remove("disabled");
    mixedStatus.textContent="READY · VERIFIED";mixedStatus.className="status-pill success";
    mixedTitle.textContent=pack.title||"Today's mixed tactical trap";
    mixedInfo.textContent=(pack.hook||"Find the tactical idea.")+" · "+pack.side_to_play+" to play · "+(pack.rating?"Lichess rating "+pack.rating:"Stockfish verified");
    mixedDate.textContent="Last published · "+fmt(pack.published_at||pack.date);
    mixedTheme.textContent="Theme · "+(pack.theme||"Tactical trap");
    mixedMoves.textContent=(pack.moves_san||[]).join(" ");
  }).catch(()=>{
    fetch(root+"/actions/workflows/mixed-trap.yml/runs?per_page=8").then(r=>r.json()).then(data=>{
      const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
      mixedUnavailable(latest&&latest.status!=="completed"?"GENERATING":"NO REEL YET",latest);
    }).catch(()=>mixedUnavailable("STATUS UNAVAILABLE",null));
  });

  Promise.all([
    fetch("downloads/latest.json?ts="+Date.now(),{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("No published pack");return r.json()}),
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("Workflow status unavailable");return r.json()})
  ]).then(([pack,data])=>{
    const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
    const expected="ONLINEMANIA_DAILY_"+todayIso.replaceAll("-","")+".zip";
    if(latest&&latest.status!=="completed"){unavailable("GENERATING",latest);return;}
    if(latest&&latest.conclusion!=="success"){unavailable("LATEST RUN FAILED",latest);return;}
    if(pack.date!==todayIso||pack.file!==expected||pack.categories!==3){unavailable("NO VERIFIED PACK",latest);return;}
    const url="downloads/"+encodeURIComponent(pack.file)+"?v="+encodeURIComponent(pack.run_id||pack.generated_at||Date.now());
    downloads(true,url,pack.file);
    status.textContent="VERIFIED · READY";status.className="status-pill success";
    title.textContent="Today's three-puzzle pack is ready";
    info.textContent="3 verified puzzles · challenge images · solution reveals · animated Reels · captions · private answers";
    date.textContent=fmt(pack.generated_at);
    meta.textContent="Daily run #"+pack.run_number+" · "+pack.file+" · "+(pack.file_size?Math.round(pack.file_size/1024/1024*10)/10+" MB":"ZIP ready");
    bar.style.width="100%";
  }).catch(()=>{
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>r.json()).then(data=>{
      const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
      unavailable(latest&&latest.status!=="completed"?"GENERATING":"NO VERIFIED PACK",latest);
    }).catch(()=>unavailable("STATUS UNAVAILABLE",null));
  });

  // Education release is isolated from puzzle pack links and status.
  const educationLink=$("downloadEducation"), educationStatus=$("educationStatus");
  const educationTitle=$("educationTitle"), educationInfo=$("educationInfo");
  const educationDate=$("educationDate"), educationOne=$("educationLessonOne");
  const educationTwo=$("educationLessonTwo"), educationNote=$("educationNote");
  function educationUnavailable(label,run){
    educationLink.removeAttribute("href");educationLink.removeAttribute("download");
    educationLink.setAttribute("aria-disabled","true");educationLink.classList.add("disabled");
    educationStatus.textContent=label;
    educationStatus.className="status-pill "+(label==="GENERATING"?"running":"failed");
    educationTitle.textContent=label==="GENERATING"?"Today's lessons are being prepared":"Today's education pack is not ready";
    educationInfo.textContent="The download appears only after both lesson Reels, covers, manifest and ZIP integrity checks pass.";
    educationDate.textContent="Daily · 04:30 AM IST";
    educationOne.textContent="A–Z lesson";educationTwo.textContent="Random topic";
    educationNote.textContent=run?"Education workflow run #"+run.run_number+" · "+run.status:"Independent education workflow";
  }
  Promise.all([
    fetch("education/latest.json?ts="+Date.now(),{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("No education release");return r.json()}),
    fetch(root+"/actions/workflows/daily-education.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("Education workflow status unavailable");return r.json()})
  ]).then(([pack,data])=>{
    const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
    if(latest&&latest.status!=="completed"){educationUnavailable("GENERATING",latest);return;}
    if(latest&&latest.conclusion!=="success"){educationUnavailable("LATEST RUN FAILED",latest);return;}
    const expected="ONLINEMANIA_EDUCATION_"+todayIso.replaceAll("-","")+".zip";
    if(pack.date!==todayIso||pack.file!==expected||pack.lessons!==2||pack.puzzle_pipeline_touched!==false){
      educationUnavailable("NO VERIFIED RELEASE",latest);return;
    }
    educationLink.href="education/releases/"+encodeURIComponent(pack.file)+"?v="+encodeURIComponent(pack.published_at||Date.now());
    educationLink.download=pack.file;educationLink.removeAttribute("aria-disabled");educationLink.classList.remove("disabled");
    educationStatus.textContent="READY · 2 LESSONS";educationStatus.className="status-pill success";
    educationTitle.textContent="Today's education pack is ready";
    educationInfo.textContent="Two 8-second educational Reels · 24 FPS · lesson notes · captions · cover images.";
    educationDate.textContent="Published · "+fmt(pack.published_at||pack.date);
    educationOne.textContent="A–Z · "+pack.alphabet_title;
    educationTwo.textContent="Random · "+pack.random_title;
    educationNote.textContent=(pack.file_size?Math.round(pack.file_size/1024/1024*10)/10+" MB · ":"")+"Separate education release · Puzzle pipeline untouched";
  }).catch(()=>{
    fetch(root+"/actions/workflows/daily-education.yml/runs?per_page=8").then(r=>r.json()).then(data=>{
      const latest=(data.workflow_runs||[]).find(run=>run.head_branch==="main")||(data.workflow_runs||[])[0];
      educationUnavailable(latest&&latest.status!=="completed"?"GENERATING":"NO RELEASE YET",latest);
    }).catch(()=>educationUnavailable("STATUS UNAVAILABLE",null));
  });

})();