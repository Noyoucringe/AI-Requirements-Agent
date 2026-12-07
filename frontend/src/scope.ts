/** Requirement and analysis requests are always scoped to one project; the server enforces it. */
export function inProject(path: string, projectId: string | undefined) {
  return path + (path.includes("?") ? "&" : "?") + "project_id=" + encodeURIComponent(projectId ?? "");
}
