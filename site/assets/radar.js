// No chart-library dependency. Recompute each displayed axis from its public task-family means.
(() => {
  const byId=id=>document.getElementById(id);
  const el=(tag,text)=>{const node=document.createElement(tag);if(text!==undefined)node.textContent=text;return node;};
  const svg=(tag,attrs,text)=>{
    const node=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
    if(text!==undefined)node.textContent=text;
    return node;
  };
  const shades=["#13897b","#e0672c"];
  let choices=[],common=true,previous=null,oldTrack=null;
  const title=m=>[m.identifier,m.reasoning_level,m.agent_identifier,m.result_provenance].filter(Boolean).join(" · ");
  window.MakerRadar=(data,track)=>{
    if(!byId("radar-plot") || (previous===data && oldTrack===track))return;
    previous=data;oldTrack=track;
    const plot=byId("radar-plot"),table=byId("radar-data"),controls=byId("radar-controls"),info=byId("radar-info");
    const axes=(data.capability_axes||[]).filter(a=>a.id!=="public_task_corpus");
    const cell=(m,id)=>m.tracks[track].families[id];
    const score=(m,id)=>m.tracks?.[track]?.families?.[id]?.mean_score;
    const valid=v=>Number.isFinite(v)&&v>=0&&v<=4;
    const families=(m,a)=>a.task_family_ids.filter(id=>valid(score(m,id)));
    const coverage=m=>axes.filter(a=>families(m,a).length).length;
    const models=data.models.filter(m=>m.reporting_tier==="self_reported" && m.league==="autonomous" &&
      !m.is_control && !m.is_human_baseline && coverage(m)>0)
      .sort((a,b)=>coverage(b)-coverage(a)||title(a).localeCompare(title(b)));
    controls.replaceChildren();plot.replaceChildren();table.replaceChildren();
    if(models.length<2){info.textContent="This track needs two public model profiles with family measurements.";return;}
    // Select on evidence coverage only. Count a family just once across axes.
    const all=[...new Set(axes.flatMap(a=>a.task_family_ids))];
    let defaults=[models[0],models[1]], best=-1;
    for(const [index,a] of models.entries())for(const b of models.slice(index+1)){
      const shared=all.filter(id=>valid(score(a,id))&&valid(score(b,id)));
      const repeated=shared.filter(id=>Math.min(cell(a,id).n_seeds,cell(b,id).n_seeds)>=3);
      const rank=(repeated.length*(all.length+1)+shared.length)*2+Number(a.agent_identifier!==b.agent_identifier);
      if(rank>best){best=rank;defaults=[a,b];}
    }
    const ids=choices.map(s=>s.value);
    choices=["A","B"].map((letter,i)=>{
      const l=el("label","Run "+letter),select=el("select");
      for(const m of models)select.add(new Option(title(m),m.row_id));
      select.value=models.some(m=>m.row_id===ids[i])?ids[i]:defaults[i].row_id;
      l.append(select);controls.append(l);select.onchange=draw;return select;
    });
    if(choices[0].value===choices[1].value)choices[1].selectedIndex=choices[0].selectedIndex===0?1:0;
    const toggle=el("input"),label=el("label");toggle.type="checkbox";toggle.checked=common;
    toggle.onchange=()=>{common=toggle.checked;draw();};
    label.append(toggle,document.createTextNode(" Only shared task families"));controls.append(label);
    function draw(){
      plot.replaceChildren();table.replaceChildren();
      const pair=choices.map(s=>models.find(m=>m.row_id===s.value));
      for(let i=0;i<2;i++)for(const o of choices[i].options)o.disabled=o.value===choices[1-i].value;
      if(pair[0]===pair[1]){info.textContent="Choose two different runs.";return;}
      const rows=axes.map(axis=>{
        const sets=pair.map(m=>families(m,axis));
        const shared=sets[0].filter(x=>sets[1].includes(x));
        const samples=pair.map((m,j)=>common?shared:sets[j]);
        const values=samples.map((list,i)=>list.length?list.reduce((s,id)=>s+score(pair[i],id),0)/list.length:null);
        const seeds=samples.map((list,i)=>list.reduce((s,id)=>s+cell(pair[i],id).n_seeds,0));
        const thin=samples.map((list,i)=>list.length<2 || list.some(id=>!(cell(pair[i],id).n_seeds>=3)));
        return {axis,values,samples,seeds,thin};
      });
      const measured=rows.filter(r=>r.values.some(valid));
      info.textContent=track.toUpperCase()+" · Core snapshot "+(data.data_updated||"undated").slice(0,10)+" · "+measured.length+" of "+axes.length+
        " axes shown · "+(common?"Same families per axis. Seeds and run conditions can differ.":"Coverage differs. Gaps indicate missing data.")+" Public self-reported runs.";
      if(pair.every((m,i)=>m===defaults[i]))info.textContent+=" Default pair chosen for shared families with at least three seeds per side.";
      const size=measured.length;
      if(size>=3){
        const graph=svg("svg",{viewBox:"0 0 510 440",role:"img","aria-label":"Capability radar. Exact means and family counts are in the adjacent table."});
        const pt=(i,r)=>[255+r*Math.sin(2*Math.PI*i/size),217-r*Math.cos(2*Math.PI*i/size)];
        const ring=r=>measured.map((_,i)=>pt(i,r).join(",")).join(" ");
        for(let r=1;r<=4;r++)graph.append(svg("polygon",{points:ring(r*39),fill:r===1?"var(--mbx-wash)":"none",stroke:"var(--border-strong)"}));
        measured.forEach(({axis},i)=>{
          const [a,b]=pt(i,156),[x,y]=pt(i,187);
          graph.append(svg("line",{x1:255,y1:217,x2:a,y2:b,stroke:"var(--border-strong)"}));
          const t=svg("text",{x,y,fill:"currentColor","text-anchor":"middle","font-size":14,"font-weight":650});
          const words=axis.title.replace(" / "," ").replace("Reverse-Engineering","Reverse engineering").replace("Failure-Mode","Failure mode").split(/\s+/);
          words.forEach((w,j)=>t.append(svg("tspan",{x,y:y+16*(j-(words.length-1)/2)},w)));
          graph.append(t);
        });
        for(const i of [0,1]){
          const positions=measured.map((r,j)=>valid(r.values[i])?pt(j,r.values[i]*39):null);
          if(positions.every(Boolean))graph.append(svg("polygon",{points:positions.map(p=>p.join(",")).join(" "),fill:shades[i],"fill-opacity":.10}));
          positions.forEach((p,j)=>{
            if(!p)return;
            const [x,y]=p,next=positions[(j+1)%size];
            if(next)graph.append(svg("line",{x1:x,y1:y,x2:next[0],y2:next[1],stroke:shades[i],"stroke-width":3,"stroke-dasharray":i?"8 4":"none"}));
            const mark=i?svg("rect",{x:x-4,y:y-4,width:8,height:8,fill:shades[i]}):svg("circle",{cx:x,cy:y,r:6,fill:shades[i]});
            if(measured[j].thin[i]){
              mark.setAttribute("fill","var(--bg-elev)");
              mark.setAttribute("stroke",shades[i]);
              mark.setAttribute("stroke-width",2.5);
            }
            mark.append(svg("title",{},title(pair[i])+" · "+measured[j].axis.title+" · "+measured[j].values[i].toFixed(2)));
            graph.append(mark);
          });
        }
        plot.append(graph,el("p","Hollow marks mean one family or fewer than three seeds in any included family. Each ring is one point. Axes overlap, so chart area cannot measure overall ability."));
      }else plot.append(el("p","At least three measured axes are needed to draw a radar. See coverage in the table or change the selected runs."));
      const tab=el("table"),head=el("tr");
      for(const v of ["Capability","● A","■ B"])head.append(el("th",v));
      tab.append(head);
      for(const r of [...measured,...rows.filter(row=>!row.values.some(valid))]){
        const tr=el("tr"),th=el("th"),details=el("details");th.scope="row";
        details.append(el("summary",r.axis.title));
        if(r.axis.task_family_ids.length===1)details.append(el("small","Single-family axis"));
        r.samples.forEach((list,i)=>{
          for(const id of list){
            const point=cell(pair[i],id);
            const ci=point.n_seeds>1 && Number.isFinite(point.score_ci95_low) && Number.isFinite(point.score_ci95_high)
              ? "95% CI "+point.score_ci95_low.toFixed(2)+"–"+point.score_ci95_high.toFixed(2) : "CI unavailable";
            details.append(el("p",(i?"B":"A")+" · "+id+" · "+point.mean_score.toFixed(2)+" / 4 · "+point.n_seeds+" seeds · "+(point.n_infra??"unknown")+" infrastructure errors · "+ci));
          }
        });
        th.append(details);
        if(r.values.every(valid)){
          if(r.samples[0].join()!==r.samples[1].join())th.append(el("small","Different tasks"));
          else if(r.samples[0].some(id=>cell(pair[0],id).n_seeds!==cell(pair[1],id).n_seeds))th.append(el("small","Unequal seed counts"));
        }
        tr.append(th);
        r.values.forEach((v,i)=>{
          const td=el("td",v===null?"—":v.toFixed(2));
          if(v!==null){
            const n=r.samples[i].length;
            td.append(el("small",n+(n===1?" family":" families")+" · "+r.seeds[i]+(r.seeds[i]===1?" seed":" seeds")));
            if(r.thin[i])td.append(el("small","Limited evidence"));
          }
          tr.append(td);
        });
        tab.append(tr);
      }
      table.append(el("p","Mean / 4. Seed counts sum observations across families. Expand for family-level intervals and infrastructure errors."),tab);
    }
    draw();
  };
})();
