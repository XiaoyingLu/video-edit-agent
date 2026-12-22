// PROTOTYPE C: Storyboard is a script. Story, titles and spoken words are edited in place as text. Edit is only timing and sound.
import { ArrowRight, Plus, Trash2 } from "lucide-react";
import { length, type FilmState } from "./film";
import { bg, CreatePage, ExportPage, MusicControls, Preview, Redraft, Steps, Trim } from "./shared";

export function VariantC({ state }: { state: FilmState }) {
  const { film, order, page, setPage, select } = state;
  const go = (next: "Storyboard" | "Edit") => () => setPage(next);
  return <>
    <Steps state={state} pages={[{ page: "Create", hint: "Describe it, add music" }, { page: "Storyboard", hint: "Story and words" }, { page: "Edit", hint: "Timing and sound" }, { page: "Export", hint: "Save the film" }]}/>
    {page === "Create" && <CreatePage state={state} next="Storyboard" music/>}
    {page === "Storyboard" && <div className="pt-script-layout"><article className="pt-script">
      <section className="panel pt-ask"><h2>The story <span className="count-pill">Draft {film.draft}</span></h2><Redraft state={state}/></section>
      {film.beats.map(beat => <section key={beat.id} className="pt-scene"><header><h2>{beat.name}</h2><p>{beat.why}</p></header>
        {beat.clipIds.map(id => <div key={id} className={"pt-script-row " + (state.now.id === id ? "on" : "")}>
          <button className="pt-thumb" style={bg(film.clips[id].image)} onClick={() => select({ type: "clip", id })}><b>{film.clips[id].name}</b><span>{length(film.clips[id])}s</span></button>
          <div className="pt-words">
            {film.titles.filter(title => title.clipId === id).map(title => <div key={title.id} className="pt-row"><input className="pt-script-title" aria-label={title.kind + " title"} value={title.text} onFocus={() => select({ type: "title", id: title.id })} onChange={e => state.setTitle(title.id, e.target.value)}/><button className="tiny-action" aria-label="Remove title" onClick={() => state.removeTitle(title.id)}><Trash2 size={14}/></button></div>)}
            {film.captions.filter(caption => caption.clipId === id).map(caption => <input key={caption.id} className="pt-script-speech" aria-label="What was said" value={caption.text} onFocus={() => select({ type: "caption", id: caption.id })} onChange={e => state.setCaption(caption.id, e.target.value)}/>)}
            {!film.titles.some(title => title.clipId === id) && <button className="pt-link" onClick={() => state.addTitle(id)}><Plus size={12}/> Add a title</button>}
          </div></div>)}</section>)}
      <button className="primary-button" onClick={go("Edit")}>Continue to timing and sound <ArrowRight size={15}/></button>
    </article><aside className="pt-sticky"><Preview state={state}/><label className="pt-check"><input type="checkbox" checked={film.captionsOn} onChange={e => state.patch({ captionsOn: e.target.checked })}/> Show what people say as captions</label></aside></div>}
    {page === "Edit" && <div className="editor-layout"><div><Preview state={state}/><div className="pt-cards">{order.map(item => <div key={item.id} className={"panel pt-timing " + (state.now.id === item.id ? "on" : "")}><button className="pt-thumb" style={bg(item.image)} onClick={() => select({ type: "clip", id: item.id })}><b>{item.name}</b><span>{length(item)}s</span></button><Trim state={state} id={item.id}/></div>)}</div></div>
      <section className="edit-inspector"><div className="inspector-heading"><span>SOUND</span></div><MusicControls state={state}/></section></div>}
    {page === "Export" && <ExportPage state={state} where={[{ label: "Clips", go: go("Edit") }, { label: "Music", go: go("Edit") }, { label: "Titles", go: go("Storyboard") }, { label: "Captions", go: go("Storyboard") }]}/>}
  </>;
}
