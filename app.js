(()=> {
  const repo="mastermindpltd-stack/onlinemania-chess-validator-";
  const status=document.getElementById("packStatus");
  const title=document.getElementById("packTitle");
  const info=document.getElementById("packInfo");
  const date=document.getElementById("packDate");
  const meta=document.getElementById("runMeta");
  const bar=document.getElementById("progressBar");
  const mainDownload=document.getElementById("downloadMain");
  const cardDownload=document.getElementById("downloadCard");
  const fmt=v=>new Date(v).toLocaleString("en-IN",{dateStyle:"medium",timeStyle:"short",timeZone:"Asia/Kolkata"});
  const root="https://api.github.com/repos/"+repo;
  Promise.all([
    fetch("downloads/latest.json?ts="+Date.now()).then(r=>{if(!r.ok)throw Error("No published pack");return r.json()}),
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>{if(!r.ok)throw Error("GitHub status unavailable");return r.json()})
  ]).then(([pack,d])=>{
    const runs=d.workflow_runs||[];
    const latest=runs[0];
    const file="downloads/"+pack.file+"?v="+encodeURIComponent(pack.run_id||pack.generated_at||Date.now());
    [mainDownload,cardDownload].forEach(a=>{if(a){a.href=file;a.download=pack.file;}});
    status.textContent="LATEST PACK READY";
    status.className="status-pill success";
    title.textContent="Your verified daily pack is ready";
    info.textContent="Six verified puzzles · branded challenge images · private answers · animated sound-only Reels · no voiceover";
    date.textContent=fmt(pack.generated_at);
    meta.textContent="Generated "+fmt(pack.generated_at)+" · Run #"+pack.run_number;
    bar.style.width="100%";
    if(latest && latest.status!=="completed"){
      meta.textContent+=" · A newer run is "+latest.status;
    }
  }).catch(()=>{
    fetch(root+"/actions/workflows/daily-puzzles.yml/runs?per_page=8").then(r=>r.json()).then(d=>{
      const runs=d.workflow_runs||[],latest=runs[0];
      status.textContent=latest&&latest.status!=="completed"?latest.status.toUpperCase():"NO NEW PACK";
      status.className="status-pill "+(latest&&latest.status!=="completed"?"running":"failed");
      title.textContent=latest&&latest.status!=="completed"?"Today's pack is being generated":"No published daily pack found";
      info.textContent="The scheduled job runs daily at 07:00 AM IST. If GitHub delays or fails a run, check the run history.";
      date.textContent=latest?fmt(latest.created_at):"Waiting for first run";
      meta.textContent=latest?"Latest run #"+latest.run_number+" · "+latest.status+" · "+(latest.conclusion||""):"Schedule: 07:00 IST";
      bar.style.width=latest&&latest.status==="in_progress"?"55%":"0%";
    }).catch(()=>{
      status.textContent="STATUS UNAVAILABLE";status.className="status-pill running";
      title.textContent="Could not load the latest pack status";
      info.textContent="Open GitHub Actions to inspect the daily generation workflow.";
      date.textContent="Status unavailable";meta.textContent="Schedule: daily at 07:00 IST";
    });
  });
})();