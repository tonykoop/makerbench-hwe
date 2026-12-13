(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  let route=0;
  const buttons=[...document.querySelectorAll("[data-route]")];
  const length=points=>points.slice(1).reduce((s,[x,y],i)=>s+Math.hypot(x-points[i][0],y-points[i][1]),0);
  const distance=([x,y],[a,b],[c,d])=>{
    const t=Math.max(0,Math.min(1,((x-a)*(c-a)+(y-b)*(d-b))/((c-a)**2+(d-b)**2)));
    return Math.hypot(x-a-t*(c-a),y-b-t*(d-b));
  };
  function update(){
    const both=$("layer").value, post=[480,$("moved").checked?180:94];
    const line=route===2?[[105,180],[392,180],[452,240],[508,240],[568,180],[655,180]]:[[105,180],[655,180]];
    const hits=line.slice(1).some((p,i)=>distance(post,line[i],p)<=45);
    const front=route===0?[[110,269]]:[[110,137],[226,269]];
    const short=front.some(([a,b])=>a<=180&&b>=180);
    $("audio").setAttribute("d","M"+line.join("L"));
    $("signal").setAttribute("d",front.map(([a,b])=>"M300 "+a+"V"+b).join(""));
    $("boss").setAttribute("transform","translate("+post+")");
    $("face").setAttribute("visibility",both==="back"?"hidden":"visible");
    $("back-trace").setAttribute("visibility",route&&both!=="front"?"visible":"hidden");
    $("vias").setAttribute("visibility",route?"visible":"hidden");
    $("fault").setAttribute("visibility",(short||hits)&&both!=="back"?"visible":"hidden");
    $("fault").setAttribute("transform","translate("+(short?"300 180":post)+")");
    $("nets").textContent=short?"Short":"Separated";
    $("clearance").textContent=hits?"Post conflict":"Clear";
    $("length").textContent=(route?"2 vias":"0 vias")+" · "+Math.round((length(line)/550-1)*100)+"% extra J1–J2 length";
    $("verdict").textContent=short&&hits?"The front traces short together and the post blocks the amber trace. Change layers, then detour around the post.":short?"Both signals meet on the same layer. Change layers to keep the nets separate.":
      hits?"The traces are electrically separate, but the post obstructs the amber trace. Try the detour.":route===1?"Both illustrated checks clear. Move the enclosure post to test the revision.":
      "Both illustrated checks clear. The longer path makes room for the post.";
    buttons.forEach((b,i)=>b.setAttribute("aria-pressed",String(i===route)));
  }
  buttons.forEach((b,i)=>b.onclick=()=>{route=i;update();});
  $("moved").onchange=$("layer").onchange=update;
  update();
})();
