import type { ReactNode, RefObject } from "react";
import { Pencil } from "lucide-react";
import { ClipPicture, LeftOutClips, useOpenRow } from "./ClipList";
import { filmShots, type Shot } from "./edits";
import { filmParts, type AcceptedStory } from "./story";
import { BeatHeading } from "./StoryPanel";

/** What the Story tool shows besides the Clips. */
export type StoryDetails = {
  description: string;
  onChangeDescription: () => void;
  /** The AI director's story, and asking for one. */
  drafts: ReactNode;
  /** The story in use, if there is one. */
  story: AcceptedStory | null;
  onEdit: (story: AcceptedStory) => void;
  onSave: (story: AcceptedStory) => void;
};

type Props = StoryDetails & {
  panel: RefObject<HTMLElement>;
  shots: Shot[];
  /** The Clip that is open. It is always in the film. */
  open?: Shot;
  onSelect: (id: number) => void;
  onPutBack: (id: number) => void;
};

/** The description, then the film as a script that reads from top to bottom. */
export function StoryTool({ panel, shots, open, onSelect, onPutBack, description, onChangeDescription, drafts, story, onEdit, onSave }: Props) {
  const inFilm = filmShots(shots);
  const openRow = useOpenRow<HTMLButtonElement>(panel, open?.id, inFilm.findIndex(shot => shot.id === open?.id), true);

  return <section className="tool-panel panel" aria-label="Story" ref={panel}>
    <h2>Story</h2>
    <div className="story-description">
      <p>{description.trim() || "No description yet."}</p>
      <button className="secondary-button" aria-label="Change the description" onClick={onChangeDescription}><Pencil size={13}/> Change</button>
    </div>
    {drafts}
    {inFilm.length === 0 && <p>No Clips are in the film. Put one back to start again.</p>}
    <ol className="script" aria-label="Script">{filmParts(shots, story?.beats.length ?? 0).map((part, index) => <li key={index}>
      {story && <BeatHeading story={story} beat={part.beat} onEdit={onEdit} onSave={onSave}/>}
      {part.shots.length === 0 && <p>No Clips in this part.</p>}
      {part.shots.map(shot => {
        const isOpen = shot.id === open?.id;
        return <button key={shot.id} className="script-clip" data-clip={shot.id} aria-current={isOpen} ref={isOpen ? openRow : undefined} onClick={() => onSelect(shot.id)}>
          <ClipPicture shot={shot}/>
          <span><small>Clip {inFilm.indexOf(shot) + 1} · {shot.duration.toFixed(1)} sec</small><span>{shot.title}</span>{shot.note && <small>{shot.note}</small>}</span>
        </button>;
      })}
    </li>)}</ol>
    {(story || inFilm.length === 0) && <LeftOutClips shots={shots} onPutBack={onPutBack}/>}
  </section>;
}
