import { ALONE, followEdit, momentAt, planFilm, transitionLook, visiblePart, type Film, type Look, type Stretch } from "./film.ts";

export type PlayerState = { time: number; playing: boolean; loading: boolean; /** The video that can't be played here, or "". */ stuckOn: string };

/** One of the two video players, and what it has been asked to show. */
type Slot = {
  video: HTMLVideoElement;
  source: string;
  /** The file it plays, which is the video itself or a small copy of it. */
  url: string;
  /** The first moment to show. */
  cue: number;
  /** Where the video was last positioned or started from. */
  from: number;
  /** A position to go to as soon as the video can. */
  wanted: number | null;
  /** When it was last sent to a position. */
  soughtAt: number;
  /** When it was asked to play, or null while it should be paused. */
  startedAt: number | null;
  /** The video has properly got going since it was last positioned or started. */
  moved: boolean;
  /** Its start delay has been measured since it was last started. */
  timed: boolean;
};

/** Switch Clips within half a screen refresh of the outgoing Clip's end. */
const AT_END = 0.008;
/** Footage the next Clip plays out of sight first, so that it's already moving at the cut. */
const RUN_UP = 0.5;
/** Time to allow for moving a video to a new position. */
const SEEK_TIME = 0.3;
/** The most of a Clip's start that may go unseen. */
const MAX_LOST = 0.08;
/** Playing this far shows that a video is going. */
const GOING = 0.1;
/** An early Clip stops this far before its start, because Safari plays on a little after a pause. */
const STOP_BEFORE = 0.05;
/** Time to allow for opening a small copy in place of an original. */
const OPEN_TIME = 3;
/** Safari sometimes never finishes a short seek. With the footage loaded, this is long enough to wait. */
const SEEK_LIMIT = 500;

/** Without a picture, some browsers play only the sound, and report no error. */
const cannotPlay = ({ error, readyState, videoWidth }: HTMLVideoElement) => error !== null
  || (readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && videoWidth === 0);

type Footage = { stretch?: Stretch; from?: Stretch; second: number };

/** Whether two moments show the same picture of the same video. */
const sameFootage = (one: Footage | undefined, other: Footage) => one !== undefined
  && (one.stretch ?? one.from)?.source === (other.stretch ?? other.from)?.source && Math.abs(one.second - other.second) < 0.001;

/**
 * Plays a whole film live in two video elements. See docs/adr/0003.
 *
 * One shows the Clip on screen and the film's time follows it, so the picture never jumps to
 * catch up. The other gets the next Clip going out of sight, from just before its start, because
 * Safari can take half a second to start a video. If it's late, the last picture stays, so a slow
 * browser waits instead of losing the start of a Clip.
 *
 * During a Transition both are on screen, and the film's time follows the incoming Clip. If that
 * Clip is late, the outgoing one plays on to its end and the Transition starts from there.
 */
export class FilmPlayer {
  private film: Film = planFilm([]);
  private shape = "16:9";
  private slots: Slot[];
  /** The slot for the film's current time. It is on screen once its picture is ready. */
  private current: Slot;
  private onScreen: Slot | null = null;
  /** The slot showing the outgoing Clip while a Transition into the current one is under way. */
  private leaving: Slot | null = null;
  private index = 0;
  private time = 0;
  private playing = false;
  private volume = 1;
  private stuckOn = "";
  private unlocked = false;
  /** Seconds this browser takes to get a waiting video going, measured as it plays. */
  private startDelay = 0.1;
  private frame = 0;
  private reported = "";

  constructor(videos: [HTMLVideoElement, HTMLVideoElement], private urlOf: (source: string) => string, private onChange: (state: PlayerState) => void) {
    this.slots = videos.map(video => {
      video.playsInline = true;
      video.preload = "auto";
      video.volume = 0;
      video.style.opacity = "0";
      // Browsers stop screen updates for pages nobody sees, but not these events.
      video.addEventListener("timeupdate", this.step);
      return { video, source: "", url: "", cue: 0, from: 0, wanted: null, soughtAt: 0, startedAt: null, moved: false, timed: true };
    });
    this.current = this.slots[0];
    document.addEventListener("visibilitychange", this.pauseWhenHidden);
    this.tick();
  }

  destroy() {
    cancelAnimationFrame(this.frame);
    document.removeEventListener("visibilitychange", this.pauseWhenHidden);
    for (const { video } of this.slots) {
      video.removeEventListener("timeupdate", this.step);
      video.pause();
      // Lets go of the file, which the browser would otherwise keep loading.
      video.removeAttribute("src");
      video.load();
    }
  }

  /** Where in which film the person is. */
  get whereabouts() { return { film: this.film, time: this.time }; }

  /** Show a changed film, keeping the person on the footage they were watching. */
  setFilm(film: Film) {
    const before = momentAt(this.film, this.time);
    const time = followEdit(this.film, film, this.time);
    this.film = film;
    const after = momentAt(film, time);
    if (!after) {
      this.pause();
      this.time = 0;
      this.onScreen = null;
      this.leaving = null;
      for (const slot of this.slots) slot.video.style.opacity = "0";
    } else if (before?.index === this.index && !this.stuckOn && sameFootage(before, after)
      && Boolean(after.joining) === Boolean(this.leaving) && (!after.joining || sameFootage(before.joining, after.joining))) {
      // The picture is still right, so playback carries on. The indexes differ while waiting at a cut.
      this.index = after.index;
      this.time = time;
    } else {
      this.goTo(time);
    }
    this.step();
  }

  setShape(shape: string) {
    this.shape = shape;
    if (this.onScreen === this.current) this.draw();
    else if (this.onScreen) this.place(this.onScreen, ALONE);
  }

  /** How loud the person hears the preview. The film itself never changes. */
  setVolume(volume: number) {
    this.volume = volume;
    if (this.onScreen === this.current) this.draw();
  }

  play() {
    if (!this.film.stretches.length) return;
    this.unlock();
    if (this.stuckOn || this.time >= this.film.seconds - 0.01) this.goTo(this.stuckOn ? this.time : 0);
    this.playing = true;
    this.step();
  }

  pause() {
    this.playing = false;
    for (const slot of this.slots) this.halt(slot);
    this.report();
  }

  /** Open the videos again that failed while the editor didn't answer. */
  recover() {
    const failed = this.slots.filter(slot => slot.video.error);
    if (!failed.length || !this.film.stretches.length) return;
    for (const slot of failed) slot.source = "";
    this.goTo(this.time);
    this.step();
  }

  seek(time: number) {
    if (!this.film.stretches.length) return;
    this.goTo(Math.max(0, Math.min(this.film.seconds, time)));
    this.step();
  }

  private pauseWhenHidden = () => {
    if (document.hidden && this.playing) this.pause();
  };

  private tick = () => {
    this.step();
    this.frame = requestAnimationFrame(this.tick);
  };

  /** The part of the film before the current one, which a Transition comes from. */
  private get outgoing() {
    return this.film.stretches[this.index - 1];
  }

  private get spare() {
    return this.slots.find(slot => slot !== this.current)!;
  }

  private step = () => {
    for (const slot of this.slots) this.settle(slot);
    if (this.startedOutside()) return this.play();
    if (this.canChangeFile()) this.goTo(this.time);
    const stretch = this.film.stretches[this.index];
    if (stretch) this.follow(stretch);
    this.report();
  };

  /** Whether a slot plays the file that is now best for this video. */
  private holds(slot: Slot | null, source: string | undefined) {
    return source !== undefined && slot?.source === source && slot.url === this.urlOf(source);
  }

  /**
   * Whether to change to a copy that became ready. Doing it while paused never interrupts the
   * film. While it plays, each Clip that comes in uses its copy.
   */
  private canChangeFile() {
    const stretch = this.film.stretches[this.index];
    if (this.playing || !stretch) return false;
    // Only another file for the video that can't be played helps. Opening the same one again doesn't.
    if (this.stuckOn) return [this.current, this.leaving].some(slot => slot && cannotPlay(slot.video) && !this.holds(slot, slot.source));
    return !this.leaving && this.ready(this.current) && !this.holds(this.current, stretch.source);
  }

  /** A media key plays the video element itself. Take over, so that the whole film plays. */
  private startedOutside() {
    const started = this.slots.filter(slot => slot.startedAt === null && !slot.video.paused);
    for (const { video } of started) video.pause();
    return !this.playing && !document.hidden && started.some(slot => slot === this.current || slot === this.leaving);
  }

  private follow(stretch: Stretch) {
    const { video } = this.current;
    const stuck = [this.current, this.leaving].find(slot => slot && cannotPlay(slot.video));
    if (stuck) {
      this.stuckOn = stuck.source;
      if (this.playing) this.pause();
      return;
    }
    if (!this.ready(this.current) || !this.leavingReady(stretch)) return;

    const next = this.film.stretches[this.index + 1];
    // The next Clip comes in here, before this one ends if a Transition joins them.
    const leaveAt = stretch.end - (next?.overlap ?? 0);
    const atLeave = video.ended || video.currentTime >= leaveAt - AT_END;
    if (this.playing) this.time = stretch.at + (atLeave ? leaveAt - stretch.start : Math.max(0, video.currentTime - stretch.start));
    if (this.leaving && this.time - stretch.at >= stretch.overlap - AT_END) {
      this.halt(this.leaving);
      this.leaving = null;
    }
    this.draw();
    // Until the new picture moves, the old one may still be needed behind it.
    if (next && !this.leaving && (!this.playing || this.current.moved)) this.prepare(next, leaveAt - video.currentTime);
    if (!this.playing) return;

    if (this.leaving) this.playUntil(this.leaving, this.outgoing.end);
    // Something outside the page paused it, such as a media key.
    if (!atLeave && this.current.startedAt !== null && video.paused) return this.pause();
    this.playUntil(this.current, stretch.end);
    if (!atLeave) {
      if (next && !this.leaving) this.runUp(next, leaveAt - video.currentTime);
      return;
    }

    if (!next) {
      this.pause();
      return;
    }
    this.prepare(next, 0);
    // If the next Clip isn't ready, this one plays to its end, and its last picture stays.
    if (!cannotPlay(this.spare.video) && !this.arrived(next)) return;
    this.leaving = next.overlap ? this.current : null;
    this.current = this.spare;
    this.index += 1;
    if (!this.leaving) this.halt(this.spare);
    this.follow(next);
  }

  /** Keep a video playing, and stop it on the last picture of its footage. */
  private playUntil(slot: Slot, end: number) {
    if (slot.video.ended || slot.video.currentTime >= end - AT_END) this.halt(slot);
    else if (slot.startedAt === null) this.start(slot);
  }

  /** Whether the outgoing picture of a Transition can be shown, or there is none. */
  private leavingReady(stretch: Stretch) {
    const slot = this.leaving;
    if (!slot) return true;
    if (slot.source !== this.outgoing.source) {
      // Opening another video blanks this one, which was on screen until now.
      this.draw();
      this.positionLeaving(stretch);
    }
    return this.canShow(slot, this.outgoing.source);
  }

  /** Whether a slot has a picture of this video. Once it plays, a stall must not hold up the film. */
  private canShow(slot: Slot, source: string) {
    return slot.source === source && (this.ready(slot) || slot.startedAt !== null);
  }

  private positionLeaving(stretch: Stretch) {
    const from = this.outgoing;
    const second = from.end - stretch.overlap + this.time - stretch.at;
    this.position(this.leaving!, from.source, Math.max(from.start, Math.min(second, from.end - 0.02)));
  }

  /** Move to a time in the film. The old picture stays until the new one is ready. */
  private goTo(time: number) {
    const { index, stretch, second, joining } = momentAt(this.film, time)!;
    this.stuckOn = "";
    this.index = index;
    this.time = time;
    for (const slot of this.slots) this.halt(slot);
    const hidden = this.slots.find(slot => slot !== this.onScreen)!;
    const from = joining?.from.source;
    const kept = this.holds(this.leaving, from) && this.holds(this.current, stretch.source);
    // The other video of a Transition may be about to change, so don't show it any more.
    if (this.leaving && this.onScreen && !kept) this.place(this.onScreen, ALONE);
    if (joining) {
      // Two videos are needed. Keep one that already has its file, so that its picture stays.
      if (!kept) this.current = this.holds(this.onScreen, stretch.source) && from !== stretch.source ? this.onScreen! : hidden;
      this.leaving = this.spare;
      if (this.leaving !== this.onScreen || this.leaving.source === from) this.positionLeaving(stretch);
    } else {
      this.leaving = null;
      this.current = this.holds(this.onScreen, stretch.source) ? this.onScreen! : hidden;
    }
    // The very end of a stretch would show the picture after it.
    this.position(this.current, stretch.source, Math.max(stretch.start, Math.min(second, stretch.end - 0.02)));
  }

  /** Have the spare slot wait just before the next Clip, as far as the time left allows. */
  private prepare(next: Stretch, timeLeft: number) {
    const slot = this.spare;
    const ahead = next.start - slot.video.currentTime;
    // After a jump or a trim, moving to the Clip's start can be quicker than playing the run-up.
    const tooLong = slot.startedAt === null && this.ready(slot) && ahead > Math.max(0, timeLeft) + SEEK_TIME;
    const usable = slot.wanted !== null || (ahead >= -MAX_LOST && !tooLong);
    const changeFile = !this.holds(slot, next.source) && (!this.playing || timeLeft > OPEN_TIME);
    if (slot.source === next.source && slot.cue === next.start && usable && !changeFile) return;
    this.halt(slot);
    const runUp = Math.max(0, Math.min(RUN_UP, next.start, timeLeft - SEEK_TIME - this.startDelay));
    this.position(slot, next.source, next.start, next.start - runUp);
  }

  /** Start the next Clip early enough to reach its first picture at the cut. */
  private runUp(next: Stretch, timeLeft: number) {
    const slot = this.spare;
    if (slot.source !== next.source || slot.cue !== next.start || !this.ready(slot)) return;
    const ahead = next.start - slot.video.currentTime;
    const early = timeLeft - ahead;
    const atStart = ahead <= STOP_BEFORE;
    if (slot.startedAt === null) {
      // Aim to be slightly early, within what may go unseen. Without a run-up, that's the limit.
      if (early <= (atStart ? MAX_LOST : this.startDelay + MAX_LOST / 2)) this.start(slot);
    } else if (atStart && early > MAX_LOST) {
      // Too early, so wait there.
      this.learnDelay(slot);
      this.halt(slot);
    }
  }

  /** Whether the spare slot can take over with the next Clip's first picture. */
  private arrived(next: Stretch) {
    const slot = this.spare;
    if (!this.ready(slot)) return false;
    const past = slot.video.currentTime - next.start;
    if (past > MAX_LOST) {
      this.halt(slot);
      this.position(slot, next.source, next.start);
      return false;
    }
    // It also has nothing more to wait for if the video ends before the Clip starts.
    if (past >= -AT_END || slot.video.ended) return true;
    if (slot.startedAt === null) this.start(slot);
    return false;
  }

  private position(slot: Slot, source: string, cue: number, from = cue) {
    const broken = cannotPlay(slot.video);
    // Opening another file blanks the slot, so the one on screen keeps its file.
    const changeFile = slot !== this.onScreen && !this.holds(slot, source);
    // Setting the address again is the only way to recover from an error.
    if (slot.source !== source || changeFile || broken) {
      slot.source = source;
      slot.url = slot.video.src = this.urlOf(source);
    }
    slot.cue = cue;
    slot.from = slot.wanted = from;
    slot.moved = false;
    this.settle(slot);
  }

  /** Apply a wanted position when the video can take it, and notice when it starts to move. */
  private settle(slot: Slot) {
    const { video } = slot;
    // A seek that Safari never finishes must not hold up the next one.
    const stuck = video.seeking && video.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA && performance.now() - slot.soughtAt > SEEK_LIMIT;
    // Asking for exactly the same moment again might change nothing.
    if (stuck) slot.wanted ??= video.currentTime + 0.01;
    if (slot.wanted !== null) {
      if (video.readyState < HTMLMediaElement.HAVE_METADATA || (video.seeking && !stuck)) return;
      video.currentTime = slot.wanted;
      slot.wanted = null;
      slot.soughtAt = performance.now();
    } else if (!slot.moved && slot.startedAt !== null && !video.seeking && video.currentTime >= slot.from + GOING) {
      slot.moved = true;
    }
    // Safari stalls again just after starting, so time a run-up all the way to the cut.
    const timedAt = slot.cue - slot.from > GOING ? slot.cue - AT_END : slot.from + GOING;
    if (slot.wanted === null && !video.seeking && video.currentTime >= timedAt) this.learnDelay(slot);
  }

  /** Learn how long this browser takes to get a video going. */
  private learnDelay(slot: Slot) {
    if (slot.timed || slot.startedAt === null) return;
    slot.timed = true;
    const delay = (performance.now() - slot.startedAt) / 1000 - (slot.video.currentTime - slot.from);
    this.startDelay = (this.startDelay + Math.max(0, Math.min(0.5, delay))) / 2;
  }

  private ready(slot: Slot) {
    return slot.wanted === null && !slot.video.seeking && slot.video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA;
  }

  private start(slot: Slot) {
    slot.startedAt = performance.now();
    slot.from = slot.video.currentTime;
    slot.moved = false;
    slot.timed = false;
    slot.video.play().catch((error: DOMException) => {
      // Being paused or moved while starting is normal. Being refused is not.
      if (error.name === "NotAllowedError" && this.playing) this.pause();
    });
  }

  private halt(slot: Slot) {
    slot.startedAt = null;
    slot.video.pause();
  }

  /** Put the film's current picture on screen, with its sound. A Transition shows once both videos can. */
  private draw() {
    const { transition, overlap, at } = this.film.stretches[this.index];
    this.onScreen = this.current;
    if (this.leaving && this.canShow(this.leaving, this.outgoing.source)) {
      const { outgoing, incoming } = transitionLook(transition, Math.max(0, Math.min(1, (this.time - at) / overlap)));
      this.place(this.current, incoming);
      this.place(this.leaving, outgoing);
    } else {
      this.place(this.current, ALONE);
      this.spare.video.volume = 0;
    }
    this.current.video.style.zIndex = "1";
    this.spare.video.style.zIndex = "0";
  }

  /** Crop a video as the export does, and draw it as a Transition needs. */
  private place({ video }: Slot, look: Look) {
    if (!video.videoWidth || !video.videoHeight) return;
    const { left, top, width, height } = visiblePart(video.videoWidth, video.videoHeight, this.shape);
    // Transforms and clip paths are measured on the whole video, including what is cropped off.
    Object.assign(video.style, {
      width: `${100 / width}%`,
      height: `${100 / height}%`,
      left: `${-100 * left / width}%`,
      top: `${-100 * top / height}%`,
      opacity: String(look.opacity),
      transform: look.left ? `translateX(${100 * look.left * width}%)` : "",
      clipPath: look.from ? `inset(0 0 0 ${100 * (left + look.from * width)}%)` : "",
    });
    video.volume = this.volume * look.volume;
  }

  /** Safari only lets a video play with sound later if it was first started by a click. */
  private unlock() {
    if (this.unlocked) return;
    this.unlocked = true;
    for (const { video } of this.slots) {
      video.play().catch(() => {});
      video.pause();
    }
  }

  private report() {
    const waiting = !this.ready(this.current) || (this.leaving !== null && this.leaving.startedAt === null && !this.ready(this.leaving));
    const loading = !this.stuckOn && this.film.stretches.length > 0 && (waiting
      || (this.playing && this.current.startedAt === null));
    const state = { time: this.time, playing: this.playing, loading, stuckOn: this.stuckOn };
    const summary = [Math.round(state.time * 20), state.playing, state.loading, state.stuckOn].join();
    if (summary === this.reported) return;
    this.reported = summary;
    this.onChange(state);
  }
}
