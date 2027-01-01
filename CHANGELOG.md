# Changelog

All notable changes to this project will be documented here.

The project has not published a tagged release yet. Until the first release,
this file records the development baseline rather than implying a stable
semantic-versioning history.

## Unreleased

- The editor starts again by itself when Docker does, unless you stopped it. Unfinished work then
  continues. To use this, run `docker compose up -d --build web-api web` once.
- The film keeps its place when you switch between Create, Edit and Export. It pauses when you leave a step,
  and is at the same moment when you come back.
- The time left of an analysis no longer counts a Scene that has just been described.
- On a Mac, an analysis, save or export no longer fails with "Unterminated string" when Docker's shared
  folder returns a file cut short. The file is read again.
- The page says when the editor itself has stopped: "The editor has stopped. Open Docker and start it
  again." The banner comes within about 10 seconds, also when nothing is being saved, and not for one
  lost or slow answer or while a computer wakes up. Meanwhile nothing can be changed and the preview
  pauses. Once the editor is back, the banner goes and the changes are saved, without a reload.
  Closing the tab with changes that aren't saved asks first, now also if another tab changed the
  film.
- AI models that have just finished downloading are no longer offered again for a moment.
- The editor says that something won't fit on the disk before anybody waits for it. Create refuses
  videos that clearly don't fit, before a project is made, and says how much space they need and how
  much is free. Export warns when a video may not fit, with the most it can take, and still makes it.
  Both messages go by themselves once there is space. If the disk fills up midway, the unfinished
  file is removed, everything from before stays, and the message says so. Uploads are now saved
  once instead of twice, so they need half the space. The web API has the checks at
  `/api/disk-space` and `/api/projects/{id}/exports/space`, and answers 507 when the disk is full.
- A film can be made without the AI. While an analysis waits for the AI helper, or after "Stop",
  "Continue without AI" makes a draft of the Scenes found so far, in filming order and with no
  story. "Describe the Scenes" adds descriptions later and leaves the film as it is. If the AI
  helper or a model is missing, "Make a new draft" now also offers "Make a simple draft", which
  picks Scenes by the words in the description. A first draft that waits for the AI helper is made
  by itself once that runs. After a simple draft was chosen nothing is replaced, but Story says
  when the AI director can write a story. The web API has `/api/projects/{id}/analysis/without-ai`,
  and Scenes that were not described are `skipped` in the analysis.
- The editor downloads the AI models that are missing, so nobody has to type commands. It shows them
  as one item with their size, such as "AI models, 4.2 GB", on Create and where they are needed, and
  downloads nothing before the click. One progress bar covers them all. The download goes on without
  the page, waits for Ollama if that stops, and continues where it was, also after a restart. It is
  refused only when it clearly won't fit, and then says how much space is needed and free. An
  analysis or first draft that waited for a model starts by itself. People who set other models are
  offered those. `gemma4` is offered separately as "Better AI director", which is optional. The web
  API has the downloads at `/api/ai-models`.
- Analysis no longer fails without the AI helper. It finds every Scene and its pictures, then
  pauses and says why: Ollama isn't running, is too old or doesn't have the model. It looks again
  every few seconds and carries on by itself, without repeating anything. The same happens if
  Ollama stops partway, so a stopped Ollama never leaves Scenes without a description. A paused
  analysis stays paused after a restart, can be stopped, and holds up no other project and no
  export. In the web API, a project's `analysis_status` is then `paused`.
- Create says when the AI helper, Ollama, isn't running or is too old, before a long upload, and
  what to do about it. The message goes by itself once that is fixed, and blocks nothing. Each
  story and note checks again before it starts. If a model runs out of memory, the
  message says so and what to do. Technical errors are behind "Show details", with a button to copy
  them. In the browser editor, too little memory no longer stops an analysis: on Windows and Linux
  it is a warning, and on a Mac nothing is said, because only Docker's memory can be seen there.
  Chrome 159 and later can tell a Mac with less than 16 GB, and then the editor warns once. The
  default models need Ollama 0.30.0 or newer.
- An export goes ahead of analysis, so the video is ready sooner. Analysis pauses in every project
  when it has finished the Scene it is describing, says "Paused while your film exports" and
  continues by itself, without repeating anything, once no export is running or waiting. The AI
  director can write a story or follow a note beside an export.
- An export carries on without the page. "Export video" takes the film as it is at that moment, so
  people can keep editing or close the tab, and an export starts again by itself if the editor was
  stopped. Export shows how far the video has got, with "Cancel". One export runs at a time, and
  the others wait and say so. Finished videos stay in Export with their date, resolution and frame
  rate, to download at any time, so they no longer download by themselves. A cancelled or failed
  export leaves no partial video and offers "Try again". If one Clip caused the failure, the
  message names it and leads to it, and the technical error is behind "Show details". In the web
  API, `/api/projects/{project_id}/exports` replaces `/export`.
- People can tell the AI director what to change, such as "make the ending calmer" or "end with the
  puppy". A note can change which Scenes are used, their order, the parts, the words, the pace and
  the length. The director lists the changes and picks the Scenes, and fixed rules make them, so
  parts that a note isn't about keep their Clips. Story lists the notes and what each one really
  changed. The film stays open and editable meanwhile, and "Go back" returns to it. A note that
  can't be followed says why, changes nothing and stays there to be reworded. Notes need `gemma4`,
  because smaller models often misunderstand them. The web API takes notes at
  `/api/projects/{project_id}/notes`.
- Story has "Make a new draft", in place of asking the AI director for a story and then using it.
  It starts over with the current description and target length, and keeps the shape. If the film
  was changed by hand, a warning comes first. The film stays open and editable until the new draft
  takes its place, and "Go back" returns to it, with the changes made meanwhile. A draft can be
  cancelled, and one that is cancelled or fails changes nothing. Someone who is playing the film
  isn't interrupted. The film's story says why the director chose it.
- The first film is made by itself. Once the footage is analyzed, the AI director writes a story
  and the editor opens the film cut from it, in projects that have never had a film. Without a
  description, the story comes from the footage alone. If someone is watching a Scene, the film
  waits behind "Your draft is ready". The browser tab's title says "Draft ready".
- If the director finds no story in two tries, the editor makes a simpler draft by matching the
  words in the description, says so and offers "Try again". Without Ollama or one of its models,
  it says what is missing, and people can try again or choose "Make a simple draft". Footage with
  fewer than three described Scenes becomes a film without a story.
- If the description changes after the director has read it, Story says that a new draft follows it.
- Before there is a first draft, Edit shows the Scenes found so far. They can be watched and the
  description can be changed meanwhile. The analysis has one bar, one plain line, such as
  "Describing Scene 6 of 20", and a rough time left once there is enough to go by. The browser
  tab's title shows the progress too. Beside a film, the progress is one row above it.
- "Stop" ends an analysis and keeps what is finished, and "Continue" carries on from there. A
  stopped analysis stays stopped after a restart.
- Scenes are described while later ones are still being found, instead of after every video has
  been searched. Found Scenes are saved with their pictures, so stopping the editor partway loses
  neither found nor described Scenes. The web API gives the Scenes found so far and how far each
  video is, at `/api/projects/{project_id}/analysis/so-far`. The finished analysis is the same.
- Drafts have a pace and come close to the target length. The description sets the pace: slow
  (Clips of 4 to 8 seconds), moderate (2.5 to 5) or fast (1 to 3.5). Story beats share the time,
  so that one of them can't take most of the film. The first Clip of a later beat enters with a
  dissolve, except in fast films. If there is too little footage, the film is shorter and Story
  says so. Clips that the person changed stay as they are, where a story used to shorten them.
- The AI director keeps the order things happened if the description asks for it, and names the
  Story beats in a short extra request, after their Scenes are certain.
- Drafts use the sharpest, steadiest and best-lit moments of each Scene instead of its start or
  middle, and leave out blurred, shaking and dark parts. A long Scene can supply several Clips.
  Using a story does the same for new and shortened Clips, and keeps the Clips of a Story beat in
  filming order. Each video is looked at once, at the end of the analysis. Projects analyzed
  earlier get this in the background when they are opened, without describing Scenes again.
- The server makes the first draft and cuts the film from a story, so neither needs an open
  page. The first draft is saved as soon as the footage is analyzed. Changing the description or
  length later never changes it. Changes made while a story is being applied are kept for
  "Go back", and a story that can't be used leaves the film as it was.
- One video or Scene that fails no longer stops the analysis. A Scene that can't be described
  says "No description": the first draft and the AI director leave it out, and it can still be
  used by hand. A video that can't be read is named, with the reason. "Try again" does only
  what failed. If nothing worked, the analysis says so.
- Analyzing footage asks the vision model once for each Scene instead of four times, and
  progress counts Scenes. Portrait videos no longer take longer than landscape ones. The new
  default model is `qwen3-vl:2b-instruct`, which allows commercial use; get it with
  `ollama pull qwen3-vl:2b-instruct`. A model set in `.env` is kept, including the earlier
  default `qwen2.5vl:3b`, and so are finished analyses. The pictures of a Scene now share its
  labels, such as mood and shot scale.
- Analyzing footage and writing a story continue by themselves after the editor restarts,
  without repeating finished work. One project is worked on at a time and the others wait:
  a story goes first, then the project opened last. Work that stops the editor three times
  without getting further is given up, and can be tried again.
- The preview plays more smoothly in Safari. It starts with the original videos, and small
  copies replace them as they become ready, without losing the place in the film.
- A video that a browser can't play gets a copy that it can, and the editor says so. iPhone
  HDR videos keep their colors. Exports always use the originals. Copies are made while
  neither analysis nor an export is running, and are kept inside the project folder. A video
  replaced by another one with the same name gets a new copy, and a copy that failed is
  tried again later.
- Export shows what is in the film: its length, how many Clips it has, how many are left out
  and its shape. Each one leads to where it can be changed.
- A failed export says why, and that the film is as you left it. If a video is missing from
  the project, the message names it.
- The live preview shows every Transition as the export does, and blends the footage sound
  across it. Choosing a Transition shows its middle at once.
- Clips in an exported film start on time however many there are. Each Cut used to add up to
  a frame, so a film with many short Clips ran late and could lose footage at a Transition.
- The editor has three steps: Create, Edit and Export. Storyboard is gone. A Story tool in
  Edit shows the description and then the film as a script, with each Clip's picture,
  description and length. The AI director's story, its words and the Clips it leaves out are
  there too.
- A new project opens in Edit, which shows how the analysis is going, what went wrong if it
  failed, and "Retry analysis". The first draft appears there when it finishes.
- Edit is one workspace: a Clips tool beside a large preview, with a strip of the film's
  Clips below. The strip shows when each Clip starts in the exported film and how long the
  film is, and its arrows move the selected Clip. A trim bar shows the Clip's place in its
  Scene. Clips left out stay in a list, and come back with their trim, Transition and place.
  Everything works with a keyboard.
- Create shows the open project's name, description, target length and shape, and saves
  changes by itself. A new description or length doesn't change the film, and the shape
  is the same one as in Export. Going back to Create no longer makes a second project.
- Videos can be dropped onto the Create page. If they can't be uploaded, they can be
  sent again to the same project, and a project without footage can be given some.
- The browser editor has a top bar instead of a sidebar, with "All projects", the open
  project's name, its save status and "New project". Projects can be renamed in "All
  projects".
- Controls that did nothing and made-up information are gone from the browser editor,
  including the sample Clips, confidence scores and stock suggestions. The sample name
  and description are only examples now, and are never submitted. Older projects that
  still have the sample description are treated as having none.
- The browser editor contacts no other website. Its fonts come with the app.
- Adding footage to a project keeps its analysis and its saved film, and only the new
  videos are analyzed. Videos finished before an analysis stopped aren't analyzed again
  when others are added.
- Clips and stories keep the right pictures while footage is analyzed again, and when
  that fails. Pictures that no analysis uses any more are removed.
- A saved film opens and can be edited and exported when its last analysis failed, or
  while one is running. Changes made during an analysis are kept when it finishes.
- A saved film stays exactly as it was when its footage is analyzed again and its
  Scenes move. Clips that cross a Scene boundary can be saved, exported and trimmed
  up to the edges of the Scenes they touch, and a new draft never replaces a saved
  film. "Analyze again" is gone, and a failed analysis can still be retried.
- Films with `--music-ducking` no longer freeze, or fail when the first video has no
  sound, and the music now dips under the sound of the whole film. Drafts rendered
  before this are made again instead of reused.
- Titles can contain apostrophes, and subtitles work in folders whose names do.
- Using a story keeps the film within the length you asked for, by shortening its
  longest Clips.
- The editor has an AI director. It watches your footage, reads your description,
  writes the one story it thinks is best and says why. You can ask for another.
  Using a story puts the Clips in its order under named parts whose words you can
  change. The film from before is kept, so "Go back" swaps the two, also after a
  reload. The director uses
  `gemma4:latest` if installed, and otherwise `granite4.2:3b` for the writing. Set
  `VIDEO_STORY_MODEL` and `VIDEO_STORY_VISION_MODEL` to choose others.
- Exporting many 4K Clips no longer runs out of memory. Clips from large videos
  are prepared one at a time and then joined, which needs temporary disk space.
  If memory still runs out, the error says so.
- The browser editor's preview plays the whole film live, one Clip after another
  and with its sound, cropped like the export. It follows every change without
  reloading, has its own volume, and opens full screen. Transitions still appear
  only in the exported video.
- `render --dry-run` and `render-draft --dry-run` no longer freeze in the app's
  container on films that join several pieces of videos without sound.
- Exports and the `render` command show iPhone HDR footage in the colors Chrome
  shows, instead of flat and grey, and always mark films that contain HDR as
  ordinary (bt709) video.
- Local-first personal video analysis, story planning, footage matching,
  reviewable timelines, rendering, subtitles, and soundtrack workflows.
- Ollama vision support and opt-in Apple Silicon MLX providers, including
  Qwen3-VL.
- Resumable scene understanding, artifact provenance, and review workflows.
