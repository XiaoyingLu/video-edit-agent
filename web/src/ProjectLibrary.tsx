import { useState } from "react";
import { ArrowRight, Pencil, X } from "lucide-react";

type Props = {
  /** Null while they are loading. */
  projects: any[] | null;
  onOpen: (id: string) => void;
  /** Resolves to whether the new name was saved. */
  onRename: (id: string, name: string) => Promise<boolean>;
  onClose: () => void;
};

/** Every project on this computer, to open or rename. */
export function ProjectLibrary({ projects, onOpen, onRename, onClose }: Props) {
  const [renaming, setRenaming] = useState<string | null>(null);
  return <div className="library-backdrop" onClick={onClose}>
    <section className="panel library" role="dialog" aria-modal="true" aria-label="All projects" onClick={event => event.stopPropagation()}>
      <div className="panel-heading"><div><h2>All projects</h2><p>Continue working on a project saved on this computer.</p></div><button className="icon-button" onClick={onClose} aria-label="Close project library"><X size={17}/></button></div>
      {!projects ? <p>Loading projects…</p> : projects.length === 0 ? <p>No projects yet. Create a project and upload footage to get started.</p> : <div className="library-list">
        {projects.map(project => renaming === project.id
          ? <RenameForm key={project.id} name={project.name} onCancel={() => setRenaming(null)} onSave={async name => { if (await onRename(project.id, name)) setRenaming(null); }}/>
          : <div key={project.id} className="library-row">
            <button className="full-secondary library-open" onClick={() => onOpen(project.id)}>
              <span><b>{project.name}</b><small>{(project.media ?? []).length} video file(s) · {project.analysis_status ?? "not analyzed"}</small></span><ArrowRight size={16}/>
            </button>
            <button className="secondary-button" aria-label={"Rename " + project.name} onClick={() => setRenaming(project.id)}><Pencil size={13}/> Rename</button>
          </div>)}
      </div>}
    </section>
  </div>;
}

function RenameForm({ name, onSave, onCancel }: { name: string; onSave: (name: string) => Promise<void>; onCancel: () => void }) {
  const [value, setValue] = useState(name);
  const [saving, setSaving] = useState(false);
  return <form className="library-row" onSubmit={async event => {
    event.preventDefault();
    setSaving(true);
    await onSave(value.trim());
    setSaving(false);
  }}>
    <input className="text-input" autoFocus maxLength={100} aria-label={"New name for " + name} value={value} onFocus={event => event.target.select()} onChange={event => setValue(event.target.value)} onKeyDown={event => { if (event.key === "Escape") onCancel(); }}/>
    <button className="primary-button" disabled={saving || !value.trim()}>Save</button>
    <button className="secondary-button" type="button" onClick={onCancel}>Cancel</button>
  </form>;
}
