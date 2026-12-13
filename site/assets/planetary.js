(() => {
  const $ = id => document.getElementById(id);
  const sign = n => (n>0 ? "+" : "")+Number(n.toFixed(1));
  function measure(){
    const stored=Number($("passive").value), weeds=Number($("weeds").value);
    const passive=stored-3, reuse=9, mill=16;
    $("uptake").textContent=stored+" kg CO₂e";
    $("stone-result").textContent="Mill 16 · Passive "+passive+" · Reuse 9 kg CO₂e. Mill margin "+sign(mill-Math.max(passive,reuse))+" kg CO₂e per tonne.";
    $("organic").textContent=weeds+"%";
    const recovered=20*(100-weeds)/100;
    $("catch-result").textContent=recovered.toFixed(1)+" kg of dry plastic returned. Difference from skimmer "+sign(recovered-6)+" kg.";
  }
  for(const id of ["passive","weeds"]) $(id).oninput=measure;
  measure();
  if(typeof art==="undefined")return;
  const frames=$("coastal-frames");
  frames.hidden=false;
  const buttons=Array.from(frames.querySelectorAll("button"));
  const words=["The road links homes near a marsh. Water and land meet along a narrow strip.","The shoreline shifts. Where can the wetland move if the road stays fixed?","Water reaches the access corridor. A dry house can still be isolated.","Compare retreat and protection. A replacement route must maintain access and leave space for the marsh."];
  const cover=$("coast").firstElementChild;
  buttons[0].onclick=()=>{
    $("coast").replaceChildren(cover);
    $("coastal-story").textContent="An illustrative coastal settlement. Step through the schematic to see how access can change.";
    buttons.forEach((b,j)=>b.setAttribute("aria-pressed",String(j===0)));
  };
  buttons.slice(1).forEach((button,i)=>button.onclick=()=>{
    $("coast").innerHTML=art.render("moving_shore",i);
    $("coastal-story").textContent=words[i];
    buttons.forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
  });
  buttons[0].click();
})();
