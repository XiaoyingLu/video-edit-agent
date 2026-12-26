import { Aperture, FolderOpen, Plus } from "lucide-react";
import type { EditSaver } from "./editSaver";
import { SaveStatus } from "./SaveStatus";

type Props = {
  /** The open project, if there is one. */
  project: { name: string; saver: EditSaver } | null;
  /** Creating a project can't be left halfway. */
  busy: boolean;
  onShowProjects: () => void;
  onNewProject: () => void;
  onReload: () => void;
};

export function TopBar({ project, busy, onShowProjects, onNewProject, onReload }: Props) {
  return <header className="topbar">
    <div className="brand"><div className="brand-mark"><Aperture size={19}/></div><span>frame<span className="brand-dot">.</span></span></div>
    <button className="secondary-button" disabled={busy} onClick={onShowProjects}><FolderOpen size={15}/> All projects</button>
    {project && <div className="open-project"><b title={project.name}>{project.name}</b><SaveStatus saver={project.saver} onReload={onReload}/></div>}
    <button className="secondary-button new-project" disabled={busy} onClick={onNewProject}><Plus size={15}/> New project</button>
  </header>;
}
