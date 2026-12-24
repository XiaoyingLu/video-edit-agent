import { followEdit, momentAt, planFilm, visiblePart, type Film, type Stretch } from "./film.ts";

export type PlayerState = { time: number; playing: boolean; loading: boolean; problem: string };

/** One of the two video players, and what it has been asked to show. */
type Slot = {
  video: HTMLVideoElement;
  source: string;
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
/** Safari sometimes never finishes a short seek. With the footage loaded, this is long enough to wait. */
const SEEK_LIMIT = 500;

/**
 * Plays a whole film live in two video elements. See docs/adr/0003.
 *
 * One shows the Clip on screen and the film's time follows it, so the picture never jumps to
 * catch up. The other gets the next Clip going out of sight, from just before its start, because
 * Safari can take half a second to start a video. If it's late, the last picture stays, so a slow
 * browser waits instead of losing the start of a Clip.
 */
export class FilmPlayer {
  private film: Film = planFilm([]);
  private shape = "16:9";
  private slots: Slot[];
  /** The slot for the film's current time. It is on screen once its picture is ready. */
  private current: Slot;
  private onScreen: Slot | null = null;
  private index = 0;
  private time = 0;
  private playing = false;
  private volume = 1;
  private problem = "";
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
      return { video, source: "", cue: 0, from: 0, wanted: null, soughtAt: 0, startedAt: null, moved: false, timed: true };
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
      for (const slot of this.slots) slot.video.style.opacity = "0";
    } else if (before?.index === this.index && !this.problem && before.stretch.source === after.stretch.source && Math.abs(before.second - after.second) < 0.001) {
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
    for (const slot of this.slots) this.crop(slot);
  }

  /** How loud the person hears the preview. The film itself never changes. */
  setVolume(volume: number) {
    this.volume = volume;
    if (this.onScreen === this.current) this.current.video.volume = volume;
  }

  play() {
    if (!this.film.stretches.length) return;
    this.unlock();
    if (this.problem || this.time >= this.film.seconds - 0.01) this.goTo(this.problem ? this.time : 0);
    this.playing = true;
    this.step();
  }

  pause() {
    this.playing = false;
    for (const slot of this.slots) this.halt(slot);
    this.report();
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

  private get spare() {
    return this.slots.find(slot => slot !== this.current)!;
  }

  private step = () => {
    for (const slot of this.slots) this.settle(slot);
    if (this.startedOutside()) return this.play();
    const stretch = this.film.stretches[this.index];
    if (stretch) this.follow(stretch);
    this.report();
  };

  /** A media key plays the video element itself. Take over, so that the whole film plays. */
  private startedOutside() {
    const started = this.slots.filter(slot => slot.startedAt === null && !slot.video.paused);
    for (const { video } of started) video.pause();
    return !this.playing && !document.hidden && started.includes(this.current);
  }

  private follow(stretch: Stretch) {
    const { video } = this.current;
    if (video.error) {
      this.problem = "This browser can't play this video. It will still be in the exported film.";
      if (this.playing) this.pause();
      return;
    }
    if (!this.ready(this.current)) return;
    if (this.onScreen !== this.current) this.show(this.current);
    const next = this.film.stretches[this.index + 1];
    // Until the new picture moves, the old one may still be needed behind it.
    if (next && (!this.playing || this.current.moved)) this.prepare(next, stretch.end - video.currentTime);
    if (!this.playing) return;

    const atEnd = video.ended || video.currentTime >= stretch.end - AT_END;
    if (!atEnd) {
      if (this.current.startedAt === null) this.start(this.current);
      // Something outside the page paused it, such as a media key.
      else if (video.paused) return this.pause();
      this.time = stretch.at + Math.max(0, video.currentTime - stretch.start);
      if (next) this.runUp(next, stretch.end - video.currentTime);
      return;
    }

    this.time = stretch.at + stretch.end - stretch.start;
    this.halt(this.current);
    if (!next) {
      this.pause();
      return;
    }
    this.prepare(next, 0);
    // If the next Clip isn't ready, the last picture stays until it is.
    if (!this.spare.video.error && !this.arrived(next)) return;
    this.current = this.spare;
    this.index += 1;
    this.follow(next);
  }

  /** Move to a time in the film. The old picture stays until the new one is ready. */
  private goTo(time: number) {
    const { index, stretch, second } = momentAt(this.film, time)!;
    this.problem = "";
    this.index = index;
    this.time = time;
    for (const slot of this.slots) this.halt(slot);
    const hidden = this.slots.find(slot => slot !== this.onScreen)!;
    this.current = this.onScreen?.source === stretch.source ? this.onScreen : hidden;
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
    if (slot.source === next.source && slot.cue === next.start && usable) return;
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
    // Setting the address again is the only way to recover from an error.
    if (slot.source !== source || slot.video.error) {
      slot.source = source;
      slot.video.src = this.urlOf(source);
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

  private show(slot: Slot) {
    this.crop(slot);
    this.onScreen = slot;
    for (const each of this.slots) {
      const shown = each === slot;
      each.video.style.zIndex = shown ? "1" : "0";
      each.video.volume = shown ? this.volume : 0;
      if (shown) each.video.style.opacity = "1";
    }
  }

  private crop({ video }: Slot) {
    if (!video.videoWidth || !video.videoHeight) return;
    const { left, top, width, height } = visiblePart(video.videoWidth, video.videoHeight, this.shape);
    Object.assign(video.style, {
      width: `${100 / width}%`,
      height: `${100 / height}%`,
      left: `${-100 * left / width}%`,
      top: `${-100 * top / height}%`,
    });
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
    const loading = !this.problem && this.film.stretches.length > 0 && (!this.ready(this.current)
      || (this.playing && this.current.startedAt === null));
    const state = { time: this.time, playing: this.playing, loading, problem: this.problem };
    const summary = [Math.round(state.time * 20), state.playing, state.loading, state.problem].join();
    if (summary === this.reported) return;
    this.reported = summary;
    this.onChange(state);
  }
}
