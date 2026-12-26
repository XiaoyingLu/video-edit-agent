import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Check, Clapperboard, Download, Film, FolderOpen, Scissors, Sparkles, X } from "lucide-react";
import { AnalysisStatus } from "./AnalysisStatus";
import { notResponding, problemIn, sendToSave } from "./autoSaver";
import { CreatePage } from "./CreatePage";
import { detailsOf, DetailsSaver, emptyDetails, type Details } from "./detailsSaver";
import { buildShots, describeShots, filmSeconds, toEditClips, type Shot } from "./edits";
import { EditSaver, loadEdit, shapes, type Shape } from "./editSaver";
import { planFilm } from "./film";
import { EditWorkspace, type Tool } from "./EditWorkspace";
import { FilmPreview } from "./FilmPreview";
import { clipsForStory, findTrims, fitClips, targetSeconds, undoTrims, type Trims, type AcceptedStory, type StoryDraft } from "./story";
import { ProjectLibrary } from "./ProjectLibrary";
import { StoryPanel, useStories } from "./StoryPanel";
import { TopBar } from "./TopBar";

type LoadedFilm = { scenes: any[]; shots: Shot[]; saver: EditSaver };

/** The Scenes from the last analysis that finished, or null when there isn't one. */
const loadScenes = async (projectId: string): Promise<any[] | null> => {
  const response = await fetch("/api/projects/" + projectId + "/analysis");
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("Could not load the analysis");
  return (await response.json()).scenes ?? [];
};

type Stage = "Create" | "Edit" | "Export";

export default function App() {
  const [stage, setStage] = useState<Stage>("Create");
  const [tool, setTool] = useState<Tool>("Story");
  const [shots, setShots] = useState<Shot[]>([]);
  const [scenes, setScenes] = useState<any[]>([]);
  const storyTrims = useRef<Trims>(new Map());
  // The order before a story was used, until the project is left.
  const [beforeStory, setBeforeStory] = useState<{ shots: Shot[]; story: AcceptedStory | null } | null>(null);
  const [active, setActive] = useState(1);
  // The open project's details, or those typed for the next project.
  const [details, setDetails] = useState<Details>(emptyDetails);
  const [detailsSaver, setDetailsSaver] = useState<DetailsSaver | null>(null);
  const [notice, setNotice] = useState("");
  const [noticeIsError, setNoticeIsError] = useState(false);
  // The open film's shape, or the one chosen for the next project.
  const [shape, setShape] = useState<Shape>("16:9");
  const [saver, setSaver] = useState<EditSaver | null>(null);
  const shownSaver = useRef(saver);
  shownSaver.current = saver;
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  // A project is being made, or its footage is being added.
  const [busy, setBusy] = useState(false);
  const [projectId, setProjectId] = useState<string | null>(null);
  const openName = projectId ? details.name.trim() || (detailsSaver?.savedName ?? "") : "";
  const [hasMedia, setHasMedia] = useState(false);
  const [analysisStatus, setAnalysisStatus] = useState("not_started");
  const [analysisProgress, setAnalysisProgress] = useState<Record<string, unknown>>({});
  const [startingAnalysis, setStartingAnalysis] = useState(false);
  const [previewVolume, setPreviewVolume] = useState(1);
  const [exportResolution, setExportResolution] = useState("1080p");
  const [exportFrameRate, setExportFrameRate] = useState(24);
  const [exporting, setExporting] = useState(false);
  const [projects, setProjects] = useState<any[] | null>(null);
  const [showProjectLibrary, setShowProjectLibrary] = useState(false);
  // Counts what the person asked to see, so that a slow answer can't replace something newer.
  const visit = useRef(0);
  const shownProject = useRef(projectId);
  shownProject.current = projectId;
  const exportShots = shots.filter(shot => shot.selected && shot.sourceVideoPath);
  const film = useMemo(() => planFilm(shots), [shots]);
  const mediaUrl = (source: string) => "/api/projects/" + projectId + "/media/" + source.split("/").map(encodeURIComponent).join("/");
  // Whole seconds, so every page shows the same length.
  const total = useMemo(() => Math.round(filmSeconds(shots)), [shots]);
  // The preview joins every clip with a cut, so transitions make the exported film shorter.
  const transitionNote = "Transitions appear in the exported video" + (film.seconds - filmSeconds(shots) > 0.5 ? ", which will be about " + total + " seconds long." : ".");
  /** Change which footage clips show, and describe them by the scenes they show now. */
  const recut = (change: (shots: Shot[]) => Shot[]) => setShots(prev => describeShots(projectId ?? "", scenes, change(prev)));
  const announce = (message: string, isError = /could not|failed|error|missing|invalid|unavailable|not found/i.test(message)) => {
    setNotice(message);
    setNoticeIsError(isError);
    if (!isError) window.setTimeout(() => setNotice(current => current === message ? "" : current), 5000);
  };
  const { stories, browsing, browse, write: writeStories, accept: acceptStory, edit: editStory } = useStories(projectId, shots.length > 0, analysisStatus === "completed", saver, announce);
  // The words belong to clips, so they go when none of those clips are left.
  const story = stories?.accepted && shots.some(shot => shot.beat !== undefined) ? stories.accepted : null;
  const scenePicture = (sceneId: string) => {
    const frame = scenes.find(scene => scene.scene_id === sceneId)?.observations?.[0]?.frame_path;
    return frame ? "/api/projects/" + projectId + "/frames/" + frame.split("/").map(encodeURIComponent).join("/") : "";
  };
  const applyStory = (draft: StoryDraft) => {
    if (!projectId) return;
    setBeforeStory({ shots, story });
    const clips = clipsForStory(undoTrims(toEditClips(shots), storyTrims.current), scenes, draft);
    const fitted = fitClips(clips, targetSeconds(details.target_duration)?.max ?? Infinity);
    storyTrims.current = findTrims(clips, fitted);
    const ordered = buildShots(projectId, scenes, fitted, details.brief, details.target_duration);
    setShots(ordered);
    setActive(ordered[0]?.id ?? 0);
    acceptStory({ title: draft.title, idea: draft.idea, beats: draft.beats.map(({ name, line }) => ({ name, line })) });
  };
  const undoStory = () => {
    if (!beforeStory) return;
    recut(() => beforeStory.shots);  // The footage may have been analyzed again since.
    acceptStory(beforeStory.story);
    setBeforeStory(null);
  };
  const changeDetails = (changes: Partial<Details>) => {
    const changed = { ...details, ...changes };
    setDetails(changed);
    detailsSaver?.change(changed);
  };
  /** Load a project's saved film, or its first draft. The page stays as it is until showFilm. */
  const loadFilm = async (id: string, analyzed: boolean, { brief, target_duration }: Details): Promise<LoadedFilm> => {
    const saved = await loadEdit(id);
    // Saved Clips open with the last analysis that finished, even if a later one failed or is still running.
    const found = analyzed || saved.clips.length ? await loadScenes(id) : null;
    if (analyzed && !found) throw new Error("Could not load the analysis");
    const scenes = found ?? [];
    const shots = found ? buildShots(id, scenes, saved.clips, brief, target_duration) : [];
    const opened = { shape: saved.shape, clips: shots.length ? toEditClips(shots) : saved.clips };
    return { scenes, shots, saver: new EditSaver(id, saved.revision, opened, saved.clips.length > 0) };
  };
  const showFilm = ({ scenes, shots, saver }: LoadedFilm) => {
    setScenes(scenes);
    setShots(shots);
    setShape(saver.opened.shape);
    setSaver(saver);
    setActive(shots[0]?.id ?? 0);
    setBeforeStory(null);
    storyTrims.current = new Map();
  };
  /** Show a project's details, and save each change to them. */
  const showDetails = (id: string, opened: Details) => {
    if (id !== projectId) setTool("Story");
    setProjectId(id);
    setDetails(opened);
    setDetailsSaver(new DetailsSaver(id, opened, async () => { await shownSaver.current?.keepDraft(); }));
  };
  /** Save what is still waiting before another project replaces it on the page. */
  const leaveProject = async () => {
    try {
      await saver?.finish();
      await detailsSaver?.finish();
    } catch (error) {
      throw new Error("Could not leave this film, because its changes aren't saved. " + (error as Error).message);
    }
  };
  /** Save what is waiting, then load what replaces it. Starts again if something on the page is changed meanwhile. */
  const replaceWith = async <Loaded,>(saveWaiting: () => Promise<void> | undefined, load: () => Promise<Loaded>) => {
    for (;;) {
      await saveWaiting();
      const film = saver?.latest;
      const typed = detailsSaver?.latest;
      const loaded = await load();
      if (saver?.latest === film && detailsSaver?.latest === typed) return loaded;
    }
  };
  /** Add the chosen videos to a project without any. Returns whether analyzing them has started. */
  const uploadFootage = async (id: string) => {
    const form = new FormData();
    selectedFiles.forEach(file => form.append("files", file));
    const upload = await fetch("/api/projects/" + id + "/media", { method: "POST", body: form }).catch(() => null);
    if (!upload?.ok) {
      // Only the answer may have been lost. Sending the videos again would add them twice.
      const project = await fetch("/api/projects/" + id).then(response => response.json()).catch(() => null);
      if (!project?.media?.length) throw new Error(upload ? await problemIn(upload, "Something went wrong.") : notResponding);
    }
    setHasMedia(true);
    setSelectedFiles([]);
    const analysis = await fetch("/api/projects/" + id + "/analyze", { method: "POST" }).catch(() => null);
    const project = analysis?.ok ? await analysis.json().catch(() => null) : null;
    setAnalysisStatus(project?.analysis_status ?? "failed");
    setAnalysisProgress(project?.analysis_progress ?? {});
    return project !== null;
  };
  const analysisNotice = (started: boolean) => started ? "Analysis has started automatically." : "Analysis could not start. You can retry it here.";
  const createProject = async () => {
    visit.current++;
    setBusy(true);
    let created = false;
    try {
      const response = await fetch("/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...details, format: shape }),
      });
      if (!response.ok) throw new Error(await problemIn(response, "Could not create project"));
      const project = await response.json();
      created = true;
      // Open it before the upload, so that a failed upload can be tried again without making another project.
      showDetails(project.id, detailsOf(project));
      showFilm({ scenes: [], shots: [], saver: new EditSaver(project.id, 0, { shape, clips: [] }, false) });
      if (selectedFiles.length) {
        const started = await uploadFootage(project.id);
        announce("Project created with " + selectedFiles.length + " video file(s). " + analysisNotice(started));
      } else {
        announce("Project created.");
      }
      setStage("Edit");
    } catch (error) {
      const problem = error instanceof Error ? error.message : "Could not connect to the local project service.";
      announce(created ? "The project was created, but its videos could not be added. " + problem : problem, true);
    } finally {
      setBusy(false);
    }
  };
  const addFootage = async () => {
    if (!projectId) return;
    setBusy(true);
    try {
      const started = await uploadFootage(projectId);
      announce("Footage added. " + analysisNotice(started));
      setStage("Edit");
    } catch (error) {
      announce("The videos could not be added. " + (error as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  const openProject = async (id: string, openStage: Stage = "Edit") => {
    const asked = ++visit.current;
    try {
      const { project, opened, film } = await replaceWith(leaveProject, async () => {
        const response = await fetch("/api/projects/" + id);
        if (!response.ok) throw new Error("Could not open this project");
        const project = await response.json();
        const opened = detailsOf(project);
        return { project, opened, film: await loadFilm(id, project.analysis_status === "completed", opened) };
      });
      if (asked !== visit.current) return;
      showDetails(id, opened);
      showFilm(film);
      setSelectedFiles([]);
      setHasMedia((project.media ?? []).length > 0);
      setAnalysisStatus(project.analysis_status ?? "not_started");
      setAnalysisProgress(project.analysis_progress ?? {});
      setStage(openStage);
      setShowProjectLibrary(false);
      announce("Project reopened.");
    } catch (error) {
      if (asked === visit.current) announce(error instanceof Error ? error.message : "Could not open project.", true);
    }
  };
  /** Close the open project and show an empty Create page. */
  const newProject = async () => {
    const asked = ++visit.current;
    try {
      await replaceWith(leaveProject, async () => undefined);
    } catch (error) {
      announce((error as Error).message, true);
      return;
    }
    if (asked !== visit.current) return;
    setProjectId(null);
    setSaver(null);
    setDetailsSaver(null);
    setScenes([]);
    setShots([]);
    setBeforeStory(null);
    storyTrims.current = new Map();
    setHasMedia(false);
    setAnalysisStatus("not_started");
    setAnalysisProgress({});
    setDetails(emptyDetails);
    setShape("16:9");
    setSelectedFiles([]);
    setNotice("");
    setStage("Create");
  };
  const showProjects = async () => {
    setProjects(null);
    setShowProjectLibrary(true);
    try {
      await detailsSaver?.finish().catch(() => undefined);  // So the list has the latest name.
      const response = await fetch("/api/projects");
      if (!response.ok) throw new Error("Could not load projects");
      setProjects(await response.json());
    } catch (error) {
      announce(error instanceof Error ? error.message : "Could not load projects.");
      setShowProjectLibrary(false);
    }
  };
  const renameProject = async (id: string, name: string) => {
    try {
      if (id === projectId && detailsSaver) {
        // The same name can be waiting to be saved in Create.
        changeDetails({ name });
        await detailsSaver.finish();
      } else {
        await sendToSave("/api/projects/" + id, "PATCH", { name });
      }
      setProjects(previous => previous && previous.map(item => item.id === id ? { ...item, name } : item));
      return true;
    } catch {
      announce("Could not rename the project. Check that the editor is still running, then try again.", true);
      return false;
    }
  };

  const startAnalysis = async () => {
    if (!projectId || !hasMedia) return;
    setStartingAnalysis(true);
    try {
      const response = await fetch("/api/projects/" + projectId + "/analyze", { method: "POST" });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail ?? "Could not start footage analysis");
      }
      const project = await response.json();
      if (shownProject.current !== projectId) return;
      setAnalysisStatus(project.analysis_status);
      setAnalysisProgress(project.analysis_progress ?? {});
      announce("Footage analysis started. You can keep this page open while scenes are being prepared.");
    } catch (error) {
      announce(error instanceof Error ? error.message : "Could not start footage analysis.");
    } finally {
      setStartingAnalysis(false);
    }
  };

  useEffect(() => {
    if (!projectId || !["queued", "running"].includes(analysisStatus)) return;
    let cancelled = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const response = await fetch("/api/projects/" + projectId);
        if (!response.ok) throw new Error("Could not read project status");
        const project = await response.json();
        // Load the film first: changing the status ends this polling effect.
        let loaded: LoadedFilm | null = null;
        let newScenes: any[] | null = null;
        let unsaved = false;
        if (project.analysis_status === "completed" && shots.length) {
          // The film on the page stays, with everything the person is doing. Only its descriptions change.
          newScenes = await loadScenes(projectId);
          if (!newScenes) throw new Error("Could not load the analysis");
        } else if (project.analysis_status === "completed") {
          await saver?.finish().catch(() => undefined);
          // Keep changes that can't be saved on the page. The save status says what to do.
          unsaved = ["failed", "outdated"].includes(saver?.getStatus().state ?? "");
          if (!unsaved) loaded = await replaceWith(() => saver?.finish(), () => loadFilm(projectId, true, detailsSaver?.latest ?? details));
        }
        if (cancelled) return;
        setAnalysisStatus(project.analysis_status);
        setAnalysisProgress(project.analysis_progress ?? {});
        if (newScenes) {
          const found = newScenes;
          setScenes(found);
          setShots(prev => describeShots(projectId, found, prev));
          announce("Analysis complete. Your film stays as it was.", false);
        } else if (loaded) {
          showFilm(loaded);
          announce("Analysis complete. Your first draft is ready.");
        } else if (unsaved) {
          announce("Analysis is complete, but your latest changes aren't saved, so the film stays as it is.", true);
        } else if (project.analysis_status === "failed") {
          announce(project.analysis_error || "Footage analysis failed. You can retry.");
        }
      } catch (error) {
        if (!cancelled) announce(error instanceof Error ? error.message : "Could not refresh analysis status.", true);
      }
      if (!cancelled && ["queued", "running"].includes(analysisStatus)) {
        timer = window.setTimeout(refresh, 2500);
      }
    };
    timer = window.setTimeout(refresh, 1000);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [projectId, analysisStatus, saver]);

  const exportVideo = async () => {
    if (!projectId || !saver || !exportShots.length || exporting) return;
    setExporting(true);
    try {
      // The export uses the saved film, so save the one on the page first.
      await saver.save().catch(error => { throw new Error("Could not save the film before exporting it. " + error.message); });
      const response = await fetch("/api/projects/" + projectId + "/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          revision: saver.revision,
          resolution: exportResolution,
          frame_rate: exportFrameRate,
        }),
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail ?? "Video export failed");
      }
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = openName.replace(/[^a-z0-9-_]+/gi, "-") + ".mp4";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
      announce("Your video has been rendered and downloaded.");
    } catch (error) {
      announce(error instanceof Error ? error.message : "Video export failed.", true);
    } finally {
      setExporting(false);
    }
  };

  useEffect(() => {
    // Without Clips on the page, such as during analysis, keep the ones the project opened with.
    saver?.change({ shape, clips: shots.length ? toEditClips(shots) : saver.opened.clips });
  }, [saver, shape, shots]);

  const tooShort = total < (targetSeconds(details.target_duration)?.min ?? 0) ? "This makes a film of about " + total + " seconds. You asked for " + details.target_duration + "." : undefined;
  const storyDrafts = stories && <StoryPanel stories={stories} browsing={browsing} onBrowse={browse} story={story} pictureOf={scenePicture} onWrite={analysisStatus === "completed" ? writeStories : undefined} onUse={applyStory} onEdit={editStory} onSave={acceptStory} onUndo={beforeStory ? undoStory : undefined} tooShort={tooShort}/>;

  const stages: { name: Stage; detail: string; icon: typeof Film }[] = [
    { name: "Create", detail: "Add your footage", icon: FolderOpen },
    { name: "Edit", detail: "Polish your film", icon: Scissors },
    { name: "Export", detail: "Preview & export", icon: Clapperboard },
  ];

  return <div className={"app-shell" + (stage === "Edit" ? " editing" : "")}>
    <TopBar project={projectId && saver && detailsSaver ? { name: openName, film: saver, details: detailsSaver } : null} busy={busy} onShowProjects={showProjects} onNewProject={newProject} onReload={() => projectId && openProject(projectId, stage)}/>

    <main>
      <div className="page-wrap">
        {stage !== "Edit" && <div className="page-heading"><div><div className="eyebrow"><Sparkles size={13}/> YOUR STORY, BEAUTIFULLY EDITED</div><h1>{stage === "Create" ? "Start with an idea." : "Ready for the world."}</h1><p>{stage === "Create" ? "Tell us what you want to remember. We'll help bring it to life." : "One last look before your film is ready to share."}</p></div></div>}
        <nav className="stepper" aria-label="Steps">{stages.map((s, i) => <button key={s.name} aria-current={stage === s.name ? "step" : undefined} disabled={busy || s.name !== "Create" && !projectId} className={`step ${stage === s.name ? "current" : ""} ${stages.findIndex(x=>x.name===stage)>i ? "complete" : ""}`} onClick={() => setStage(s.name)}><span className="step-icon">{stages.findIndex(x=>x.name===stage)>i ? <Check size={15}/> : <s.icon size={15}/>}</span><span className="step-copy"><b>{s.name}</b><small>{s.detail}</small></span></button>)}</nav>

        {stage === "Create" && <CreatePage details={details} onChange={changeDetails} shape={shape} onShape={setShape} open={projectId !== null} hasMedia={hasMedia} files={selectedFiles} onFiles={setSelectedFiles} onProblem={message => announce(message, true)} busy={busy} onCreate={createProject} onAddFootage={addFootage} onContinue={() => setStage("Edit")}/>}

        {stage === "Edit" && <>
          <AnalysisStatus status={analysisStatus} progress={analysisProgress} hasFilm={shots.length > 0} hasMedia={hasMedia} starting={startingAnalysis} onRetry={startAnalysis} onAddFootage={() => setStage("Create")}/>
          {shots.length > 0 && <EditWorkspace key={projectId} tool={tool} onTool={setTool} story={{ description: details.brief, onChangeDescription: () => setStage("Create"), drafts: storyDrafts, story, onEdit: editStory, onSave: acceptStory }} shots={shots} scenes={scenes} film={film} shape={shape} urlOf={mediaUrl} volume={previewVolume} onVolume={setPreviewVolume} note={transitionNote} active={active} onActive={setActive} onChange={recut} onAnnounce={message => announce(message, false)} onExport={() => setStage("Export")}/>}
        </>}

        {stage === "Export" && <div className="export-layout"><section className="export-preview"><FilmPreview key={projectId} film={film} shape={shape} urlOf={mediaUrl} volume={previewVolume} onVolume={setPreviewVolume}/><div className="export-meta"><div><h2>{openName}</h2><p>{exportShots.length ? "Play your whole film before you export it." : "Your film preview will appear here once clips are ready."}</p></div><span className="pill"><Film size={12}/> {exportShots.length ? "Live preview" : "No preview"}</span></div>{exportShots.length > 0 && <p className="export-transitions">{transitionNote}</p>}</section><section className="export-settings"><span className="field-label">EXPORT SETTINGS</span><h2>Make it yours to keep.</h2><p>Choose how you'd like to share your film.</p><label className="field-label">VIDEO SIZE</label><select className="text-input" value={exportResolution} onChange={event=>setExportResolution(event.target.value)}><option value="1080p">1080p · Full HD</option><option value="4k">4K · Ultra HD</option><option value="720p">720p · HD</option></select><label className="field-label" htmlFor="export-shape">SHAPE</label><select
  id="export-shape"
  className="text-input"
  value={shape}
  onChange={event => setShape(event.target.value as Shape)}
>
  {shapes.map(name => <option key={name}>{name}</option>)}
</select><label className="field-label">FRAME RATE</label><select
  className="text-input"
  value={exportFrameRate}
  onChange={event => setExportFrameRate(Number(event.target.value))}
>
  <option value={24}>24 fps · Cinematic</option>
  <option value={30}>30 fps · Standard</option>
  <option value={60}>60 fps · Smooth</option>
</select><button className="primary-button export-button" disabled={!projectId || !exportShots.length || exporting} onClick={exportVideo}><Download size={16}/> {exporting ? "Rendering video…" : "Render & download MP4"}</button><small className="export-note">{exporting ? "Rendering and validating your selected clips. This may take a few minutes." : "Your selected clips will be rendered into a downloadable MP4."}</small></section></div>}
        <footer className="page-footer"><span>Made for the moments that matter.</span><span>FRAME <span className="footer-dot">●</span> AI VIDEO EDITOR</span></footer>
      </div>
    </main>
    {showProjectLibrary && <ProjectLibrary projects={projects} onOpen={openProject} onRename={renameProject} onClose={() => setShowProjectLibrary(false)}/>}
    {notice && <div className={"toast " + (noticeIsError ? "toast-error" : "toast-info")} role={noticeIsError ? "alert" : "status"} aria-live={noticeIsError ? "assertive" : "polite"}>{noticeIsError ? <AlertCircle size={16}/> : <Check size={16}/>}{notice}<button onClick={()=>setNotice("")} aria-label="Dismiss notification"><X size={14}/></button></div>}
  </div>;
}
