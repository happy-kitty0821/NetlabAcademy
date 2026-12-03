/**
 * Tree helpers for lab folders.  The API returns every folder as a flat
 * list linked by ``parent``; these build what the Labs page shows from it.
 */

import type { LabFolder } from "./lab-api";

/** Folders directly inside ``parent`` (null: the top), by name. */
export function childFolders(folders: LabFolder[], parent: string | null): LabFolder[] {
  return folders
    .filter((f) => f.parent === parent)
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
}

/** The folders from the top down to ``id`` (empty for the top). */
export function folderPath(folders: LabFolder[], id: string | null): LabFolder[] {
  const byId = new Map(folders.map((f) => [f.id, f]));
  const path: LabFolder[] = [];
  const seen = new Set<string>();
  let node = id ? byId.get(id) : undefined;
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    path.unshift(node);
    node = node.parent ? byId.get(node.parent) : undefined;
  }
  return path;
}

/** "Routing / OSPF", or "My labs" for the top. */
export function folderPathText(folders: LabFolder[], id: string | null): string {
  const path = folderPath(folders, id);
  return path.length ? path.map((f) => f.name).join(" / ") : "My labs";
}

/** ``id`` and every folder inside it, at any depth. */
export function folderAndDescendants(folders: LabFolder[], id: string): Set<string> {
  const result = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const f of folders) {
      if (f.parent && result.has(f.parent) && !result.has(f.id)) {
        result.add(f.id);
        grew = true;
      }
    }
  }
  return result;
}

/** Every folder in tree order with its depth (0 at the top), for pickers. */
export function flattenFolders(folders: LabFolder[]): { folder: LabFolder; depth: number }[] {
  const out: { folder: LabFolder; depth: number }[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const f of childFolders(folders, parent)) {
      out.push({ folder: f, depth });
      walk(f.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

export function plural(n: number, word: string, many = `${word}s`): string {
  return `${n} ${n === 1 ? word : many}`;
}
