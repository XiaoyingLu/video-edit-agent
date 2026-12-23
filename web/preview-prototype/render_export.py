import sys,json,subprocess,time
sys.path.insert(0,'/repo/src')
from pathlib import Path
from video_edit_agent.rendering.shot_renderer import _build_shot_render_command as build
from video_edit_agent.editing.web_transitions import plan_transitions
import inspect
from video_edit_agent.rendering import shot_renderer as s
F=json.load(open('/proto/film.json')); C=F['clips']
tr=plan_transitions([(c['end']-c['start'],c['tr']) for c in C]); T=s.TitleOverlay
print(tr); 
if len(sys.argv)<2: print(list(T.model_fields)); raise SystemExit
total=sum(c['end']-c['start'] for c in C)-sum(o for _,o in tr); at=[];p=0
for c,(_,o) in zip(C,tr): p-=o; at.append(p); p+=c['end']-c['start']
def t(i,a,b,x,**k): return T.model_validate(dict(overlay_id=f'o{i}',text=x,start_seconds=a,end_seconds=b,decision='approved')|k)
ov=[t(1,0,4,F['titles'][0]['text'],placement='center'),t(2,total-4,total,F['titles'][1]['text'],placement='center')]
ov+=[t(i+3,at[k['clip']]+k['from'],at[k['clip']]+k['to'],k['text'],placement='bottom',style='minimal') for i,k in enumerate(F['captions'])]
def go(name,src,w,h,quick):
    cl=[(src(i,c)[0],0.0,c['end']-c['start'],True,n,o) for i,(c,(n,o)) in enumerate(zip(C,tr))]
    cmd=build('ffmpeg',cl,Path(name),w,h,title_overlays=ov,music_path=Path('/m/long.wav'),music_volume=.35,music_ducking='duck' in sys.argv)
    out=[];n=0
    for x in cmd:
        if x=='-i' and n<len(C): out+=['-ss',str(src(n,C[n])[1]),'-t',str(C[n]['end']-C[n]['start']+.2)]; n+=1
        out.append(x)
    if not quick: out[out.index('medium')]='superfast'
    if quick: out[out.index('medium')]='ultrafast'; out[out.index('20')]='28'
    a=time.time(); r=subprocess.run(out,capture_output=True,text=True); print(name,'exit',r.returncode,round(time.time()-a,1),'s',r.stderr[-600:] if r.returncode else '',flush=True)
if sys.argv[1]=='quick': go('/m/quick.mp4',lambda i,c:(Path(f"/m/{c['src']}.small.mp4"),c['start']),640,360,True)
else: go('/m/export.mp4',lambda i,c:(Path(f'/pv/clips/{i}.mov'),0),1280,720,False)
