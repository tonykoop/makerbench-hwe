(() => {
 const q=document.getElementById("match-query"), area=document.getElementById("matchup-results");
 if(!q||!area)return;
 function filter(){
   const list=area.querySelectorAll("article"), term=q.value.trim().toLowerCase();
   let n=0;
   for(const a of list){a.hidden=!a.textContent.toLowerCase().includes(term);if(!a.hidden)n++;}
   document.getElementById("match-count").textContent=n+" of "+list.length+" archived comparisons";
 }
 q.oninput=filter;
 new MutationObserver(filter).observe(area,{childList:true});
 filter();
})();
