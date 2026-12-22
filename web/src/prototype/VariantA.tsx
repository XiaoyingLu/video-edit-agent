// PROTOTYPE A: keep the four steps. Storyboard is story only; everything else is a track in Edit.
import { useEffect, useState } from "react";
import { ArrowRight, Plus, Trash2, WandSparkles, X } from "lucide-react";
import { length, type FilmState } from "./film";
import { bg, CreatePage, ExportPage, MusicControls, Preview, Redraft, Steps, Trim } from "./shared";

export function VariantA({ state }: { state: FilmState }) {
  const { film, order, total, page, setPage, selection, select } = state;
  const [asking, setAsking] = useState(false);
  useEffect(() => setAsking(false), [film.draft]);
  const place = (at: number, seconds: number) => ({ left: `${at / total * 100}%`, width: `${seconds / total * 100}%` });
  const startOf = (id: string) => order.find(item => item.id === id)?.at ?? 0;
  const title = film.titles.find(item => selection.type === "title" && item.id === selection.id);
  const caption = film.captions.find(item => selection.type === "caption" && item.id === selection.id);
  const chosen = selection.type === "clip" ? film.clips[selection.id] : undefined;
  const edit = (type: "clip" | "music") => () => { setPage("Edit"); select({ type, id: type === "clip" ? order[0].id : "music" }); };
  return <>
    <Steps state={state} pages={[{ page: "Create", hint: "Describe it" }, { page: "Storyboard", hint: "Agree the story" }, { page: "Edit", hint: "Picture, words, sound" }, { page: "Export", hint: "Save the film" }]}/>
    {page === "Create" && <CreatePage state={state} next="Storyboard"/>}
    {page === "Storyboard" && <>
      <div className="story-toolbar"><div><div className="section-title">Your story <span className="count-pill">Draft {film.draft}</span></div><p className="section-subtitle">The order of events. Titles, captions and music come next, in Edit.</p></div>
        <div className="toolbar-actions"><button className="secondary-button" onClick={() => setAsking(true)}><WandSparkles size={14}/> New draft</button><button className="primary-button" onClick={() => setPage("Edit")}>Continue to edit <ArrowRight size={15}/></button></div></div>
      <div className="pt-columns">{film.beats.map((beat, i) => <section key={beat.id} className="panel pt-beat"><small>PART {i + 1}</small><h3>{beat.name}</h3><p>{beat.why}</p>
        {beat.clipIds.map(id => <div key={id} className="pt-thumb" style={bg(film.clips[id].image)}><b>{film.clips[id].name}</b><span>{length(film.clips[id])}s</span></div>)}</section>)}</div>
      {asking && <div className="pt-modal" onClick={() => setAsking(false)}><section className="panel" onClick={e => e.stopPropagation()}><div className="pt-row pt-between"><h2>Ask for a new draft</h2><button className="icon-button" aria-label="Close" onClick={() => setAsking(false)}><X size={16}/></button></div><Redraft state={state}/></section></div>}
      {state.canUndoDraft && <button className="pt-link" onClick={state.undoDraft}>Go back to the last draft</button>}
    </>}
    {page === "Edit" && <>
      <div className="editor-layout"><Preview state={state} onPick={(type, id) => select({ type, id })}/>
        <section className="edit-inspector"><div className="inspector-heading"><span>{selection.type.toUpperCase()}</span></div>
          {title && <div className="pt-stack"><label className="field-label">{title.kind.toUpperCase()} TITLE</label><input className="text-input" value={title.text} onChange={e => state.setTitle(title.id, e.target.value)}/><p className="pt-note">Appears on “{film.clips[title.clipId].name}”.</p><button className="full-secondary" onClick={() => state.removeTitle(title.id)}><Trash2 size={14}/> Remove title</button></div>}
          {caption && <div className="pt-stack"><label className="field-label">WHAT WAS SAID</label><textarea className="brief-input" value={caption.text} onChange={e => state.setCaption(caption.id, e.target.value)}/><label className="pt-check"><input type="checkbox" checked={film.captionsOn} onChange={e => state.patch({ captionsOn: e.target.checked })}/> Show captions</label></div>}
          {selection.type === "music" && <MusicControls state={state}/>}
          {chosen && <div className="pt-stack"><h3>{chosen.name}</h3><Trim state={state} id={chosen.id}/><button className="full-secondary" onClick={() => state.addTitle(chosen.id)}><Plus size={14}/> Add a title here</button></div>}
        </section></div>
      <div className="timeline-panel pt-tracks">
        <div className="pt-track"><span>Titles</span><div>{film.titles.map(item => <button key={item.id} className={`pt-block title ${title?.id === item.id ? "on" : ""}`} style={place(startOf(item.clipId), 3.2)} onClick={() => select({ type: "title", id: item.id })}>{item.text}</button>)}</div></div>
        <div className="pt-track tall"><span>Clips</span><div>{order.map(item => <button key={item.id} className={`pt-block clip ${chosen?.id === item.id ? "on" : ""}`} style={{ ...bg(item.image), ...place(item.at, length(item)) }} onClick={() => select({ type: "clip", id: item.id })}>{item.name}</button>)}</div></div>
        <div className={"pt-track " + (film.captionsOn ? "" : "off")}><span>Captions</span><div>{film.captions.map(item => <button key={item.id} className={`pt-block caption ${caption?.id === item.id ? "on" : ""}`} style={place(startOf(item.clipId) + item.from, item.to - item.from)} onClick={() => select({ type: "caption", id: item.id })}>{item.text}</button>)}</div></div>
        <div className="pt-track"><span>Music</span><div><button className={`pt-block music ${film.music ? "" : "empty"} ${selection.type === "music" ? "on" : ""}`} style={{ left: 0, width: "100%" }} onClick={() => select({ type: "music", id: "music" })}>{film.music ? film.music.name : "+ Add music"}</button></div></div>
        <div className="pt-playhead"><i style={{ left: `${Math.min(100, state.time / total * 100)}%` }}/></div>
      </div></>}
    {page === "Export" && <ExportPage state={state} where={[{ label: "Clips", go: edit("clip") }, { label: "Music", go: edit("music") }, { label: "Titles", go: () => { setPage("Edit"); if (film.titles[0]) select({ type: "title", id: film.titles[0].id }); } }, { label: "Captions", go: () => { setPage("Edit"); select({ type: "caption", id: film.captions[0].id }); } }]}/>}
  </>;
}
