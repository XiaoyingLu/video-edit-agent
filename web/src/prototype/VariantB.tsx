// PROTOTYPE B: Storyboard and Edit become one workspace. A tool rail opens one job at a time beside a large preview.
import { useState } from "react";
import { Captions, Film as FilmIcon, ListMusic, Plus, Sparkles, Trash2, Type } from "lucide-react";
import { clock, length, type FilmState } from "./film";
import { bg, CreatePage, ExportPage, MusicControls, Preview, Redraft, Steps, Trim } from "./shared";

const tools = [["Story", Sparkles], ["Clips", FilmIcon], ["Music", ListMusic], ["Titles", Type], ["Captions", Captions]] as const;
type Tool = typeof tools[number][0];

export function VariantB({ state }: { state: FilmState }) {
  const { film, order, page, setPage, selection, select } = state;
  const [tool, setTool] = useState<Tool>("Story");
  const open = (next: Tool) => () => { setTool(next); setPage("Edit"); };
  return <>
    <Steps state={state} pages={[{ page: "Create", hint: "Describe it" }, { page: "Edit", hint: "Change anything" }, { page: "Export", hint: "Save the film" }]}/>
    {page === "Create" && <CreatePage state={state} next="Edit"/>}
    {(page === "Edit" || page === "Storyboard") && <>
      <div className="pt-workspace">
        <nav className="pt-rail">{tools.map(([name, Icon]) => <button key={name} className={tool === name ? "on" : ""} onClick={() => setTool(name)}><Icon size={19}/>{name}</button>)}</nav>
        <section className="panel pt-tool"><h2>{tool}</h2>
          {tool === "Story" && <><Redraft state={state}/>{film.beats.map((beat, i) => <button key={beat.id} className="pt-item" onClick={() => select({ type: "clip", id: beat.clipIds[0] })}><b>{i + 1}. {beat.name}</b><span>{beat.why}</span></button>)}</>}
          {tool === "Clips" && order.map(item => <div key={item.id} className={"pt-item " + (state.now.id === item.id ? "on" : "")} onClick={() => select({ type: "clip", id: item.id })}><b>{item.name}</b><span>{length(item)} seconds</span>{selection.type === "clip" && selection.id === item.id && <Trim state={state} id={item.id}/>}</div>)}
          {tool === "Music" && <MusicControls state={state}/>}
          {tool === "Titles" && <>{order.flatMap(item => film.titles.filter(title => title.clipId === item.id).map(title => <div key={title.id} className={"pt-item " + (selection.id === title.id ? "on" : "")}><span>{title.kind} · {clock(item.at)}</span><div className="pt-row"><input className="text-input" aria-label={title.kind + " title"} value={title.text} onFocus={() => select({ type: "title", id: title.id })} onChange={e => state.setTitle(title.id, e.target.value)}/><button className="tiny-action" aria-label="Remove title" onClick={() => state.removeTitle(title.id)}><Trash2 size={14}/></button></div></div>))}<button className="full-secondary" onClick={() => state.addTitle(state.now.id)}><Plus size={14}/> Add a title at {clock(state.time)}</button></>}
          {tool === "Captions" && <><label className="pt-check"><input type="checkbox" checked={film.captionsOn} onChange={e => state.patch({ captionsOn: e.target.checked })}/> Show captions</label>{order.flatMap(item => film.captions.filter(caption => caption.clipId === item.id).map(caption => <div key={caption.id} className={"pt-item pt-line " + (state.liveCaption?.id === caption.id ? "on" : "")}><span>{clock(item.at + caption.from)}</span><textarea rows={2} aria-label={"Caption at " + clock(item.at + caption.from)} value={caption.text} onFocus={() => select({ type: "caption", id: caption.id })} onChange={e => state.setCaption(caption.id, e.target.value)}/></div>))}</>}
        </section>
        <Preview state={state} onPick={(type, id) => { setTool(type === "title" ? "Titles" : "Captions"); select({ type, id }); }}/>
      </div>
      <div className="timeline-clips pt-strip">{order.map(item => <button key={item.id} className={`timeline-clip ${state.now.id === item.id ? "active" : ""}`} style={{ ...bg(item.image), flexGrow: length(item) }} onClick={() => select({ type: "clip", id: item.id })}><span>{item.name}</span></button>)}</div></>}
    {page === "Export" && <ExportPage state={state} where={[{ label: "Clips", go: open("Clips") }, { label: "Music", go: open("Music") }, { label: "Titles", go: open("Titles") }, { label: "Captions", go: open("Captions") }]}/>}
  </>;
}
