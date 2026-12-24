// PROTOTYPE, throw away.
const $=i=>document.getElementById(i), q=new URLSearchParams(location.search);
const film=await (await fetch('film.json')).json(), info=await (await fetch('media/info.json')).json().catch(()=>({render:40}));
const V={A:['Live, original files','Plays the 4K files straight from the camera.'],B:['Live, small copies',`Plays small copies made once when footage is added. ${info.copies??''}`],C:['Quick render',`Plays a small video made by the export code. Every change means waiting: about ${info.render} seconds for this film.`],D:['Real export','For comparing only: the finished file, made before any changes on this page.']};
const errs={},G=q.get('sync')==='gentle',PRE=.5;let gaps=[];let v=q.get('variant')||'A', sel=0, playing=false, pos=0, order=[], total=0, st, ac, t0=0;
const live=()=>v==='A'||v==='B', file=s=>v==='A'?`media/${s}.orig`:`media/${s}.small.mp4`, clock=s=>`${Math.floor(s/60)}:${(s%60).toFixed(1).padStart(4,'0')}`;
const clear=()=>st={late:[],hitches:0,seeks:0,long:0,frames:0,last:0,drop0:null,max:0}; clear();
function layout(){let at=0;order=film.clips.map((c,i)=>{const d=c.end-c.start,p=film.clips[i-1];let o=0;if(i&&c.tr!=='Cut'){const s=Math.min(d,p.end-p.start);o=s<.4?0:Math.min(.5,s*.25)}at-=o;const r={...c,i,d,o,at};at+=d;return r});total=at;$('seek').max=total;$('len').textContent=clock(total)}
// A pool of players. Each Clip gets one, so the next two Clips are already loaded and waiting on their first frame.
const pool=[0,1,2,3].map(()=>{const e=document.createElement('video');e.playsInline=true;e.preload='auto';$('stage').prepend(e);return{e,clip:-1,key:''}});
const whole=document.createElement('video');whole.playsInline=true;whole.preload='auto';$('stage').prepend(whole);
let mus,mg,fg,buf;
async function audio(){if(ac)return ac.resume();ac=new AudioContext();fg=ac.createGain();fg.connect(ac.destination);mg=ac.createGain();mg.gain.value=0;mg.connect(ac.destination);
 for(const p of pool){p.g=ac.createGain();p.g.gain.value=0;ac.createMediaElementSource(p.e).connect(p.g).connect(fg)}buf=await ac.decodeAudioData(await(await fetch('media/song.wav')).arrayBuffer());await ac.resume()}
function song(on){if(mus){mus.stop();mus=null}if(on&&live()&&ac){mus=ac.createBufferSource();mus.buffer=buf;mus.loop=true;mus.connect(mg);mus.start(0,pos%buf.duration)}}
const slot=c=>pool[c.i%4];
function load(c){const p=slot(c),key=file(c.src)+c.start+'/'+c.i;if(p.key===key)return p;const f=new URL(file(c.src),location).href;p.key=key;p.clip=c.i;p.started=false;p.e.pause();if(p.e.src!==f)p.e.src=f;p.e.playbackRate=1;p.e.currentTime=G&&playing?Math.max(0,c.start-PRE):c.start;return p}
function talk(t){return film.captions.some(k=>{const c=order[k.clip];return c&&!c.mute&&t>=c.at+k.from-.15&&t<Math.min(c.at+k.to,c.at+c.d)+.25})}
function words(t){const open=film.titles[0].text&&t<4,close=t>total-4,T=open?film.titles[0].text:close?film.titles[1].text:'';$('title').hidden=!T;$('title').textContent=T;
 const s=open?t:close?t-(total-4):0;$('title').style.opacity=T?Math.min(1,s/.4,(4-s)/.4):0;
 const k=$('capon').checked&&film.captions.find(k=>{const c=order[k.clip];return !c.mute&&t>=c.at+k.from&&t<c.at+Math.min(k.to,c.d)});$('cap').hidden=!k;if(k)$('cap').textContent=k.text}
function draw(t){
 const act=order.filter(c=>t>=c.at-1e-6&&t<c.at+c.d),cur=act.at(-1);if(!cur)return;
 const want=new Set(act);for(const c of order)if(c.i>cur.i&&c.i<=cur.i+2)want.add(c);
 for(const c of want)load(c);
 const ready=slot(cur).e.readyState>=2&&!slot(cur).e.seeking;
 for(const p of pool){const c=order[p.clip],e=p.e;if(!c)continue;const on=act.includes(c);
  if(on){const w=c.start+(t-c.at);
   if(playing){if(G&&e.paused&&Math.abs(e.currentTime-w)>.08&&!e.seeking)e.currentTime=w;if(e.paused)e.play().catch(x=>{const k=x.name;errs[k]=(errs[k]||0)+1});
    if(!p.started){p.started=true;const due=performance.now()-(t-c.at)*1000;if(e.requestVideoFrameCallback)e.requestVideoFrameCallback(n=>{if(playing&&c.i)st.late.push([c.i,Math.round(n-due)])})}
    if(G){const x=w-e.currentTime;if(Math.abs(x)>1&&!e.seeking){e.currentTime=w;st.seeks++}else{const R=Math.abs(x)>.04?1+Math.max(-.25,Math.min(.25,x)):1;if(Math.abs(e.playbackRate-R)>.02)e.playbackRate=R}}else if(Math.abs(e.currentTime-w)>.15&&!e.seeking){e.currentTime=w;st.seeks++}}
   else if(Math.abs(e.currentTime-w)>.03&&!e.seeking)e.currentTime=w;
   const k=c.o&&t<c.at+c.o?(t-c.at)/c.o:1,n=order[c.i+1],out=n&&n.o&&t>=n.at?(t-n.at)/n.o:0;let op=1,cp='none',tx=0;
   if(k<1){if(c.tr==='Cross dissolve')op=k;if(c.tr==='Fade through black')op=Math.max(0,2*k-1);if(c.tr==='Wipe')cp=`inset(0 0 0 ${(1-k)*100}%)`;if(c.tr==='Slide')tx=(1-k)*100}
   if(out){if(n.tr==='Fade through black')op=Math.max(0,1-2*out);if(n.tr==='Slide')tx=-out*100}
   Object.assign(e.style,{visibility:'visible',zIndex:2+c.i%100?2+act.indexOf(c):2,opacity:op,clipPath:cp,transform:`translateX(${tx}%)`});
   if(p.g)p.g.gain.value=c.mute?0:Math.min(k,1-out)}
  else if(G&&playing&&c.i>cur.i&&t>=c.at-PRE){e.style.visibility='hidden';if(p.g)p.g.gain.value=0;if(e.paused&&!e.seeking)e.play().catch(()=>{})}
  else{ if(!(c.i===cur.i-1&&!ready))e.style.visibility='hidden';else e.style.zIndex=1;if(!e.paused&&(c.i<cur.i-1||ready||c.i>cur.i))e.pause();if(p.g)p.g.gain.value=0}}
 if(playing&&!ready)st.hitches++;
 if(ac&&mg){fg.gain.value=+$('fv').value;const fade=Math.min(1,t/1,(total-t)/1.5),duck=$('dip').checked&&talk(t)?.3:1;mg.gain.setTargetAtTime(+$('mv').value*Math.max(0,fade)*duck,ac.currentTime,duck<1?.05:.2)}
}
function tick(now){
 if(playing){const dt=st.last?now-st.last:0;st.frames++;if(dt>34)st.long++;st.max=Math.max(st.max,dt);
  if(live()){pos=ac.currentTime-t0;if(pos>=total){stop();pos=0;done()}}
  else{pos=whole.currentTime;if(whole.ended){stop();pos=0;done()}}}
 st.last=playing?now:0;
 if(live()){draw(pos);words(pos);whole.style.visibility='hidden'}else{for(const p of pool){p.e.style.visibility='hidden';if(!p.e.paused)p.e.pause()}whole.style.visibility='visible';$('title').hidden=$('cap').hidden=true}
 $('now').textContent=clock(pos);if(document.activeElement!==$('seek')||playing)$('seek').value=pos;requestAnimationFrame(tick)}
function quality(){const es=live()?pool.map(p=>p.e):[whole];return es.reduce((a,e)=>{const x=e.getVideoPlaybackQuality();return[a[0]+x.droppedVideoFrames,a[1]+x.totalVideoFrames]},[0,0])}
let base=[0,0];const stats=()=>{const d=quality(),L=st.late.map(x=>x[1]).sort((a,b)=>a-b);return{variant:v,dropped:d[0]-base[0],shown:d[1]-base[1],clipsStarted:L.length,lateMedianMs:L[L.length>>1]??null,lateWorstMs:L.at(-1)??null,lateAll:st.late,framesHeld:st.hitches,corrections:st.seeks,longFrames:st.long,ua:navigator.userAgent.match(/(Chrome|Version)\/[\d.]+/)?.[0]}};
setInterval(()=>{const s=stats();$('stats').innerHTML=[['Video frames shown',s.shown],['Video frames skipped',s.dropped],['Next Clip late, typical',s.lateMedianMs==null?'-':s.lateMedianMs+' ms'],['Next Clip late, worst',s.lateWorstMs==null?'-':s.lateWorstMs+' ms'],['Screen updates waiting for video',s.framesHeld],['Jumps to stay in time',s.corrections]].map(r=>`<tr><td>${r[0]}<td>${r[1]}`).join('')},300);
let unlocked=false;function unlock(){if(unlocked||!G)return;unlocked=true;for(const p of pool){p.e.play().catch(()=>{});p.e.pause()}}
async function start(){unlock();await audio();if(live()){const c=order.findLast(c=>pos>=c.at);load(c);t0=ac.currentTime-pos;song(true)}else{whole.currentTime=pos;await whole.play()}for(const p of pool)p.started=true;playing=true;$('play').textContent='Pause'}
function stop(){playing=false;song(false);for(const p of pool)p.e.pause();whole.pause();$('play').textContent='Play'}
let finish=null;const done=()=>{if(finish){finish();finish=null}};
function seek(t){pos=Math.max(0,Math.min(total-.05,t));if(live()){for(const p of pool)p.started=true;if(playing){t0=ac.currentTime-pos;song(true)}}else whole.currentTime=pos}
for(const p of pool){let last=0,clip=-1;const f=n=>{const c=order[p.clip],on=playing&&c&&pos>=c.at&&pos<c.at+c.d;if(on&&clip===p.clip&&last&&n-last>100)gaps.push([p.clip,Math.round(n-last)]);last=on?n:0;clip=p.clip;p.e.requestVideoFrameCallback(f)};p.e.requestVideoFrameCallback?.(f)}
$('play').onclick=()=>playing?stop():start();$('seek').oninput=e=>seek(+e.target.value);$('reset').onclick=()=>{clear();base=quality()};
let timer;function changed(){const c=order[sel];layout();for(const p of pool)if(p.clip>=0){const n=order[p.clip];if(n)p.key=''}ui();if(playing&&live()){pos=Math.min(pos,total-.1);t0=ac.currentTime-pos}
 if(v==='C'){stop();let n=info.render;clearInterval(timer);$('wait').hidden=false;const f=()=>{$('wait').textContent=`Updating the preview… ${n} s`;if(n--<=0){clearInterval(timer);$('wait').textContent='A real one would now show your change. (This page pretends to render.)';setTimeout(()=>$('wait').hidden=true,2500)}};f();timer=setInterval(f,1000)}}
function ui(){const c=film.clips[sel];$('cname').textContent=c.name;for(const[k,f]of[['in','start'],['out','end']]){$(k).min=Math.max(0,c._s??=c.start,0)-3;$(k).max=(c._e??=c.end)+3;$(k).value=c[f];$(k+'v').textContent=c[f].toFixed(1)}$('tr').value=c.tr;$('tr').disabled=!sel;$('mute').checked=!!c.mute;
 $('clips').innerHTML='';order.forEach((o,i)=>{const b=document.createElement('button');b.textContent=o.name;b.title=o.name;b.className=i===sel?'on':'';b.onclick=()=>{sel=i;seek(o.at+o.o+.01);ui()};$('clips').append(b)})}
$('in').oninput=e=>{const c=film.clips[sel];c.start=Math.min(+e.target.value,c.end-.5);changed();seek(order[sel].at+order[sel].o)};$('out').oninput=e=>{const c=film.clips[sel];c.end=Math.max(+e.target.value,c.start+.5);changed();seek(order[sel].at+order[sel].d-.05)};
$('tr').onchange=e=>{film.clips[sel].tr=e.target.value;changed();seek(order[sel].at-1);if(live())start()};$('mute').onchange=e=>{film.clips[sel].mute=e.target.checked;changed()};
$('shape').onchange=e=>{$('stage').className=e.target.value;changed()};$('t0').value=film.titles[0].text;$('t0').oninput=e=>{film.titles[0].text=e.target.value;changed()};
film.captions.forEach((k,i)=>{const l=document.createElement('label'),n=document.createElement('input');n.type='text';n.value=k.text;n.setAttribute('aria-label',`Caption ${i+1}`);n.oninput=()=>{k.text=n.value;changed()};l.append(n);$('caps').append(l)});
function pick(k){const was=playing,t=pos;stop();clearInterval(timer);$('wait').hidden=true;v=k;history.replaceState(null,'','?variant='+k);if(!live()){whole.src=k==='C'?'media/quick.mp4':'media/export.mp4'}pos=t;if(!live())whole.currentTime=t;for(const p of pool)p.key='';clear();base=quality();$('about').textContent=V[k][1];[...$('bar').children].forEach(b=>b.className=b.dataset.k===k?'on':'');if(was)start()}
for(const k in V){const b=document.createElement('button');b.dataset.k=k;b.textContent=`${k}. ${V[k][0]}`;b.onclick=()=>pick(k);$('bar').append(b)}
addEventListener('keydown',e=>{if(/INPUT|SELECT|BUTTON/.test(e.target.tagName))return;if(e.key===' '){e.preventDefault();$('play').click()}const i='ABCD'.indexOf(v);if(e.key==='ArrowRight')pick('ABCD'[(i+1)%4]);if(e.key==='ArrowLeft')pick('ABCD'[(i+3)%4])});
layout();ui();pick(v);requestAnimationFrame(tick);window.P={seek,stats,pick,start,stop,get pos(){return pos},total};
// Issue 216: one click plays the film N times, then tries 12 jumps, and saves the numbers.
const M=document.createElement('button'),N=+(q.get('rounds')||3),wait=ms=>new Promise(r=>setTimeout(r,ms));M.id='measure';M.textContent=`Measure: play ${N} times`;$('reset').after(M);
M.onclick=async()=>{unlock();M.disabled=true;for(let r=1;r<=N;r++){M.textContent=`Playing ${r} of ${N}…`;for(const k in errs)delete errs[k];if(playing)stop();seek(0);if(r>1)await wait(2500);clear();gaps=[];base=quality();const end=new Promise(f=>finish=f);await start();await end;const s=stats();
 const jumps=[];if(r===N)for(let n=0;n<12;n++){const t=(n*7.3)%total,a=performance.now();seek(t);await wait(20);const c=order.findLast(c=>t>=c.at),e=slot(c).e;while(e.seeking||e.readyState<2){if(performance.now()-a>5000)break;await wait(4)}jumps.push(Math.round(performance.now()-a));await wait(150)}
 await fetch('/results',{method:'POST',body:JSON.stringify({round:r,sync:G?'gentle':'jump',freezes:gaps.length,freezeMs:gaps.reduce((a,g)=>a+g[1],0),freezeWorst:Math.max(0,...gaps.map(g=>g[1])),...s,jumps,playErrors:{...errs},mediaErrors:pool.map(p=>p.e.error?.message??null),fullUa:navigator.userAgent,hidden:document.hidden})})}M.textContent='Done. Results saved';document.title='DONE'};
