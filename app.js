(()=> {
  const repo="mastermindpltd-stack/onlinemania-chess-validator-";
  const status=document.getElementById("packStatus"), title=document.getElementById("packTitle");
  const info=document.getElementById("packInfo"), date=document.getElementById("packDate");
  const meta=document.getElementById("runMeta"), bar=document.getElementById("progressBar");
  const links=[document.getElementById("downloadMain"),document.getElementById("downloadCard")].filter(Boolean);
  const root="https://api.github.com/repos/"+repo;
  const today=()=>new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Kolkata",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  const fmt=v=>new Date(v).toLocaleString("en-IN",{dateStyle:"medium",timeStyle:"short",timeZone:"Asia/Kolkata"});
  function setDownloads(enabled,url,file){
    links.forEach(a=>{
      if(enabled){a.href=url;a.download=file;a.removeAttribute("aria-disabled");a.style.pointerEvents="auto";a.style.opacity="1";}
      else{a.removeAttribute("href");a.removeAttribute("download");a.setAttribute("aria-disabled","true");a.style.pointerEvents="none";a.style.opacity=".45";}
    });
  }
  function showUnavailable(kind,run,pack){
    setDownloads(false);
    status.textContent=kind;status.className="status-pill "+(kind==="GENERATING"?"running":"failed");
    title.textContent=kind==="GENERATING"?"Today's pack is being generated":"Today's pack is not ready yet";
    info.textContent="Only a ZIP generated for today's India date can be downloaded. Yesterday's ZIP will never be substituted.";
    date.textContent=pack?.date||("Today · "+today());
    meta.textContent=run?"Latest run #"+run.run_number+" · "+run.status+" · "+(run.conclusion||""):"Schedule: 07:00 IST";
    bar.style.width=kind==="GENERATING"?"55%":"0%";
  }
  Promise.all([
    fetch("downloads/latest.json?ts="+Date.now(),{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("No published pack");return r.json()}),
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("GitHub status unavailable");return r.json()})
  ]).then(([pack,d])=>{
    const latest=(d.workflow_runs||[])[0], packDate=pack.date||String(pack.generated_at||"").slice(0,10);
    if(latest&&latest.status!=="completed"){showUnavailable("GENERATING",latest,pack);return;}
    if(latest&&latest.conclusion!=="success"){showUnavailable("TODAY'S RUN FAILED",latest,pack);return;}
    if(packDate!==today()){showUnavailable("NO TODAY'S PACK",latest,pack);return;}
    if(!pack.file||!/^ONLINEMANIA_DAILY_4_PUZZLES_\\d{4}-\\d{2}-\\d{2}\\.zip$/.test(pack.file)){showUnavailable("PACK NOT VALID",latest,pack);return;}
    const url="downloads/"+encodeURIComponent(pack.file)+"?v="+encodeURIComponent(pack.run_id||pack.generated_at||Date.now());
    setDownloads(true,url,pack.file);
    status.textContent="TODAY'S PACK READY";status.className="status-pill success";
    title.textContent="Today's verified 4-puzzle pack is ready";
    info.textContent="Four approved categories · puzzle image · solution reveal · animated Reel · private Stockfish-verified answers · captions + hashtags";
    date.textContent=packDate;meta.textContent="Generated "+fmt(pack.generated_at)+" · Run #"+pack.run_number;
    bar.style.width="100%";
  }).catch(()=>{
    setDownloads(false);
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>r.json()).then(d=>{
      const latest=(d.workflow_runs||[])[0];
      showUnavailable(latest&&latest.status!=="completed"?"GENERATING":"NO TODAY'S PACK",latest,null);
    }).catch(()=>showUnavailable("STATUS UNAVAILABLE",null,null));
  });
})();