// PROTOTYPE, throw away. Three layouts for story, music, titles and captions, switchable with ?variant=A|B|C|D. D is the one chosen.
// on the editor's own page. Question: where does each belong? (issue 188)
import { useEffect, useState } from "react";
import { Aperture, ArrowLeft, ArrowRight, Check, Film, LayoutDashboard } from "lucide-react";
import { useFilm } from "./film";
import { VariantA } from "./VariantA";
import { VariantB, VariantD } from "./VariantB";
import { VariantC } from "./VariantC";
import "./prototype.css";

const variants = [
  { key: "A", name: "Everything on a timeline", View: VariantA },
  { key: "B", name: "One workspace, one tool at a time", View: VariantB },
  { key: "C", name: "The film as a script", View: VariantC },
  { key: "D", name: "Chosen: B with C's script as Story", View: VariantD },
];
const tasks = [["music", "Add music"], ["title", "Fix the title typo"], ["caption", "Fix the caption about the road"], ["draft", "Ask for a new draft"]];

function Host({ index }: { index: number }) {
  const state = useFilm();
  const [showState, setShowState] = useState(false);
  const { View } = variants[index];
  const { film, selection, page, time } = state;
  return <>
    <View state={state}/>
    <aside className="pt-tasks"><b>Try these</b>{tasks.map(([key, label]) => <span key={key} className={state.done[key] ? "done" : ""}>{state.done[key] ? <Check size={12}/> : <i/>}{label}</span>)}
      <button className="pt-link" onClick={() => setShowState(!showState)}>{showState ? "Hide" : "Show"} state</button></aside>
    {showState && <pre className="pt-state">{JSON.stringify({ page, selection, time: Number(time.toFixed(1)), ...film, clips: state.order.map(item => `${item.id} ${item.start}-${item.end}`) }, null, 1)}</pre>}
  </>;
}

export default function EditorLayoutPrototype() {
  const asked = new URLSearchParams(window.location.search).get("variant")?.toUpperCase();
  const [index, setIndex] = useState(Math.max(0, variants.findIndex(item => item.key === asked)));
  useEffect(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("variant", variants[index].key);
    window.history.replaceState(null, "", url);
  }, [index]);
  const step = (delta: number) => setIndex(prev => (prev + delta + variants.length) % variants.length);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.target as HTMLElement).closest("input,textarea,select,[contenteditable]")) return;
      if (event.key === "ArrowLeft") step(-1);
      if (event.key === "ArrowRight") step(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return <div className="app-shell pt">
    <aside className="sidebar"><div className="brand"><div className="brand-mark"><Aperture size={19}/></div><span>frame<span className="brand-dot">.</span></span></div>
      <button className="side-link active"><LayoutDashboard size={17}/><span>Current project</span></button><button className="side-link"><Film size={17}/><span>All projects</span></button></aside>
    <main className="main-area"><header className="topbar"><div className="breadcrumbs"><span>Projects</span><span className="crumb-slash">/</span><b>A weekend in the mountains</b></div></header>
      <div className="page-wrap"><Host key={index} index={index}/></div></main>
    <div className="pt-switch"><button aria-label="Previous layout" onClick={() => step(-1)}><ArrowLeft size={16}/></button><span><b>{variants[index].key}</b> {variants[index].name}</span><button aria-label="Next layout" onClick={() => step(1)}><ArrowRight size={16}/></button></div>
  </div>;
}
