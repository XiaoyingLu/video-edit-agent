import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Check, Clapperboard, Film, FolderOpen, Scissors, Sparkles, X } from "lucide-react";
import { useAiHelper, type Trouble } from "./aiHelper";
import { AnalysisStatus, type FailedVideo } from "./AnalysisStatus";
import { notResponding, problemIn, sendToSave } from "./autoSaver";
import { CreatePage } from "./CreatePage";
import { detailsOf, DetailsSaver, emptyDetails, type Details } from "./detailsSaver";
import { buildShots, describeShots, filmSeconds, toEditClips, type Shot } from "./edits";
import { DraftStatus, firstDraftOf, type FirstDraft } from "./DraftStatus";
import { EditSaver, loadEdit, type NewDraft, type SavedFilm, type Shape } from "./editSaver";
import { planFilm } from "./film";
import { EditWorkspace, type Tool } from "./EditWorkspace";
import { ExportList } from "./ExportList";
import { ExportPage, type ExportSettings, type FilmPart } from "./ExportPage";
import { FilmPreview, type FilmPlace } from "./FilmPreview";
import { shortFilmNote, type AcceptedStory } from "./story";
import { usePreviewCopies } from "./previewCopies";
import { projectFileUrl } from "./projectFiles";
import { ProjectLibrary } from "./ProjectLibrary";
import { StoryPanel, useStories } from "./StoryPanel";
import { tabTitle } from "./progress";
import { EditorStopped, useEditorStopped } from "./editorStatus";
import { WhileRunning } from "./StoppedBanner";
import { checkSpace, uploadCheck, useSpaceCheck } from "./diskSpace";
import { isActive, useExports } from "./exports";
import { AiHelperMessage } from "./TroubleMessage";
import { ModelDownload, useAiModels } from "./ModelDownload";
import { TopBar } from "./TopBar";
import { useFoundScenes, WaitingForDraft } from "./WaitingForDraft";

type Analysis = { scenes: any[]; failedVideos: FailedVideo[]; unfinishedVideos: string[] };
type LoadedFilm = Analysis & { shots: Shot[]; saver: EditSaver };

/** What the last analysis that finished has found, or null when there isn't one. */
const loadAnalysis = async (projectId: string): Promise<Analysis | null> => {
  const response = await fetch("/api/projects/" + projectId + "/analysis");
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("Could not load the analysis");
  const { scenes, failed_videos, unfinished_videos } = await response.json();
  return { scenes: scenes ?? [], failedVideos: failed_videos ?? [], unfinishedVideos: unfinished_videos ?? [] };
};

/** Why a project's last analysis failed. */
const analysisErrorOf = (project: any): Trouble | null =>
  project.analysis_error ? { message: project.analysis_error, details: project.analysis_error_details ?? null } : null;

type Stage = "Create" | "Edit" | "Export";

export default function App() {
  const [stage, setStage] = useState<Stage>("Create");
  const [tool, setTool] = useState<Tool>("Story");
  const [shots, setShots] = useState<Shot[]>([]);
  const [scenes, setScenes] = useState<any[]>([]);
  const [savedStory, setSavedStory] = useState<AcceptedStory | null>(null);
  // The film that "Go back" returns to.
  const [previous, setPrevious] = useState<SavedFilm | null>(null);
  // A new draft is being asked for, cancelled or opened.
  const [cutting, setCutting] = useState(false);
  // Counts the new drafts opened here. The tools start afresh with each, so that what someone is typing doesn't change the new film.
  const [draftsOpened, setDraftsOpened] = useState(0);
  const playingFilm = useRef(false);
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
  // Where the film was left in each step. Another project or draft starts afresh.
  const places = useMemo<Record<"Edit" | "Export", FilmPlace>>(() => ({ Edit: { current: null }, Export: { current: null } }), [saver, draftsOpened]);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  // A project is being made, or its footage is being added.
  const [busy, setBusy] = useState(false);
  const [projectId, setProjectId] = useState<string | null>(null);
  const openName = projectId ? details.name.trim() || (detailsSaver?.savedName ?? "") : "";
  const [hasMedia, setHasMedia] = useState(false);
  const [failedVideos, setFailedVideos] = useState<FailedVideo[]>([]);
  const [unfinishedVideos, setUnfinishedVideos] = useState<string[]>([]);
  const [analysisStatus, setAnalysisStatus] = useState("not_started");
  const [analysisError, setAnalysisError] = useState<Trouble | null>(null);
  const [analysisProgress, setAnalysisProgress] = useState<Record<string, unknown>>({});
  const [startingAnalysis, setStartingAnalysis] = useState(false);
  // How the first draft is going, until the page shows a film.
  const [firstDraft, setFirstDraft] = useState<FirstDraft | null>(null);
  const [changingDraft, setChangingDraft] = useState(false);
  // The first draft opened by itself, and nobody has done anything with it yet.
  const [isNewDraft, setIsNewDraft] = useState(false);
  const watchingScene = useRef(false);
  const [previewVolume, setPreviewVolume] = useState(1);
  const [exportSettings, setExportSettings] = useState<ExportSettings>({ resolution: "1080p", frameRate: 24 });
  const [startingExport, setStartingExport] = useState(false);
  const [projects, setProjects] = useState<any[] | null>(null);
  const [showProjectLibrary, setShowProjectLibrary] = useState(false);
  // Counts what the person asked to see, so that a slow answer can't replace something newer.
  const visit = useRef(0);
  const shownProject = useRef(projectId);
  shownProject.current = projectId;
  const film = useMemo(() => planFilm(shots), [shots]);
  // Until there is a film, people can watch the Scenes found so far.
  const waiting = !shots.length && (firstDraft !== null || ["queued", "running", "paused", "stopped"].includes(analysisStatus));
  const foundScenes = useFoundScenes(projectId, waiting);
  const [watchedId, setWatchedId] = useState("");
  const watched = waiting ? foundScenes.find(scene => scene.scene_id === watchedId) ?? foundScenes.at(0) : undefined;
  // Made again only for another Scene, so that a new description doesn't interrupt it. A Scene ends where
  // the next one begins, so leave out its last moment, or the preview would end on the next one's picture.
  const watchedFilm = useMemo(() => planFilm(watched ? [{ id: 1, start: watched.start_seconds, end: Math.max(watched.end_seconds - 0.05, watched.start_seconds + 0.01), selected: true, transition: "Cut", sourceVideoPath: watched.source_video_path }] : []), [watched?.source_video_path, watched?.start_seconds, watched?.end_seconds]);
  const { urlOf: mediaUrl, copies } = usePreviewCopies(projectId, waiting ? watchedFilm : film);
  // Whole seconds, so every page shows the same length.
  const total = useMemo(() => Math.round(filmSeconds(shots)), [shots]);
  /** Change which footage clips show, and describe them by the scenes they show now. */
  const recut = (change: (shots: Shot[]) => Shot[]) => setShots(prev => describeShots(projectId ?? "", scenes, change(prev)));
  const announce = (message: string, isError = /could not|failed|error|missing|invalid|unavailable|not found/i.test(message)) => {
    setNotice(message);
    setNoticeIsError(isError);
    if (!isError) window.setTimeout(() => setNotice(current => current === message ? "" : current), 5000);
  };
  const { stories, ask: askDirector, cancel: cancelStory, forgetDraft, note, typeNote, giveNote, refresh: refreshStories } = useStories(projectId, shots.length > 0, analysisStatus === "completed", saver, announce);
  const aiHelper = useAiHelper(stage === "Create" || stage === "Edit" && !!stories?.can_write_story);
  // The words belong to clips, so they go when none of those clips are left.
  const story = shots.some(shot => shot.beat !== undefined) ? savedStory : null;
  const scenePicture = (sceneId: string) => {
    const frame = scenes.find(scene => scene.scene_id === sceneId)?.observations?.[0]?.frame_path;
    return frame ? projectFileUrl(projectId, "frames", frame) : "";
  };
  /** Do something about a new draft. Whatever goes wrong, the film stays. */
  const aboutDraft = async (work: () => Promise<void>, problem: string) => {
    setCutting(true);
    try {
      await work();
    } catch (error) {
      if (shownSaver.current === saver) announce(problem + " " + (error as Error).message, true);
    } finally {
      setCutting(false);
    }
  };
  const makeNewDraft = () => aboutDraft(async () => {
    await detailsSaver?.finish();  // The director reads the description, which can be waiting to be saved.
    if (shownProject.current === projectId) await askDirector();
  }, "The new draft could not be started.");
  const giveTypedNote = () => aboutDraft(async () => {
    await saver?.finish();  // The director reads the saved film.
    if (shownProject.current === projectId) await giveNote(note.trim());
  }, "The note could not be sent.");
  const cancelNewDraft = () => aboutDraft(cancelStory, stories?.note ? "The note could not be cancelled." : "The new draft could not be cancelled.");
  const openNewDraft = (draft: NewDraft | null | undefined = stories?.new_draft) => aboutDraft(async () => {
    if (!projectId || !saver || !draft) return;
    await detailsSaver?.finish();  // The film's length can be waiting to be saved.
    const isNoted = "note" in draft;
    // A note that no longer fits the film is given back.
    const cut = await saver.openDraft(draft).catch(error => { if (isNoted) refreshStories(); throw error; });
    if (shownSaver.current !== saver) return;
    const ordered = buildShots(projectId, scenes, cut.clips);
    setShots(ordered);
    setActive(ordered[0]?.id ?? 0);
    setShape(cut.shape);
    setSavedStory(cut.story);
    setPrevious(cut.previous);
    setDraftsOpened(count => count + 1);
    forgetDraft();
    refreshStories();  // Choosing a simple draft also answers why the last one failed.
    setIsNewDraft(!isNoted);
    announce(isNoted ? "The AI director changed the film. \"Go back\" in Story returns to the film you had." : "Your new draft is open. \"Go back\" in Story returns to the film you had.", false);
  }, "Your film stays as it was, because the new one could not be opened.");
  // It opens by itself while the person is editing, but doesn't interrupt someone who is watching the film.
  useEffect(() => {
    if (stories?.new_draft && stage === "Edit" && !playingFilm.current) openNewDraft();
  }, [stories?.new_draft, stage]);
  const goBack = () => {
    if (!projectId || !previous) return;
    setPrevious({ clips: toEditClips(shots), story });
    const earlier = buildShots(projectId, scenes, previous.clips);
    setShots(earlier);
    setActive(earlier[0].id);
    setSavedStory(previous.story);
    announce("This is the film you had before. Go back again to return.", false);
  };
  const changeDetails = (changes: Partial<Details>) => {
    const changed = { ...details, ...changes };
    setDetails(changed);
    detailsSaver?.change(changed);
  };
  /** Load a project's saved film. The page stays as it is until showFilm. */
  const loadFilm = async (id: string, analyzed: boolean): Promise<LoadedFilm> => {
    const saved = await loadEdit(id);
    // Saved Clips open with the last analysis that finished, even if a later one failed or is still running.
    const found = analyzed || saved.clips.length ? await loadAnalysis(id) : null;
    if (analyzed && !found) throw new Error("Could not load the analysis");
    const { scenes, failedVideos, unfinishedVideos } = found ?? { scenes: [], failedVideos: [], unfinishedVideos: [] };
    const shots = found ? buildShots(id, scenes, saved.clips) : [];
    const { shape, story, previous } = saved;
    const opened = { shape, story, previous, clips: shots.length ? toEditClips(shots) : saved.clips };
    return { scenes, failedVideos, unfinishedVideos, shots, saver: new EditSaver(id, saved.revision, opened, saved.short_of_footage, saved.drafts?.map(draft => ({ ...draft, clips: toEditClips(buildShots(id, scenes, draft.clips)) }))) };
  };
  const showFilm = ({ scenes, failedVideos, unfinishedVideos, shots, saver }: LoadedFilm) => {
    setScenes(scenes);
    setFailedVideos(failedVideos);
    setUnfinishedVideos(unfinishedVideos);
    setShots(shots);
    setShape(saver.opened.shape);
    setSaver(saver);
    setActive(shots[0]?.id ?? 0);
    setSavedStory(saver.opened.story);
    setPrevious(saver.opened.previous);
    setFirstDraft(null);
    setIsNewDraft(false);
  };
  /** Show a project's details, and save each change to them. */
  const showDetails = (id: string, opened: Details) => {
    if (id !== projectId) setTool("Story");
    setProjectId(id);
    setDetails(opened);
    setDetailsSaver(new DetailsSaver(id, opened));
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
  /** Refuse videos that don't fit before anything is made or sent. */
  const checkFootageFits = async () => {
    const url = uploadCheck(selectedFiles);
    const problem = url && await checkSpace(url);
    if (problem) throw new Error(problem.message);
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
    setAnalysisError(null);
    setAnalysisProgress(project?.analysis_progress ?? {});
    return project !== null;
  };
  const analysisNotice = (started: boolean) => started ? "Analysis has started automatically." : "Analysis could not start. You can retry it here.";
  const createProject = async () => {
    visit.current++;
    setBusy(true);
    let created = false;
    try {
      await checkFootageFits();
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
      showFilm({ scenes: [], failedVideos: [], unfinishedVideos: [], shots: [], saver: new EditSaver(project.id, 0, { shape, clips: [], story: null, previous: null }) });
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
      await checkFootageFits();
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
        // This also puts the project's work before the others'.
        const response = await fetch("/api/projects/" + id + "/open", { method: "POST" });
        if (!response.ok) throw new Error("Could not open this project");
        const project = await response.json();
        const opened = detailsOf(project);
        return { project, opened, film: await loadFilm(id, project.analysis_status === "completed") };
      });
      if (asked !== visit.current) return;
      showDetails(id, opened);
      showFilm(film);
      setSelectedFiles([]);
      setHasMedia((project.media ?? []).length > 0);
      setAnalysisStatus(project.analysis_status ?? "not_started");
      setAnalysisError(analysisErrorOf(project));
      setAnalysisProgress(project.analysis_progress ?? {});
      setFirstDraft(film.shots.length ? null : firstDraftOf(project));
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
    setFailedVideos([]);
    setUnfinishedVideos([]);
    setShots([]);
    setSavedStory(null);
    setPrevious(null);
    setHasMedia(false);
    setAnalysisStatus("not_started");
    setAnalysisError(null);
    setAnalysisProgress({});
    setFirstDraft(null);
    setIsNewDraft(false);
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
      announce("Footage analysis started. It continues if you close this tab.");
    } catch (error) {
      announce(error instanceof Error ? error.message : "Could not start footage analysis.");
    } finally {
      setStartingAnalysis(false);
    }
  };

  const stopAnalysis = async () => {
    if (!projectId) return;
    setStartingAnalysis(true);
    try {
      const project = await sendToSave("/api/projects/" + projectId + "/analysis/stop", "POST", {});
      if (shownProject.current !== projectId) return;
      // It can have finished just before. Then the page finds that out by itself.
      if (project.analysis_status !== "stopped") return;
      setAnalysisStatus(project.analysis_status);
      setAnalysisProgress(project.analysis_progress ?? {});
    } catch (error) {
      announce("The analysis could not be stopped. " + (error as Error).message, true);
    } finally {
      setStartingAnalysis(false);
    }
  };

  const continueWithoutAi = async () => {
    if (!projectId) return;
    setStartingAnalysis(true);
    try {
      await detailsSaver?.finish();  // The draft follows the film's length.
      const project = await sendToSave("/api/projects/" + projectId + "/analysis/without-ai", "POST", {});
      if (shownProject.current !== projectId) return;
      setAnalysisStatus(project.analysis_status);
      setAnalysisProgress(project.analysis_progress ?? {});
      setAnalysisError(null);
    } catch (error) {
      if (shownProject.current === projectId) announce("The editor could not continue without AI. " + (error as Error).message, true);
    } finally {
      setStartingAnalysis(false);
    }
  };

  /** Show the first draft that is ready. */
  const openFirstDraft = async () => {
    if (!projectId) return;
    setChangingDraft(true);
    try {
      const loaded = await replaceWith(() => saver?.finish(), () => loadFilm(projectId, true));
      if (shownProject.current === projectId) showFilm(loaded);
    } catch (error) {
      if (shownProject.current === projectId) announce("Your draft could not be opened. " + (error as Error).message, true);
    } finally {
      setChangingDraft(false);
    }
  };
  /** Ask the AI director for the first draft again. */
  const retryFirstDraft = async () => {
    if (!projectId) return;
    setChangingDraft(true);
    try {
      await detailsSaver?.finish();  // The director reads the description.
      await sendToSave("/api/projects/" + projectId + "/stories", "POST", {});
      if (shownProject.current === projectId) setFirstDraft({ status: "running", progress: null, error: null });
    } catch (error) {
      if (shownProject.current === projectId) announce("The AI director could not be asked. " + (error as Error).message, true);
    } finally {
      setChangingDraft(false);
    }
  };
  const makeSimpleDraft = async () => {
    if (!projectId) return;
    setChangingDraft(true);
    try {
      await detailsSaver?.finish();
      await sendToSave("/api/projects/" + projectId + "/draft/simple", "POST", {});
      if (shownProject.current === projectId) await openFirstDraft();
    } catch (error) {
      if (shownProject.current === projectId) announce("The draft could not be made. " + (error as Error).message, true);
    } finally {
      setChangingDraft(false);
    }
  };
  useEffect(() => {
    if (!isNewDraft) return;
    const seen = () => setIsNewDraft(false);
    window.addEventListener("pointerdown", seen);
    window.addEventListener("keydown", seen);
    return () => {
      window.removeEventListener("pointerdown", seen);
      window.removeEventListener("keydown", seen);
    };
  }, [isNewDraft]);

  // Something that lacks a model may just have failed.
  const { models: aiModels, ask: askForModels } = useAiModels(stage !== "Export", analysisStatus + firstDraft?.status + stories?.status);

  const title = tabTitle(openName, analysisStatus, analysisProgress, isNewDraft || stories?.new_draft ? "ready" : stories?.status === "running" ? (stories.note ? "noted" : "running") : firstDraft?.status);
  useEffect(() => { document.title = title; }, [title]);

  // The server is still working on the first film or on its footage, or carries on by itself later.
  const working = ["queued", "running", "paused"].includes(analysisStatus) || firstDraft?.status === "running" || !!firstDraft?.waitsFor;
  useEffect(() => {
    if (!projectId || !working) return;
    let cancelled = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const response = await fetch("/api/projects/" + projectId).catch(() => null);
        // A banner says so if the editor has stopped. This goes on once it is back.
        if (!response || response.status >= 500) {
          if (!cancelled) timer = window.setTimeout(refresh, 2500);
          return;
        }
        if (!response.ok) throw new Error("Could not read project status");
        const project = await response.json();
        // Load the film first: changing the status ends this polling effect.
        let loaded: LoadedFilm | null = null;
        let found: Analysis | null = null;
        let unsaved = false;
        let draft: FirstDraft | null = null;
        if (project.analysis_status === "completed" && shots.length) {
          // The film on the page stays, with everything the person is doing. Only its descriptions change.
          found = await loadAnalysis(projectId);
          if (!found) throw new Error("Could not load the analysis");
        } else if (project.analysis_status === "completed" && (project.story_status === "running" || project.story_status === "failed" && project.story_waits_for)) {
          draft = firstDraftOf(project);
        } else if (project.analysis_status === "completed") {
          await saver?.finish().catch(() => undefined);
          // Keep changes that can't be saved on the page. The save status says what to do.
          unsaved = ["failed", "outdated"].includes(saver?.getStatus().state ?? "");
          if (!unsaved) loaded = await replaceWith(() => saver?.finish(), () => loadFilm(projectId, true));
        }
        if (cancelled) return;
        setAnalysisStatus(project.analysis_status);
        setAnalysisProgress(project.analysis_progress ?? {});
        setAnalysisError(analysisErrorOf(project));
        if (found) {
          const { scenes, failedVideos, unfinishedVideos } = found;
          setScenes(scenes);
          setFailedVideos(failedVideos);
          setUnfinishedVideos(unfinishedVideos);
          setShots(prev => describeShots(projectId, scenes, prev));
          announce(scenes.some(scene => scene.skipped) || unfinishedVideos.length ? "Your film stays as it was. You can use the Scenes found so far." : failedVideos.length || scenes.some(scene => scene.problem) ? "Analysis finished, but not for all of your footage. Your film stays as it was." : "Analysis complete. Your film stays as it was.", false);
        } else if (draft) {
          setFirstDraft(draft);
        } else if (loaded?.shots.length && watchingScene.current) {
          setFirstDraft({ status: "ready", progress: null, error: null });
        } else if (loaded) {
          showFilm(loaded);
          setIsNewDraft(loaded.shots.length > 0);
          if (loaded.shots.length) announce("Your first draft is ready.");
          else setFirstDraft(firstDraftOf(project));
        } else if (unsaved) {
          setFirstDraft(null);
          announce("Analysis is complete, but your latest changes aren't saved, so the film stays as it is.", true);
        } else if (project.analysis_status === "failed") {
          announce(project.analysis_error || "Footage analysis failed. You can retry.", true);
        }
      } catch (error) {
        if (!cancelled) announce(error instanceof Error ? error.message : "Could not refresh analysis status.", true);
      }
      if (!cancelled) {
        timer = window.setTimeout(refresh, 2500);
      }
    };
    timer = window.setTimeout(refresh, 1000);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [projectId, analysisStatus, firstDraft?.status, firstDraft?.waitsFor, saver]);

  const { exports, start: startExport, cancel: cancelExport } = useExports(projectId, ended => {
    if (ended.status === "completed") announce("Your video is ready. Download it in Export.", false);
    if (ended.status === "failed") announce("Your video could not be made. Export says why.", true);
  });
  const exportVideo = async ({ resolution, frameRate }: ExportSettings) => {
    if (!projectId || !saver || !film.stretches.length || startingExport) return;
    setStartingExport(true);
    try {
      // The export uses the saved film, so save the one on the page first.
      await saver.save().catch(error => { throw new Error("Could not save the film before exporting it. " + error.message); });
      await startExport(projectId, { revision: saver.revision, resolution, frame_rate: frameRate });
    } catch (error) {
      announce("Nothing was exported, and your film is as you left it. " + (error as Error).message, true);
    } finally {
      setStartingExport(false);
    }
  };
  // Not while something is being saved, because that takes the space meanwhile.
  const noSpace = useSpaceCheck(stage === "Create" && !hasMedia && !busy ? uploadCheck(selectedFiles) : null);
  const littleSpace = useSpaceCheck(stage === "Export" && projectId && film.stretches.length && !startingExport && !exports.some(isActive)
    ? "/api/projects/" + projectId + "/exports/space?" + new URLSearchParams({ resolution: exportSettings.resolution, frame_rate: String(exportSettings.frameRate) }) : null);
  const stopExport = (exportId: string) => {
    if (projectId) cancelExport(projectId, exportId).catch(error => announce("The export could not be cancelled. " + error.message, true));
  };

  useEffect(() => {
    // Without Clips on the page, such as during analysis, keep the ones the project opened with.
    saver?.change({ shape, story: savedStory, previous, clips: shots.length ? toEditClips(shots) : saver.opened.clips });
  }, [saver, shape, shots, savedStory, previous]);

  const stopped = useEditorStopped(() => {
    // A save that was sent before the editor stopped can still fail now, so try once more.
    [saver, detailsSaver].forEach(item => item?.finish().catch(() => item.finish()).catch(() => undefined));
    if (projectId && shots.length) refreshStories();
  });

  // Where to put the focus after a link in Export has opened another step.
  const focusOn = useRef<string[]>([]);
  useEffect(() => {
    const target = focusOn.current.map(selector => document.querySelector<HTMLElement>(selector)).find(Boolean);
    focusOn.current = [];
    target?.focus();
  }, [stage]);
  const changePart = (part: FilmPart) => {
    const openClip = ".tool-panel [aria-expanded=true]";
    const leftOut = ".tool-panel [aria-label='Left out'] button";
    focusOn.current = part === "shape" ? ["#project-shape"] : part === "left out" ? [leftOut, openClip] : [openClip, leftOut];
    if (part !== "shape") setTool("Clips");
    setStage(part === "shape" ? "Create" : "Edit");
  };
  const placeInFilm = (clipId: string) => shots.filter(shot => shot.selected).findIndex(shot => String(shot.id) === clipId) + 1;
  const goToClip = (clipId: string) => {
    setActive(Number(clipId));
    places.Edit.current = null;  // Show that Clip instead.
    changePart("clips");
  };

  const tooShort = shortFilmNote(saver?.shortOfFootage ?? null, total);
  const neededModels = <ModelDownload name="needed" models={aiModels} onAsk={askForModels}/>;
  const betterDirector = <ModelDownload name="better_director" models={aiModels} onAsk={askForModels}/>;

  const storyDrafts = stories && <StoryPanel models={<>{neededModels}{betterDirector}</>} stories={stories} story={story} pictureOf={scenePicture} onNewDraft={analysisStatus === "completed" ? makeNewDraft : undefined} onSimpleDraft={() => openNewDraft({ story: null })} canDirect={aiHelper.checked && !aiHelper.problem && !aiModels.needed} note={note} onTypeNote={typeNote} onGiveNote={analysisStatus === "completed" ? giveTypedNote : undefined} onCancel={cancelNewDraft} onOpenDraft={() => openNewDraft()} busy={cutting} isChanged={() => (saver?.changedByHand ?? true) || !!story?.notes?.length} onEdit={setSavedStory} onGoBack={previous ? goBack : undefined} tooShort={tooShort} isNewDescription={stories.description !== null && stories.description.trim() !== details.brief.trim()}/>;

  const analysisState = <AnalysisStatus status={analysisStatus} error={analysisError} models={neededModels} scenes={scenes} failedVideos={failedVideos} unfinishedVideos={unfinishedVideos} progress={analysisProgress} hasFilm={shots.length > 0} hasMedia={hasMedia} starting={startingAnalysis} onRetry={startAnalysis} onStop={stopAnalysis} onWithoutAi={continueWithoutAi} onAddFootage={() => setStage("Create")}/>;

  const stages: { name: Stage; detail: string; icon: typeof Film }[] = [
    { name: "Create", detail: "Add your footage", icon: FolderOpen },
    { name: "Edit", detail: "Polish your film", icon: Scissors },
    { name: "Export", detail: "Preview & export", icon: Clapperboard },
  ];

  return <div className={"app-shell" + (stage === "Edit" ? " editing" : "")}>
    <EditorStopped.Provider value={stopped}><WhileRunning stopped={stopped}>
    <TopBar project={projectId && saver && detailsSaver ? { name: openName, film: saver, details: detailsSaver } : null} busy={busy} onShowProjects={showProjects} onNewProject={newProject} onReload={() => projectId && openProject(projectId, stage)}/>

    <main>
      <div className="page-wrap">
        {stage !== "Edit" && <div className="page-heading"><div><div className="eyebrow"><Sparkles size={13}/> YOUR STORY, BEAUTIFULLY EDITED</div><h1>{stage === "Create" ? "Start with an idea." : "Ready for the world."}</h1><p>{stage === "Create" ? "Tell us what you want to remember. We'll help bring it to life." : "One last look before your film is ready to share."}</p></div></div>}
        <nav className="stepper" aria-label="Steps">{stages.map((s, i) => <button key={s.name} aria-current={stage === s.name ? "step" : undefined} disabled={busy || s.name !== "Create" && !projectId} className={`step ${stage === s.name ? "current" : ""} ${stages.findIndex(x=>x.name===stage)>i ? "complete" : ""}`} onClick={() => setStage(s.name)}><span className="step-icon">{stages.findIndex(x=>x.name===stage)>i ? <Check size={15}/> : <s.icon size={15}/>}</span><span className="step-copy"><b>{s.name}</b><small>{s.detail}</small></span></button>)}</nav>

        {stage === "Create" && <AiHelperMessage helper={aiHelper}/>}
        {stage === "Create" && aiModels.needed && <ModelDownload panel name="needed" models={aiModels} onAsk={askForModels}/>}
        {stage === "Create" && <CreatePage details={details} onChange={changeDetails} shape={shape} onShape={setShape} open={projectId !== null} hasMedia={hasMedia} files={selectedFiles} onFiles={setSelectedFiles} noSpace={noSpace} onProblem={message => announce(message, true)} busy={busy} onCreate={createProject} onAddFootage={addFootage} onContinue={() => setStage("Edit")}/>}

        {stage === "Edit" && <>
          {waiting && projectId
            ? <WaitingForDraft key={projectId} projectId={projectId} progress={firstDraft ? <DraftStatus draft={firstDraft} models={neededModels} busy={changingDraft} onOpen={openFirstDraft} onRetry={retryFirstDraft} onSimpleDraft={makeSimpleDraft}/> : analysisState} isRead={firstDraft?.status === "running" || firstDraft?.status === "ready"} description={details.brief} onDescription={brief => changeDetails({ brief })} scenes={foundScenes} watched={watched} onWatch={setWatchedId} film={watchedFilm} shape={shape} urlOf={mediaUrl} copies={copies} volume={previewVolume} onVolume={setPreviewVolume} onWatching={watching => { watchingScene.current = watching; }}/>
            : analysisState}
          {shots.length > 0 && <EditWorkspace key={projectId + "/" + draftsOpened} tool={tool} onTool={setTool} story={{ description: details.brief, onChangeDescription: () => setStage("Create"), drafts: storyDrafts, story, onEdit: setSavedStory }} shots={shots} scenes={scenes} film={film} shape={shape} urlOf={mediaUrl} copies={copies} volume={previewVolume} onVolume={setPreviewVolume} place={places.Edit} onPlaying={playing => { playingFilm.current = playing; }} active={active} onActive={setActive} onChange={recut} onDescribeAgain={analysisStatus === "completed" && !startingAnalysis ? startAnalysis : undefined} onAnnounce={message => announce(message, false)} onExport={() => setStage("Export")}/>}
        </>}

        {stage === "Export" && <ExportPage name={openName} film={film} shots={shots} shape={shape} onShape={setShape} onChangePart={changePart} settings={exportSettings} onSettings={setExportSettings} starting={startingExport} littleSpace={littleSpace} onExport={() => exportVideo(exportSettings)}
          videos={projectId && <ExportList projectId={projectId} exports={exports} placeOf={placeInFilm} onGoToClip={goToClip} onCancel={stopExport} onTryAgain={film.stretches.length && !startingExport ? ({ resolution, frame_rate }) => exportVideo({ resolution, frameRate: frame_rate }) : undefined}/>}
          preview={<FilmPreview key={projectId} film={film} shape={shape} urlOf={mediaUrl} copies={copies} volume={previewVolume} onVolume={setPreviewVolume} place={places.Export}/>}/>}
        <footer className="page-footer"><span>Made for the moments that matter.</span><span>FRAME <span className="footer-dot">●</span> AI VIDEO EDITOR</span></footer>
      </div>
    </main>
    {showProjectLibrary && <ProjectLibrary projects={projects} onOpen={openProject} onRename={renameProject} onClose={() => setShowProjectLibrary(false)}/>}
    </WhileRunning></EditorStopped.Provider>
    {notice && <div className={"toast " + (noticeIsError ? "toast-error" : "toast-info")} role={noticeIsError ? "alert" : "status"} aria-live={noticeIsError ? "assertive" : "polite"}>{noticeIsError ? <AlertCircle size={16}/> : <Check size={16}/>}{notice}<button onClick={()=>setNotice("")} aria-label="Dismiss notification"><X size={14}/></button></div>}
  </div>;
}
