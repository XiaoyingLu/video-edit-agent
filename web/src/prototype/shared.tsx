// PROTOTYPE, throw away. Pieces every layout needs. The layouts themselves share nothing.
import { useRef, useState } from "react";
import { ArrowRight, Check, Download, ListMusic, Pause, Play, Plus, Trash2, Undo2, WandSparkles } from "lucide-react";
import { clock, type FilmState, type Page } from "./film";

export const bg = (url: string) => ({ backgroundImage: `linear-gradient(0deg,rgba(0,0,0,.5),transparent 70%),url(${url})` });

export function Steps({ state, pages }: { state: FilmState; pages: { page: Page; hint: string }[] }) {
  const current = pages.findIndex(item => item.page === state.page);
  return <nav className="stepper">{pages.map((item, i) => <button key={item.page} className={`step ${i === current ? "current" : i < current ? "complete" : ""}`} onClick={() => state.setPage(item.page)}>
    <span className="step-icon">{i < current ? <Check size={15}/> : i + 1}</span><span className="step-copy"><b>{item.page}</b><small>{item.hint}</small></span></button>)}</nav>;
}

export function Preview({ state, onPick }: { state: FilmState; onPick?: (type: "title" | "caption", id: string) => void }) {
  const { now, liveTitle, liveCaption, playing } = state;
  return <div className="preview-panel">
    <div className="pt-screen" style={{ backgroundImage: `url(${now.image})` }}>
      {liveTitle && <button className={"pt-title-on " + liveTitle.kind.toLowerCase()} onClick={() => onPick?.("title", liveTitle.id)}>{liveTitle.text}</button>}
      {liveCaption && <button className="pt-caption-on" onClick={() => onPick?.("caption", liveCaption.id)}>{liveCaption.text}</button>}
    </div>
    <div className="player-controls"><button aria-label={playing ? "Pause" : "Play"} onClick={() => state.setPlaying(!playing)}>{playing ? <Pause size={16}/> : <Play size={16} fill="currentColor"/>}</button><span>{clock(state.time)}</span>
      <input className="pt-scrub" aria-label="Position in film" type="range" min={0} max={state.total} step={0.1} value={Math.min(state.time, state.total)} onChange={e => state.setTime(Number(e.target.value))}/><span>{clock(state.total)}</span></div>
  </div>;
}

export function MusicControls({ state }: { state: FilmState }) {
  const { film, setMusic, patch } = state;
  const input = useRef<HTMLInputElement>(null);
  if (!film.music) return <div className="pt-drop">
    <ListMusic size={20}/><b>Add your music</b><span>A song or sound file from this computer</span>
    <div className="pt-row"><button className="primary-button" onClick={() => input.current?.click()}><Plus size={14}/> Choose a file</button><button className="secondary-button" onClick={() => setMusic({ name: "morning-walk.mp3", volume: 60 })}>Use a pretend file</button></div>
    <input ref={input} hidden type="file" accept="audio/*" onChange={e => { const file = e.target.files?.[0]; if (file) setMusic({ name: file.name, volume: 60 }); }}/></div>;
  const music = film.music;
  return <div className="pt-stack">
    <div className="pt-file"><ListMusic size={16}/><b>{music.name}</b><button className="tiny-action" aria-label="Remove music" onClick={() => setMusic(null)}><Trash2 size={14}/></button></div>
    <label className="pt-slider">Music <input type="range" value={music.volume} onChange={e => setMusic({ ...music, volume: Number(e.target.value) })}/><span>{music.volume}%</span></label>
    <label className="pt-slider">Footage sound <input type="range" value={film.footageVolume} onChange={e => patch({ footageVolume: Number(e.target.value) })}/><span>{film.footageVolume}%</span></label></div>;
}

export function Redraft({ state }: { state: FilmState }) {
  return <div className="pt-stack">
    <textarea className="brief-input" aria-label="What is the story?" value={state.film.brief} onChange={e => state.patch({ brief: e.target.value })}/>
    <p className="pt-note">A new draft rearranges your clips and rewrites the titles. Your music and caption corrections stay. You can go back to this draft.</p>
    <div className="pt-row"><button className="primary-button" disabled={state.drafting} onClick={state.newDraft}><WandSparkles size={14}/> {state.drafting ? "Making a new draft…" : "Make a new draft"}</button>
      {state.canUndoDraft && <button className="secondary-button" onClick={state.undoDraft}><Undo2 size={14}/> Go back to the last draft</button>}</div></div>;
}

export function Trim({ state, id }: { state: FilmState; id: string }) {
  const item = state.film.clips[id];
  return <div className="trim-fields">
    <label><span>IN</span><input type="number" step={0.5} min={0} max={item.end - 1} value={item.start} onChange={e => state.trim(id, { start: Math.min(Number(e.target.value), item.end - 1) })}/><small>sec</small></label>
    <label><span>OUT</span><input type="number" step={0.5} min={item.start + 1} value={item.end} onChange={e => state.trim(id, { end: Math.max(Number(e.target.value), item.start + 1) })}/><small>sec</small></label></div>;
}

export function CreatePage({ state, next, music }: { state: FilmState; next: Page; music?: boolean }) {
  return <section className="panel create-panel pt-narrow"><div className="panel-heading"><div><h2>Let's make something memorable</h2><p>The AI makes a full first draft. You change whatever you like.</p></div></div>
    <label className="field-label">WHAT'S THE STORY?</label><textarea className="brief-input" value={state.film.brief} onChange={e => state.patch({ brief: e.target.value })}/>
    <label className="field-label">FOOTAGE</label><div className="dropzone"><div className="upload-icon"><Check size={18}/></div><div><b>5 videos added</b><p>Sample footage for this prototype</p></div></div>
    {music && <><label className="field-label">MUSIC (OPTIONAL)</label><MusicControls state={state}/></>}
    <div className="panel-footer"><span/><button className="primary-button" onClick={() => state.setPage(next)}>Make my first draft <ArrowRight size={15}/></button></div></section>;
}

export function ExportPage({ state, where }: { state: FilmState; where: { label: string; go: () => void }[] }) {
  const { film } = state;
  const [asked, setAsked] = useState(false);
  const facts = [`${state.order.length} clips, ${clock(state.total)}`, film.music ? film.music.name : "No music", `${film.titles.length} titles`, film.captionsOn ? `${film.captions.length} captions shown` : "Captions off"];
  return <div className="export-layout"><Preview state={state}/><section className="export-settings"><h2>What's in your film</h2>
    {where.map((item, i) => <div className="pt-fact" key={item.label}><span><b>{item.label}</b>{facts[i]}</span><button className="secondary-button" onClick={item.go}>Change</button></div>)}
    <label className="pt-check"><input type="checkbox" checked={film.captionsOn} onChange={e => state.patch({ captionsOn: e.target.checked })}/> Show captions in the video</label>
    <button className="primary-button export-button" onClick={() => setAsked(true)}><Download size={15}/> Export MP4</button>{asked && <p className="pt-note">Prototype: nothing is exported.</p>}</section></div>;
}
