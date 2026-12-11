/**
 * The lab workspace's canvas options, chosen on the settings page and kept
 * on the user's profile: the background grid, its spacing, and snapping.
 */

import { useAuth } from "@/lib/auth-context";
import type { WorkspacePrefs } from "@/types/api";

export const GRID_STYLES = [
  { value: "lines", label: "Lines" },
  { value: "dots", label: "Dots" },
  { value: "none", label: "None" },
] as const;

export const GRID_SIZES = [10, 20, 25, 40, 50] as const;

/** Every fifth grid line is drawn darker, as on graph paper. */
export const MAJOR_EVERY = 5;

export const DEFAULT_WORKSPACE: WorkspacePrefs = { grid: "lines", grid_size: 20, snap: true };

/** The signed-in user's options (the defaults until they change any). */
export function useWorkspacePrefs(): WorkspacePrefs {
  const { user } = useAuth();
  return { ...DEFAULT_WORKSPACE, ...(user?.profile?.workspace ?? {}) };
}

/** Round a canvas position to the nearest grid point. */
export function snapPoint(p: { x: number; y: number }, size: number): { x: number; y: number } {
  return { x: Math.round(p.x / size) * size, y: Math.round(p.y / size) * size };
}
