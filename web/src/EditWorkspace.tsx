import { useEffect, useRef } from "react";
import { ArrowRight, BookOpen, Film as FilmIcon } from "lucide-react";
import { ClipsTool } from "./ClipsTool";
import { ClipStrip } from "./ClipStrip";
import { filmShots, splitShot, trimShot, type Shot } from "./edits";
import type { Film } from "./film";
import { FilmPreview, type FilmPlace, type FilmPreviewHandle } from "./FilmPreview";
import type { PreviewCopies } from "./previewCopies";
import { moveInFilm } from "./story";
import { StoryTool, type StoryDetails } from "./StoryTool";

export type Tool = "Story" | "Clips";

const tools: { name: Tool; icon: typeof FilmIcon }[] = [{ name: "Story", icon: BookOpen }, { name: "Clips", icon: FilmIcon }];

type Props = {
  tool: Tool;
  onTool: (tool: Tool) => void;
  story: StoryDetails;
  shots: Shot[];
  scenes: any[];
  film: Film;
  shape: string;
  urlOf: (source: string) => string;
  copies: PreviewCopies;
  volume: number;
  onVolume: (volume: number) => void;
  /** Where the preview was left, if Edit was open before. */
  place: FilmPlace;
  onPlaying: (playing: boolean) => void;
  active: number;
  onActive: (id: number) => void;
  onChange: (change: (shots: Shot[]) => Shot[]) => void;
  /** Try again to describe the Scenes without a description. Missing while that can't start. */
  onDescribeAgain?: () => void;
  onAnnounce: (message: string) => void;
  onExport: () => void;
};

/** One tool at a time beside a large preview, with the film's Clips in a strip below. */
export function EditWorkspace({ tool, onTool, story, shots, scenes, film, shape, urlOf, copies, volume, onVolume, place, onPlaying, active, onActive, onChange, onDescribeAgain, onAnnounce, onExport }: Props) {
  const preview = useRef<FilmPreviewHandle>(null);
  const panel = useRef<HTMLElement>(null);
  const inFilm = filmShots(shots);
  const open = inFilm.find(shot => shot.id === active) ?? inFilm[0] as Shot | undefined;

  // What to do once the page and the preview show the changed film.
  const afterChange = useRef<(() => void) | null>(null);
  useEffect(() => {
    afterChange.current?.();
    afterChange.current = null;
  });

  // A story can change which Clip is open too, so the preview follows the open Clip.
  const shown = useRef(open?.id);
  useEffect(() => {
    if (open && open.id !== shown.current) preview.current?.showClip(open.id);
    shown.current = open?.id;
  }, [open?.id]);

  const select = (id: number) => {
    onActive(id);
    preview.current?.showClip(id);
  };
  const changeOpen = (change: (shot: Shot) => Shot) => onChange(shots => shots.map(shot => shot.id === open?.id ? change(shot) : shot));
  const changeTransition = (transition: string) => {
    if (!open) return;
    afterChange.current = () => preview.current?.showTransition(open.id);
    changeOpen(shot => ({ ...shot, transition }));
  };
  const moved = (shots: Shot[], id: number, delta: -1 | 1) => moveInFilm(shots, id, delta, story.story?.beats.length);
  const canMove = (delta: -1 | 1) => open !== undefined && moved(shots, open.id, delta) !== shots;
  const move = (delta: -1 | 1) => {
    if (!open) return;
    // Joining a part without Clips doesn't change the film's order, so say what happened.
    const result = moved(shots, open.id, delta);
    const beat = result.find(shot => shot.id === open.id)?.beat;
    const sameOrder = filmShots(result).every((shot, index) => shot.id === inFilm[index].id);
    if (sameOrder && beat !== undefined) onAnnounce("Clip moved into “" + story.story?.beats[beat]?.name + "”.");
    onActive(open.id);
    // Moving a row on the page can take the focus from the button inside it.
    const focused = document.activeElement as HTMLElement | null;
    afterChange.current = () => focused?.focus({ preventScroll: true });
    onChange(shots => moved(shots, open.id, delta));
  };
  const split = () => {
    if (!open) return;
    if (open.duration < 1) return onAnnounce("This Clip is too short to split.");
    onActive(open.id);
    onChange(shots => splitShot(shots, open.id));
    onAnnounce("Clip split in two.");
  };
  /** Put a Clip in the film or leave it out, then continue with the Clip called `next`. */
  const include = (id: number, selected: boolean, next?: number) => {
    afterChange.current = () => {
      const target = next === undefined ? ".clip-row button" : `[data-clip="${next}"]`;
      panel.current?.querySelector<HTMLElement>(target)?.focus({ preventScroll: true });
    };
    if (next !== undefined) onActive(next);
    onChange(shots => shots.map(shot => shot.id === id ? { ...shot, selected } : shot));
  };
  const leaveOut = () => {
    if (!open) return;
    const index = inFilm.indexOf(open);
    include(open.id, false, (inFilm[index + 1] ?? inFilm[index - 1])?.id);
  };

  return <>
    <div className="workspace">
      <nav className="tool-rail" aria-label="Tools">{tools.map(({ name, icon: Icon }) => <button key={name} aria-current={tool === name} onClick={() => onTool(name)}><Icon size={19}/>{name}</button>)}</nav>
      {tool === "Story" && <StoryTool {...story} panel={panel} shots={shots} open={open} onSelect={select} onPutBack={id => include(id, true, id)}/>}
      {tool === "Clips" && <ClipsTool panel={panel} shots={shots} scenes={scenes} open={open} onSelect={select} canMove={canMove} onMove={move} onSplit={split} onLeaveOut={leaveOut} onDescribeAgain={onDescribeAgain}
        onTrim={(start, end) => changeOpen(shot => trimShot(shot, start, end))}
        onTransition={changeTransition}
        onPutBack={id => include(id, true, id)}/>}
      <section className="preview-panel">
        <FilmPreview ref={preview} film={film} shape={shape} urlOf={urlOf} copies={copies} volume={volume} onVolume={onVolume} place={place} startOn={open?.id} onPlaying={onPlaying}/>
        <div className="preview-foot"><button className="primary-button" onClick={onExport}>Preview film <ArrowRight size={16}/></button></div>
      </section>
    </div>
    <ClipStrip shots={shots} selected={open?.id} onSelect={select} canMove={canMove} onMove={move}/>
  </>;
}
