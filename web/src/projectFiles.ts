/** Where the web API serves a file of a project: a picture from its footage, a video, or the small copy of one. */
export const projectFileUrl = (projectId: string | null, kind: "frames" | "media" | "copies", path: string) =>
  "/api/projects/" + projectId + "/" + kind + "/" + path.split("/").map(encodeURIComponent).join("/");
