import { forwardRef, useContext, useEffect, useImperativeHandle, useRef, useState } from "react";
import { Film as FilmIcon, Maximize2, Minimize2, Pause, Play, Volume2, VolumeX } from "lucide-react";
import { formatTime } from "./edits";
import { EditorStopped } from "./editorStatus";
import { clipPlace, followEdit, shapeRatio, type Film } from "./film";
import { FilmPlayer, type PlayerState } from "./filmPlayer";
import type { CopyState, PreviewCopies } from "./previewCopies";

type Props = {
  film: Film;
  /** The film's shape, such as "16:9". */
  shape: string;
  /** The file to play for a video. The preview changes to another one without losing its place. */
  urlOf: (source: string) => string;
  /** Copies of the videos that this browser can't play, or not smoothly. */
  copies: PreviewCopies;
  volume: number;
  onVolume: (volume: number) => void;
  /** Where the person was when this preview was last on the page. It starts there, and notes where it is left. */
  place?: FilmPlace;
  /** Without such a place, the Clip to start on. Without one, the film starts at its beginning. */
  startOn?: number;
  /** What it plays. */
  name?: "Film" | "Scene";
  /** Called when someone starts or stops watching. Pausing partway isn't stopping. */
  onWatching?: (watching: boolean) => void;
  onPlaying?: (playing: boolean) => void;
};

/** Empty until the preview has been left. */
export type FilmPlace = { current: { film: Film; time: number } | null };

export type FilmPreviewHandle = {
  /** Go to where a Clip is first alone on screen. */
  showClip: (id: number) => void;
  /** Go to the middle of the Transition into a Clip, unless the film is playing. */
  showTransition: (id: number) => void;
  playFromStart: () => void;
};

/** What to say in place of a video that can't be played. */
const stuckMessage = (copy: CopyState | undefined) => "This browser can't play this video. " + (
  copy === "making" ? "The editor is making a copy that it can play."
  : copy === "waiting" ? "The editor will make a copy that it can play as soon as its other work is done."
  : "It will still be in the exported film.");

/** The whole film, played live. */
export const FilmPreview = forwardRef<FilmPreviewHandle, Props>(({ film, shape, urlOf, copies, volume, onVolume, place, startOn, name = "Film", onWatching, onPlaying }, ref) => {
  const box = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLVideoElement>(null);
  const second = useRef<HTMLVideoElement>(null);
  const player = useRef<FilmPlayer | null>(null);
  const [state, setState] = useState<PlayerState>({ time: 0, playing: false, loading: false, stuckOn: "" });
  const [fullScreen, setFullScreen] = useState(false);
  const showClip = (id: number) => {
    const place = clipPlace(film, id);
    if (place) player.current?.seek(place.alone);
  };
  const showTransition = (id: number) => {
    const place = clipPlace(film, id);
    if (place && !state.playing) player.current?.seek(place.middle);
  };
  const playFromStart = () => {
    player.current?.seek(0);
    player.current?.play();
  };
  useImperativeHandle(ref, () => ({ showClip, showTransition, playFromStart }));

  const latestUrlOf = useRef(urlOf);
  latestUrlOf.current = urlOf;
  const latestPlace = useRef(place);
  latestPlace.current = place;
  useEffect(() => {
    const created = new FilmPlayer([first.current!, second.current!], source => latestUrlOf.current(source), setState);
    player.current = created;
    const followFullScreen = () => setFullScreen(document.fullscreenElement === box.current);
    document.addEventListener("fullscreenchange", followFullScreen);
    return () => {
      document.removeEventListener("fullscreenchange", followFullScreen);
      if (latestPlace.current) latestPlace.current.current = created.whereabouts;
      created.destroy();
    };
  }, []);
  useEffect(() => player.current?.setFilm(film), [film]);
  useEffect(() => player.current?.setShape(shape), [shape]);
  useEffect(() => player.current?.setVolume(volume), [volume]);
  // Videos can't load meanwhile, which says nothing about whether this browser can play them.
  const stopped = useContext(EditorStopped);
  useEffect(() => {
    if (!stopped) return;
    player.current?.pause();
    return () => player.current?.recover();
  }, [stopped]);
  useEffect(() => { if (state.stuckOn && !stopped) copies.check(state.stuckOn); }, [state.stuckOn, stopped]);
  const watching = state.playing || (state.time > 0 && state.time < film.seconds);
  useEffect(() => {
    onWatching?.(watching);
    return () => onWatching?.(false);
  }, [watching]);
  useEffect(() => {
    onPlaying?.(state.playing);
    return () => onPlaying?.(false);
  }, [state.playing]);
  useEffect(() => {
    const left = place?.current;
    // The film can have changed meanwhile.
    if (left) player.current?.seek(followEdit(left.film, film, left.time));
    else if (startOn !== undefined) showClip(startOn);
  }, []);

  const awaited = copies.awaited.length;
  const empty = film.stretches.length === 0;
  const toggleFullScreen = () => {
    const change = fullScreen ? document.exitFullscreen() : box.current?.requestFullscreen();
    change?.catch(() => {});
  };
  return <div className="film-preview" ref={box} role="group" aria-label={name + " preview"}>
    <div className="film-screen" style={{ "--shape": shapeRatio(shape) } as React.CSSProperties}>
      <video ref={first}/><video ref={second}/>
      {empty ? <div className="film-message"><FilmIcon size={28}/><b>No Clips to play yet</b><span>Analyze your footage and keep at least one Clip in the film to preview it.</span></div>
        : state.stuckOn && !stopped ? <div className="film-message" role="alert">{stuckMessage(copies.stateOf(state.stuckOn))}</div>
        : state.loading && <span className="film-loading" role="status">Loading…</span>}
    </div>
    <div className="player-controls">
      <button aria-label={state.playing ? "Pause" : "Play"} disabled={empty} onClick={() => state.playing ? player.current?.pause() : player.current?.play()}>{state.playing ? <Pause size={16}/> : <Play size={16} fill="currentColor"/>}</button>
      <span className="player-time">{formatTime(state.time)}</span>
      <input className="player-position" type="range" aria-label={"Position in the " + name.toLowerCase()} aria-valuetext={`${formatTime(state.time)} of ${formatTime(film.seconds)}`} min={0} max={film.seconds || 1} step="any" value={Math.min(state.time, film.seconds)} disabled={empty} onChange={event => player.current?.seek(Number(event.target.value))}/>
      <span className="player-time">{formatTime(film.seconds)}</span>
      {volume > 0 ? <Volume2 size={16}/> : <VolumeX size={16}/>}
      <input className="player-volume" type="range" aria-label="Preview volume" title="Changes only what you hear, not the film" min={0} max={1} step={0.05} value={volume} onChange={event => onVolume(Number(event.target.value))}/>
      <button aria-label={fullScreen ? "Close full screen" : "Full screen"} onClick={toggleFullScreen}>{fullScreen ? <Minimize2 size={16}/> : <Maximize2 size={16}/>}</button>
    </div>
    {awaited > 0 && !state.stuckOn && <p className="film-note" role="status">This browser can't play {awaited === 1 ? "one of the videos" : awaited + " of the videos"} in this film. The editor is making {awaited === 1 ? "a copy" : "copies"} that it can play.</p>}
  </div>;
});
