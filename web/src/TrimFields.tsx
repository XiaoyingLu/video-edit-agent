import { useState } from "react";
import { dragTrim, formatMoment, TRIM_STEP, type Shot } from "./edits";
import { hasLength } from "./film";

type Times = { start: number; end: number };
type Props = {
  shot: Shot;
  /** How far the Clip can reach. */
  limits: Times;
  onTrim: (start: number, end: number) => void;
};

/** The selected Clip's in and out points: a bar to drag, and exact times. A time that doesn't fit isn't used while it is typed. */
export function TrimFields({ shot, limits, onTrim }: Props) {
  // The limits stay the same while typing or dragging, because fewer Scenes may be touched on the way.
  const [typing, setTyping] = useState<{ side: keyof Times; text: string; limits: Times } | null>(null);
  const [dragging, setDragging] = useState<Times | null>(null);
  const reach = dragging ?? limits;

  const trim = (side: keyof Times, seconds: number) => {
    const times = { start: shot.start, end: shot.end, [side]: seconds };
    if (hasLength(times)) onTrim(times.start, times.end);
  };
  /** The nearest time inside the limits, or null when nothing usable was typed. */
  const fit = (side: keyof Times, text: string, within: Times) => {
    if (!text) return null;
    return side === "start" ? Math.max(Number(text), within.start) : Math.min(Number(text), within.end);
  };
  const type = (side: keyof Times, text: string) => {
    const within = typing?.side === side ? typing.limits : limits;
    setTyping({ side, text, limits: within });
    if (text && fit(side, text, within) === Number(text)) trim(side, Number(text));
  };
  const finish = () => {
    if (!typing) return;
    const seconds = fit(typing.side, typing.text, typing.limits);
    if (seconds !== null && seconds !== shot[typing.side]) trim(typing.side, seconds);
    setTyping(null);
  };
  const drag = (side: keyof Times, value: number) => {
    setDragging(reach);
    trim(side, dragTrim(shot, reach, side, value)[side]);
  };

  // Where the handles of a short Clip overlap, the one with more room to move is on top.
  const onTop = shot.start - reach.start > reach.end - shot.end ? "start" : "end";
  const handle = (side: keyof Times, label: string) => <input type="range" aria-label={label} aria-valuetext={formatMoment(shot[side])}
    min={reach.start} max={reach.end} step={TRIM_STEP} value={shot[side]} style={{ zIndex: side === onTop ? 1 : 0 }} onChange={event => drag(side, Number(event.target.value))} onBlur={() => setDragging(null)} onPointerUp={() => setDragging(null)}/>;
  const field = (side: keyof Times, label: string) => <label>
    <span>{label}</span>
    <input type="number" step=".1" value={typing?.side === side ? typing.text : shot[side]} onChange={event => type(side, event.target.value)} onBlur={finish}/>
    <small>sec</small>
  </label>;
  const percent = (seconds: number) => 100 * seconds / (reach.end - reach.start) + "%";
  return <div>
    <div className="trim-bar">
      <span className="trim-bar-clip" style={{ left: percent(shot.start - reach.start), width: percent(shot.end - shot.start) }}/>
      {handle("start", "Start of the Clip")}{handle("end", "End of the Clip")}
    </div>
    <div className="trim-reach"><span>{formatMoment(reach.start)}</span><span>Scene footage</span><span>{formatMoment(reach.end)}</span></div>
    <div className="trim-fields">{field("start", "IN")}{field("end", "OUT")}</div>
  </div>;
}
