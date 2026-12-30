# The browser saves its own Edit

The browser editor keeps everything the person can change (shape, Clips, music, titles and captions) in one versioned file, `edit.json`, beside `project.json`. Each export converts it into the timeline, titles and music settings the renderer needs. We chose this because the Edit should hold only the person's choices, while the command-line files also carry approvals, scores and target-length rules made for a different way of working.

## Considered Options

- **Adopt the command-line timeline (`optimized-timeline.json`).** One format for Clips, but every browser edit would have to satisfy approval and target-length rules, and titles and music would still live in other files.
- **Promote the edit document (`edit-document.json`).** It has video, audio and title tracks and looks made for the job. But it stores fixed start and end times, so one trim means rewriting every later Clip, and it doesn't record which Scene a Clip came from. It remains a copy of the command-line timeline.

## Consequences

- The browser and the command line share footage and its analysis, but each keeps its own version of the film. Neither reads or changes the other's, so a browser export must ignore command-line files such as `user-overrides.json`. Moving a film between them would need a deliberate import.
- The Edit is outside `.video-agent` because that folder mostly holds results that can be generated again, and the Edit can't be.
- Projects with only `edit-decisions.json` open from it, with their shape taken from `project.json`. The first save creates `edit.json` and leaves the old file untouched.
- The Edit also holds the story in use, and the Clips and story of the film before it, so that "Go back" can swap the two. The shape isn't part of the swap. Earlier editors kept the story in `.video-agent/story-accepted.json`, which is read until the film is next saved.
- The server also writes the Edit, in two cases: the first draft of a project without Clips, which the AI director's story or else the words in the description decide, and a film that the person has cut from a story, which keeps the film before it. The rules are in `film_draft.py`, which gets the best moments of the footage from `moments.py` and the length of the Clips from `film_pace.py`. The Edit notes which footage the drafts cut (`own_cuts`), so that a story can cut those Clips again without touching any that the person changed. Both create a new revision, like a save from the page. Until the person changes the first draft, a page that doesn't know about it can still save the shape.
- A new draft waits in the project until a page opens it, because only the page has changes that aren't saved yet. It cuts every Clip again. The Edit keeps the last two drafts as they were made (`drafts`), so that the page can tell whether the person has changed the film.
- A note to the AI director waits in the same way. What waits is a list of changes (`director-note.json`), not a film. They are made to the film as it is when the page opens it, so changes made meanwhile are kept. The rules are in `film_changes.py`. The notes belong to the Edit's story, so "Go back" takes them along, and a note planned for one version of the film is refused on another.
- An export works from a copy of the film's shape and Clips (`.video-agent/exports/`), made when the person asks for it and deleted when the export ends, so later changes don't reach the video. `project.json` lists the exports. "Try again" exports the film as it is then, because the person may have fixed the Clip that failed.
- The editor refuses to overwrite an Edit saved by a newer version of itself. It also refuses a save based on an out-of-date copy, such as one from a second tab, and asks the person to reload.
