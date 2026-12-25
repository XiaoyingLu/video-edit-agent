import { useState } from "react";
import type { Shot } from "./edits";
import { hasLength } from "./film";

type Times = { start: number; end: number };
type Props = {
  shot: Shot;
  /** How far the Clip can reach. */
  limits: Times;
  onTrim: (start: number, end: number) => void;
};

/** The selected Clip's in and out points. A time that doesn't fit isn't used while it is typed. */
export function TrimFields({ shot, limits, onTrim }: Props) {
  // The limits stay the same while typing, because a half-typed time can touch fewer Scenes.
  const [typing, setTyping] = useState<{ side: keyof Times; text: string; limits: Times } | null>(null);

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
  const field = (side: keyof Times, label: string) => <label>
    <span>{label}</span>
    <input type="number" step=".1" value={typing?.side === side ? typing.text : shot[side]} onChange={event => type(side, event.target.value)} onBlur={finish}/>
    <small>sec</small>
  </label>;
  return <div className="trim-fields">{field("start", "IN")}{field("end", "OUT")}</div>;
}
