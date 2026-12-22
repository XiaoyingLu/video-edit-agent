# Video Edit Agent

A local-first editor that turns personal footage into a reviewed, rendered film.

## Language

**Edit**:
Everything the person can change about the film: its shape, Clips, music, titles and captions. The film is made from it at export. A first draft is the Edit as the AI first builds it.
_Avoid_: Timeline, edit document, edit decisions, project

**Scene**:
A continuous stretch of source footage found by scene detection. One Scene can supply several Clips.
_Avoid_: Shot, story scene

**Story beat**:
A planned part of the story, such as the opening or the ending, made up of one or more Shots.
_Avoid_: Scene, planned scene

**Shot**:
A planned moment in the storyboard that needs footage. A Clip fills it.
_Avoid_: Clip, scene

**Clip**:
A trimmed piece of a Scene placed in the Edit, with its own in and out points and position.
_Avoid_: Shot, scene, segment

**Transition**:
How a Clip enters from the Clip before it. It belongs to the incoming Clip and overlaps the two, so it shortens the film.
_Avoid_: Effect

**Cut**:
An instant change from one Clip to the next, with no overlap. The first Clip in the film always enters with a Cut.
_Avoid_: Hard cut, no transition

**Music**:
The person's own song or sound file, played under the whole film.
_Avoid_: Soundtrack, audio track

**Footage sound**:
The sound recorded with the footage, which each Clip carries into the film.
_Avoid_: Original audio, clip audio

**Title**:
Words the person places over the footage. The film has three kinds: Opening title, Closing title and Clip title.
_Avoid_: Overlay, text, caption

**Opening title**:
The Title that belongs to the start of the film, whichever Clip is there.

**Closing title**:
The Title that belongs to the end of the film, whichever Clip is there.

**Clip title**:
A Title that belongs to one Clip and moves with it.
_Avoid_: Lower third
