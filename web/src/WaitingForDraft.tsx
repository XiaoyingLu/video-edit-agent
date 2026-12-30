import { useEffect, useRef, useState, type ReactNode } from "react";
import { formatTime } from "./edits";
import type { Film } from "./film";
import { FilmPreview, type FilmPreviewHandle } from "./FilmPreview";
import type { PreviewCopies } from "./previewCopies";
import { projectFileUrl } from "./projectFiles";

/** A Scene that the analysis has found, described or not. */
export type FoundScene = {
  scene_id: string;
  source_video_path: string;
  start_seconds: number;
  end_seconds: number;
  summary: string;
  problem: string | null;
  described: boolean;
  observations: { frame_path: string }[];
};

const ASK_AGAIN_MS = 2000;

/** The Scenes found so far, kept up to date while `watching`. Another project starts without any. */
export const useFoundScenes = (projectId: string | null, watching: boolean): FoundScene[] => {
  const [found, setFound] = useState<{ projectId: string | null; scenes: FoundScene[] }>({ projectId, scenes: [] });
  useEffect(() => {
    if (!projectId || !watching) return;
    let left = false;
    let timer: number | undefined;
    const ask = async () => {
      // After "Stop" too, because the Scene that was being described is still finished.
      const answer = await fetch("/api/projects/" + projectId + "/analysis/so-far").then(response => response.ok ? response.json() : null).catch(() => null);
      if (left) return;
      if (answer) setFound(known => known.projectId === projectId && JSON.stringify(known.scenes) === JSON.stringify(answer.scenes) ? known : { projectId, scenes: answer.scenes });
      timer = window.setTimeout(ask, ASK_AGAIN_MS);
    };
    ask();
    return () => {
      left = true;
      window.clearTimeout(timer);
    };
  }, [projectId, watching]);
  return found.projectId === projectId ? found.scenes : [];
};

type Props = {
  projectId: string;
  /** How the analysis or the first draft is going. */
  progress: ReactNode;
  /** The AI director has read the description. */
  isRead: boolean;
  description: string;
  onDescription: (description: string) => void;
  scenes: FoundScene[];
  /** The Scene in the preview. */
  watched?: FoundScene;
  onWatch: (sceneId: string) => void;
  /** Only the watched Scene. */
  film: Film;
  shape: string;
  urlOf: (source: string) => string;
  copies: PreviewCopies;
  volume: number;
  onVolume: (volume: number) => void;
  onWatching: (watching: boolean) => void;
};

/** Takes the film's place until there is a first draft: the Scenes found so far, to watch meanwhile. */
export function WaitingForDraft({ projectId, progress, isRead, description, onDescription, scenes, watched, onWatch, film, shape, urlOf, copies, volume, onVolume, onWatching }: Props) {
  const preview = useRef<FilmPreviewHandle>(null);
  // Play once the preview has the chosen Scene.
  const playNext = useRef(false);
  useEffect(() => {
    if (!playNext.current) return;
    playNext.current = false;
    preview.current?.playFromStart();
  });
  const [, playAgain] = useState(0);
  const watch = (sceneId: string) => {
    playNext.current = true;
    onWatch(sceneId);
    playAgain(times => times + 1);  // The same Scene can be chosen twice.
  };

  return <div className="workspace waiting-workspace">
    <section className="tool-panel panel" aria-label="Your footage">
      <label className="waiting-description"><b>What's the story?</b>
        <textarea rows={3} maxLength={5000} placeholder="A relaxed film with a sense of discovery." value={description} onChange={event => onDescription(event.target.value)}/>
        <small>{isRead ? "The AI director has read this. If you change it now, you can ask for another story once your draft is open." : "Your first draft follows this, so you can still change it."}</small></label>
      <h3>Scenes found so far{scenes.length > 0 && " · " + scenes.length}</h3>
      {scenes.length === 0 && <p>They appear here as they are found, and you can watch them while you wait.</p>}
      <ol className="found-scenes" aria-label="Scenes found so far">{scenes.map((scene, index) => {
        const picture = scene.observations[0]?.frame_path;
        return <li key={scene.scene_id}><button className="script-clip" aria-current={scene.scene_id === watched?.scene_id} onClick={() => watch(scene.scene_id)}>
          <span className="clip-picture" style={picture ? { backgroundImage: `url(${projectFileUrl(projectId, "frames", picture)})` } : undefined}/>
          <span><small>Scene {index + 1} · {formatTime(scene.end_seconds - scene.start_seconds)}</small><span>{scene.described ? scene.summary : scene.problem ? "No description" : "Not described yet"}</span></span>
        </button></li>;
      })}</ol>
    </section>
    <section className="preview-panel">
      {progress}
      {watched && <FilmPreview ref={preview} name="Scene" film={film} shape={shape} urlOf={urlOf} copies={copies} volume={volume} onVolume={onVolume} onWatching={onWatching}/>}
    </section>
  </div>;
}
