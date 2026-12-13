// Original schematic illustrations. All coordinates are display pixels.
const art = (() => {
  const ink = "#153940", sea = "#258d9e", jade = "#31796b", coral = "#ef7446",
    cream = "#fff2c3", gold = "#f9bb59", foam = "#d7f5eb", slate = "#487078";
  const many = (n, draw) => Array.from({length:n}, (_, i) => draw(i)).join("");
  const box = (x,y,w,h,c,r=0) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}" rx="${r}"/>`;
  const dot = (x,y,r,c) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
  const path = (d,c) => `<path d="${d}" fill="${c}"/>`;
  const line = (d,c,w=3) => `<path d="${d}" fill="none" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
  const at = (x,y,s,body) => `<g transform="translate(${x} ${y}) scale(${s})">${body}</g>`;
  const pine = (x,y,s,c) => at(x,y,s,box(-3,-26,6,26,ink)+path("M0 -92L-20 -52H-12L-29 -30H-19L-34 -10H34L19 -30H29L12 -52H20Z",c));
  const grass = (x,y) => at(x,y,1,line("M0 0l-8 -13M1 0l2 -19M5 0l8 -9",jade));
  const sky = () => box(0,0,800,300,"#bfe6e1")+dot(566,59,39,cream)
    +path("M0 90L66 72 150 81 291 16 389 68 439 51 565 99 729 28 800 61V230H0Z","#98c9be")
    +path("M210 54L291 16 345 45 300 35 281 47 272 37Z","#e4f2de")
    +path("M0 44Q135 44 290 130Q366 137 498 97T800 64V240H0Z","#69a99c")
    +many(20,i=>pine(42*i,170+10*Math.sin(i),.4+(i%5)*.1,"#508f81"))
    +line("M368 31q6 -2 10 5q3 -7 10 -7M399 18q4 0 6 4q2 -5 6 -5",slate,2);
  const ripples = (x,y,n) => many(n,i=>line(`M${x+i*57%145} ${y+i*17%75}h${9+i%5*5}`,"#96e2de",2));
  const crate = (x,y) => box(x,y,40,40,coral,4)+line(`M${x+7} ${y+7}l26 26m0 -26l-26 26`,cream,4);
  const grid = () => box(0,0,800,300,"#1b414a")
    +many(21,i=>line(`M${i*40} 0v300M0 ${i*40}h800`,"#27505a",1));
  const deck = () => sky()+box(0,210,800,90,"#7bae81")+box(0,237,800,63,jade)
    +many(7,i=>grass(12+i*124,229));
  const panels = {
    two_way_crossing(f) {
      const swell = [0,24,54,12][f];
      return sky()+box(0,164,800,136,"#8eaf71")
        +path("M0 101L184 127 290 227 0 289ZM800 104L618 123 511 219 800 253Z",jade)
        +many(5,i=>pine(19+38*i,120+(i%2)*11,.92+i%3*.15,ink)+pine(788-30*i,120,1.24-i%3*.15,jade))
        +path("M0 111H800V222H628V198Q628 133 514 133H286Q172 133 172 198V222H0Z",ink)
        +path("M0 102H800V225H665V195Q665 122 537 122H263Q135 122 135 195V225H0Z","#718789")
        +box(0,94,800,12,ink)+box(0,106,800,5,"#d1c8a7")
        +many(19,i=>box(12+43*i,79,5,15,slate))+box(0,78,800,4,slate)
        +at(426+f*57,94,1,path("M-34 -6V-19H-13L-6 -31H17L27 -19H34V-6Z",coral)
          +path("M-8 -19L-3 -28H14L21 -19Z",ink)+dot(-21,-6,7,ink)+dot(20,-6,7,ink))
        +path("M0 178L121 185 260 213 460 187 680 198 800 168V300H0Z","#a9bd74")
        +path("M360 167Q588 171 572 205T800 275V300H613Q450 247 486 211T360 167Z","#f3d598")
        +path(`M327 ${164-swell*.35} Q265 180 ${240-swell} 212 T${60-swell} 300 H${416+swell*3} Q${527+swell} 222 ${438+swell} 190 T327 ${164-swell*.35}Z`,sea)
        +path(`M330 170Q324 214 236 246L170 300H${292+swell}Q${472+swell} 213 330 170Z`,"#40b4ba")
        +ripples(266,188+f,10)+ripples(191,252,9)
        +many(4,i=>grass(43+i*34,217+i%2*21)+grass(657+i*38,206+i%2*12))
        +at(652-f*23,256-f*12,.88,path("M-35 -42L-35 -56 -26 -49 -16 -58 -20 -44 -10 -34 21 -34 35 -43 29 -30 27 -3H22L17 -18 -7 -18 -12 -3H-17L-20 -27 -29 -38 -44 -36Z",ink))
        +pine(14,288,1.48,ink)+pine(765,257,1.12,ink)
        +path("M0 254L32 239 91 266 151 300H0ZM800 258L756 267 729 300H800Z",jade);
    },
    moving_shore(f) {
      const x=225+f*65;
      return sky()+path("M0 211L800 117V300H0Z","#b7be78")
        +line("M260 239L800 149",slate,14)
        +many(4,i=>at(330+i*115,210-i*19,1,box(-25,-38,50,38,cream)+path("M-36 -38L0 -67 36 -38Z",coral)+box(-8,-23,16,23,ink)))
        +path(`M0 165H${x-100}L${x+150} 300H0Z`,sea)+ripples(14,192,14)
        +many(9,i=>grass(x-73+i*28,172+i*15));
    },
    rubble_lifeline(f) {
      const x=[110,304,639,639][f];
      return grid()+line("M100 150H700","#55868d",68)+line("M100 150H700",foam)
        +many(4,i=>box(202+i*113,0,51,85+(i===2&&f?46:0),jade,8)+box(202+i*113,210,51,90,jade,8))
        +box(66,92,22,116,foam,5)+box(709,92,22,116,foam,5)+box(x,127,50,46,coral,6)
        +dot(x+25,150,10,cream)+(f===3?line("M110 150H452M135 133L110 150 135 167",gold,8):"");
    },
    fire_below(f) {
      return grid()+many(16,i=>{
        const n=(i*5+(i>=8?f:f===0?0:f-1)*3)%7;
        return at(81+i%8*81,55+Math.floor(i/8)*111,1,box(0,0,70,70,[slate,sea,jade,gold,coral,"#d85a38",cream][n],9)
          +dot(35,35,8+n*2,ink));
      })+line("M78 145H722",foam,2);
    },
    last_voyage(f) {
      return sky()+box(0,212,800,88,sea)+ripples(530,224,11)
        +path("M40 162H492L451 225H102Z",ink)+box(86,101,102,61,cream)+box(99,117,71,22,slate)
        +box(605,162,195,59,"#9a775c")+crate(232,122)+crate(286,122)
        +crate([355,430,538,650][f],[122,78,78,122][f])+(f>=2?box(331,88,13,74,slate):"");
    },
    second_growth_reserve(f) {
      return deck()+line("M142 235V115L315 43 486 115V235M142 115H486M315 43V115",ink,15)
        +many([5,3,3,3][f],i=>box(573,210-23*i,154,18,i===1&&f>1?gold:coral,3))
        +box(265,119,100,16,slate)+line(`M315 135v${f==3?54:28}`,ink,5)+box(283,f===3?178:158,64,40,gold);
    },
    folding_hall_transfer(f) {
      const dx=[0,58,117,-97][f];
      return grid()+path(`M${400-dx} 18L${185+dx} 239H${615+dx}Z`,"#968351")
        +box(156,236,488,15,foam)+box(258+dx,230,284,14,ink)
        +line("M240 229V119L400 72 560 119V229",foam,7)+path("M210 126L400 64 590 126Z",coral)+dot(400-dx,18,14,gold);
    },
    robot_olympics_transfer(f) {
      return deck()+box(43,211,715,10,ink)+crate(f===0?440:662,171)
        +at([110,110,506,299][f],190,1,box(-50,-47,100,47,coral,8)+box(-23,-74,46,32,ink,9)+dot(-8,-58,5,cream)+dot(8,-58,5,cream)+dot(-30,0,21,ink)+dot(30,0,21,ink));
    },
    onehand_release(f) {
      return grid()+box(101,192,598,39,slate,6)+box(130,154+[0,0,18,-16][f],540,24,gold,5)
        +many(2,i=>line(`M${158+486*i} 116v115`,cream,3))
        +at(f?590:226,f<2?142:90,1,box(-27,-148,54,151,sea,10)+dot(0,0,13,coral));
    },
    self_repair_reserve(f) {
      return grid()+many(2,i=>box(63,103+90*i,674,17,foam)+box(115,121+90*i,570,6,sea))
        +many(11,i=>dot(77+i*60+f*11,159,13,gold))+box(334,25,132,60,slate,8)
        +box(365,85,70,54,coral)+(f?box(256,98,45,34,ink):"")+(f===3?box(554,189,41,36,ink):"");
    },
    dark_sky_sliding_patch(f) {
      return grid()+many(3,i=>at(180+220*i,76,1,path("M0 0L-94 151H94Z","#937e47")+dot(0,0,19,gold)
        +box(-65+[0,-60,55,20][f],151,130,24,foam,3)));
    },
    windsong_weak_attack(f) {
      const n=[2,6,5,1][f];
      return grid()+many(5,i=>at(237+i*82,251,1,box(0,-115-i*23,49,115+i*23,sea,7)
        +box(0,-115-i*23,49,10,cream,3)+dot(25,-55,11,ink)))
        +many(n,i=>line(`M${41+i*7} ${64+i*25}h${90+n*9}q26 0 14 -18`,foam,4));
    }
  };
  function render(id,frame,thumbnail=false) {
    return `<svg viewBox="${thumbnail?'250 0 300 300':'0 0 800 300'}" aria-hidden="true">${panels[id](frame)}</svg>`;
  }
  return {render};
})();
