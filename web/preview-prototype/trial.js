// PROTOTYPE, throw away. The film's clock follows the video on screen, so the picture never jumps to catch up.
const $=i=>document.getElementById(i),q=new URLSearchParams(location.search),wait=ms=>new Promise(r=>setTimeout(r,ms));
const FILES=q.get('files')||'orig',N=+(q.get('players')||2),WEB=q.get('audio')==='web',ROUNDS=+(q.get('rounds')||3),LEAD=+(q.get('lead')||.15);
const film=await(await fetch('film.json')).json(),url=s=>FILES==='orig'?`media/${s}.orig`:`media/${s}.small.mp4`,clock=s=>`${Math.floor(s/60)}:${(s%60).toFixed(1).padStart(4,'0')}`;
let total=0;const order=film.clips.map((c,i)=>{const d=c.end-c.start,p=film.clips[i-1];let o=0;if(i&&c.tr!=='Cut'){const s=Math.min(d,p.end-p.start);o=s<.4?0:Math.min(.5,s*.25)}const r={...c,i,d,o,at:total-o};total=r.at+d;return r});
$('seek').max=total;$('len').textContent=clock(total);
let cur=0,playing=false,pos=0,ac,st,finish=null;const clear=()=>st={freezes:[],late:[],skipped:[],holds:0,errors:{}};clear();
const pool=Array.from({length:N},()=>{const e=document.createElement('video');e.playsInline=true;e.preload='auto';$('stage').prepend(e);const p={e,clip:-1,src:'',going:false,live:false,last:0};
 const f=n=>{const on=playing&&p.clip===cur;if(p.going&&!p.live&&e.currentTime>order[p.clip].start)p.live=true;if(on&&p.last&&n-p.last>100)st.freezes.push([p.clip,Math.round(n-p.last)]);p.last=on?n:0;e.requestVideoFrameCallback(f)};e.requestVideoFrameCallback(f);return p});
const music=new Audio('media/song.wav');music.loop=true;
const at=i=>pool.find(p=>p.clip===i),vol=(p,v)=>{if(p.g)p.g.gain.value=v;else if(Math.abs(p.e.volume-v)>.01)p.e.volume=v};
function assign(i,time){const c=order[i];if(!c)return;let p=at(i);if(!p){const keep=[cur,cur+1,cur+2].slice(0,N),free=pool.filter(p=>!keep.includes(p.clip));p=free.find(p=>p.src===c.src)||free[0];if(!p)return;p.e.pause();p.clip=i;p.going=p.live=false;p.last=0;vol(p,0);p.e.style.opacity=0;if(p.src!==c.src){p.src=c.src;p.e.src=url(c.src)}p.e.currentTime=time??c.start}else if(time!=null)p.e.currentTime=time;return p}
const ahead=()=>{for(let k=1;k<N&&k<3;k++)assign(cur+k)};
function go(p){p.going=true;p.asked=performance.now();p.e.play().catch(x=>st.errors[x.name]=(st.errors[x.name]||0)+1)}
function show(p,op=1,z=1,cp='none',tx=0){Object.assign(p.e.style,{opacity:op,zIndex:z,clipPath:cp,transform:`translateX(${tx}%)`})}
function words(t){const o=t<4,z=t>total-4,T=o?film.titles[0].text:z?film.titles[1].text:'';$('title').hidden=!T;$('title').textContent=T;const s=o?t:z?t-(total-4):0;$('title').style.opacity=T?Math.min(1,s/.4,Math.max(0,4-s)/.4):0;
 const k=film.captions.find(k=>{const c=order[k.clip];return t>=c.at+k.from&&t<c.at+Math.min(k.to,c.d)});$('cap').hidden=!k;if(k)$('cap').textContent=k.text;return!!k}
function promote(n){const old=at(cur),c=order[n.clip];st.late.push([n.clip,Math.round((pos-c.at-c.o)*1000)]);st.skipped.push(Math.round((n.e.currentTime-c.start-c.o)*1000));cur=n.clip;show(n);vol(n,.8);old.e.pause();old.clip=-1;old.going=false;show(old,0,0);ahead()}
function tick(){
 const p=at(cur),c=order[cur],n=at(cur+1),nc=order[cur+1];
 if(p&&playing){pos=c.at+(p.e.currentTime-c.start);
  if(nc&&n){if(!n.going&&pos>=nc.at-LEAD&&n.e.readyState>=2&&!n.e.seeking)go(n);
   if(n.live&&pos>=nc.at-.02){if(!nc.o)promote(n);else{const k=Math.min(1,Math.max(0,(n.e.currentTime-nc.start)/nc.o));let a=1,cp='none',x=0,out=1;
     if(nc.tr==='Cross dissolve')a=k;if(nc.tr==='Fade through black'){a=Math.max(0,2*k-1);out=Math.max(0,1-2*k)}if(nc.tr==='Wipe')cp=`inset(0 0 0 ${(1-k)*100}%)`;if(nc.tr==='Slide')x=(1-k)*100;
     show(p,out,1,'none',nc.tr==='Slide'?-k*100:0);show(n,a,2,cp,x);vol(p,.8*(1-k));vol(n,.8*k);if(k>=1)promote(n)}}
   else if(pos>c.at+c.d+.2&&!p.e.paused){p.e.pause();st.holds++}}
  else if(!nc&&pos>=total-.02){stop();const f=finish;finish=null;f?.()}}
 const talk=words(pos);music.volume=.35*Math.max(0,Math.min(1,pos+.05,(total-pos)/1.5))*(talk?.3:1);
 $('now').textContent=clock(pos);if(playing)$('seek').value=pos;requestAnimationFrame(tick)}
let ready=false;function unlock(){if(ready)return;ready=true;for(const p of pool){p.e.play().catch(()=>{});p.e.pause()}if(WEB){ac=new AudioContext();for(const p of pool){p.g=ac.createGain();p.g.gain.value=0;ac.createMediaElementSource(p.e).connect(p.g).connect(ac.destination)}ac.resume()}}
function start(){unlock();const p=at(cur);show(p);vol(p,.8);playing=true;go(p);music.currentTime=pos%music.duration||0;music.play().catch(()=>{});$('play').textContent='Pause'}
function stop(){playing=false;for(const p of pool){p.e.pause();p.going=false;p.last=0}music.pause();$('play').textContent='Play'}
async function seek(t){const was=playing;if(was)stop();t=Math.max(0,Math.min(total-.05,t));const c=order.findLast(c=>t>=c.at);for(const p of pool)if(p.clip!==c.i){show(p,0,0);vol(p,0)}cur=c.i;const p=assign(c.i,c.start+t-c.at);pos=t;show(p);
 for(const x of pool)if(x!==p&&x.clip===c.i+1){x.live=false;x.e.currentTime=order[x.clip].start}await wait(5);const a=performance.now();while((p.e.seeking||p.e.readyState<2)&&performance.now()-a<5000)await wait(4);ahead();if(was)start()}
$('play').onclick=()=>playing?stop():start();$('seek').oninput=e=>seek(+e.target.value);
const M=$('measure');M.textContent=`Measure: play ${ROUNDS} times`;
M.onclick=async()=>{M.disabled=true;unlock();$('out').textContent='';for(let r=1;r<=ROUNDS;r++){M.textContent=`Playing ${r} of ${ROUNDS}…`;await seek(0);await wait(r>1?1500:300);clear();const a=performance.now(),end=new Promise(f=>finish=f);start();await end;const took=(performance.now()-a)/1000;
 const jumps=[];if(r===ROUNDS)for(let n=0;n<12;n++){const a=performance.now();await seek((n*7.3)%total);jumps.push(Math.round(performance.now()-a));await wait(150)}
 const f=st.freezes.map(x=>x[1]),d={trial:'two-clock',files:FILES,players:N,audio:WEB?'web':'el',round:r,took:+took.toFixed(2),film:+total.toFixed(2),freezes:f.length,freezeMs:f.reduce((a,b)=>a+b,0),freezeWorst:Math.max(0,...f),freezeAll:st.freezes,late:st.late,startSkippedMs:st.skipped,holds:st.holds,jumps,errors:st.errors,mediaErrors:pool.map(p=>p.e.error?.message??null),ua:navigator.userAgent.match(/(Chrome|Version)\/[\d.]+/)?.[0]};
 $('out').textContent+=`Play ${r}: ${d.freezes} pauses over 0.1 s, ${(d.freezeMs/1000).toFixed(1)} s in all, longest ${(d.freezeWorst/1000).toFixed(2)} s. Took ${d.took} s for a ${d.film} s film.\n`;await fetch('/results',{method:'POST',body:JSON.stringify(d)})}M.textContent='Done. Results saved';document.title='DONE'};
for(const[l,h]of[['Original files','files=orig'],['Small copies','files=small'],['Originals, Safari audio mixing','files=orig&audio=web']]){const a=document.createElement('a');a.href='?'+h;a.textContent=l;const u=new URLSearchParams(h);a.className=u.get('files')===FILES&&(u.get('audio')==='web')===WEB?'on':'';$('bar').append(a)}
assign(0);show(pool[0]);ahead();requestAnimationFrame(tick);window.T={get pos(){return pos},get cur(){return cur},pool};
