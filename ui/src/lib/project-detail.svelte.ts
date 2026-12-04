// The one per-project detail store (WS55 decision 7). Pages and controllers write after their own fetches; the store
// itself reads only on a job end for the current project. It never fetches on a step change (each detail GET runs
// `scenevoice plan` under the shared check lock). Reads and writes are keyed by project id: another project's detail
// is never shown, and a write for a project that is no longer current is dropped.
import { getContext, setContext } from 'svelte';
import { ApiError } from './api/errors';
import type { ProjectDetail } from './api/types';

export interface ProjectDetailDeps {
  read: (id: string) => Promise<ProjectDetail>;
  /** The scenes marked "Sounds good" for the audio on disk now (the server drops a mark whose audio was replaced). */
  readMarks: (id: string) => Promise<number[]>;
  /** Stores or clears one mark for the audio version the player was given; 409 `changed` when that is no longer current. */
  writeMark: (id: string, ordinal: number, sha256: string, marked: boolean) => Promise<void>;
  listen: (handler: (project: string | null) => void | Promise<void>) => () => void;
}

export class ProjectDetailStore {
  #current = '';
  #held = $state.raw<{ id: string; detail: ProjectDetail } | null>(null);
  #deps: ProjectDetailDeps;
  // The scenes the user has played and marked "Sounds good", for the current project only. The server keeps the marks
  // in the project folder (read on project open, written on mark); this is the copy the strip reads. The set is replaced, never mutated.
  #approved = $state.raw<ReadonlySet<number>>(new Set());

  constructor(deps: ProjectDetailDeps) {
    this.#deps = deps;
  }

  /** The detail of the current project, or null before any page of it has written one. */
  get detail(): ProjectDetail | null {
    return this.#held !== null && this.#held.id === this.#current ? this.#held.detail : null;
  }

  /** The address names this project now. */
  follow(id: string): void {
    if (id !== this.#current) {
      this.#approved = new Set();
    }
    this.#current = id;
    if (id !== '') void this.#loadMarks(id);
  }

  async #loadMarks(id: string): Promise<void> {
    try {
      const ordinals = await this.#deps.readMarks(id);
      if (id === this.#current) this.#approved = new Set(ordinals);
    } catch {
      // The connection watcher reports an unreachable server; the marks on screen stay.
    }
  }

  /** The approved scene ordinals of the current project (read by the step strip). */
  get approvedSet(): ReadonlySet<number> {
    return this.#approved;
  }

  approved(ordinal: number): boolean {
    return this.#approved.has(ordinal);
  }

  /**
   * The user marked (or unmarked) a scene they heard as `sha256`. The mark is saved first and shows only once saved;
   * `changed` means the scene was voiced again since (the marks are read again and the caller re-reads the detail).
   */
  async setApproved(id: string, ordinal: number, sha256: string, value: boolean): Promise<'saved' | 'changed' | 'failed'> {
    if (id !== this.#current) return 'failed';
    try {
      await this.#deps.writeMark(id, ordinal, sha256, value);
    } catch (error) {
      if (error instanceof ApiError && error.kind === 'changed') {
        await this.#loadMarks(id);
        return 'changed';
      }
      return 'failed';
    }
    if (id === this.#current && this.#approved.has(ordinal) !== value) {
      const next = new Set(this.#approved);
      if (value) next.add(ordinal);
      else next.delete(ordinal);
      this.#approved = next;
    }
    return 'saved';
  }

  /** A page or controller read `detail` for project `id`; a stale id is ignored. */
  put(id: string, detail: ProjectDetail): void {
    if (id === this.#current) this.#held = { id, detail };
  }

  /** The one job-end hook. It does not wait for its GET, so it cannot delay the other end listeners. */
  start(): () => void {
    return this.#deps.listen((project) => {
      const mine = this.#current;
      if (mine === '' || (project !== null && project !== mine)) return;
      this.#deps
        .read(mine)
        .then((fresh) => this.put(mine, fresh))
        .catch(() => undefined); // the connection watcher reports an unreachable server; the old detail stays
      void this.#loadMarks(mine); // a finished voicing run may have replaced audio: the server drops the marks of replaced scenes
    });
  }
}

const KEY = Symbol('project-detail-store');

export function provideDetailStore(store: ProjectDetailStore): void {
  setContext(KEY, store);
}

export function useDetailStore(): ProjectDetailStore {
  const store = getContext<ProjectDetailStore | undefined>(KEY);
  if (!store) throw new Error('no project layout above this page');
  return store;
}
