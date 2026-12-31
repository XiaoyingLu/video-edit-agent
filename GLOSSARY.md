# Video Edit Agent

A local-first editor that turns personal footage into a reviewed, rendered film.

## Language

**Edit**:
Everything the person can change about the film: its shape, story, Clips, music, titles and captions. The film is made from it at export. A first draft is the Edit as the AI first builds it.
_Avoid_: Timeline, edit document, edit decisions, project

**Scene**:
A continuous stretch of source footage found by scene detection. One Scene can supply several Clips.
_Avoid_: Shot, story scene

**Story beat**:
A part of the story, such as the opening or the ending. In the browser it holds Clips; on the command line it is planned as Shots, which Clips then fill.
_Avoid_: Scene, planned scene

**AI helper**:
What people see Ollama called: the program that runs the AI models beside the editor. Messages say "Ollama" only when the person has to open, download or update it.
_Avoid_: AI service, model server, backend

**AI director**:
The part of the browser editor that writes a film's story: it watches the footage, reads the description and chooses the Story beats and the Scenes for each. Fixed rules then cut the Clips. Its first story becomes the first draft by itself; later ones only when the person asks for a new draft.
_Avoid_: AI assistant, story writer, agent

**Note**:
What the person tells the AI director to change in the film, in their own words. The director turns it into changes, and the film says what each Note changed. It isn't a chat: the director never asks back.
_Avoid_: Prompt, message, command, feedback

**Shot**:
A planned moment in the command line's storyboard that needs footage. A Clip fills it. The browser has no Shots.
_Avoid_: Clip, scene

**Clip**:
A trimmed piece of a source video placed in the Edit, with its own in and out points and position. It comes from a Scene, but can cross into others if analyzing the footage again moves them.
_Avoid_: Shot, scene, segment

**Pace**:
How long the Clips of a draft are: slow, moderate or fast. The description sets it. It says nothing about the speed of the footage, which always plays at its own speed.
_Avoid_: Speed, tempo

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

**Caption**:
Words shown on screen for speech in the footage. It belongs to the footage, so it appears in every Clip that includes that moment.
_Avoid_: Subtitle, transcript, title
