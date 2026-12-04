// WS58 slice A2: Pack only packs. Fake client and job store only; no provider call.
import { describe, expect, it, vi } from 'vitest';
import type { CurrentJob, ProjectDetail, StartBody } from '../src/lib/api/types';
import { emptyView } from '../src/lib/jobs/reduce';
import { PackController, type PackDeps } from '../src/lib/pack/controller.svelte';
import { PACK_WORDS, markersLine } from '../src/lib/pack/words';

const packJob = (state: CurrentJob['state']): CurrentJob =>
  ({ state, job: { kind: 'pack', project: 'p', started: true, finished: state !== 'running', completed: state === 'done', total: 0, scenes_done: 0, failure: null, notice: null, run: 'a'.repeat(32) } }) as unknown as CurrentJob;

describe('pack posts pack directly (rule 16)', () => {
  // P1 (rule 16): Pack delivers whatever the markers say, and never aligns, so it never posts an align or reads a key (paid call without confirm).
  it.each(['none', 'stale', 'unreadable', 'fresh'] as const)('P1 markers %s: Pack posts only {kind: pack}, no key read', async (state) => {
    const detail = { script: { revision: 'r', scenes: [] }, can: { align: true, pack: true }, line_markers: { state, stale_scenes: [1], listen_scenes: 1 } } as unknown as ProjectDetail;
    const posts: StartBody[] = [];
    const keys = vi.fn();
    const startJob = vi.fn(async (_id: string, body: StartBody) => (posts.push(body), packJob('running')));
    const deps = {
      api: { project: async () => detail, startJob, getJobByRun: async () => packJob('done'), reveal: async () => undefined, keys },
      jobs: { active: false, view: emptyView, refresh: async () => ({ state: 'idle', job: null }), listen: () => () => undefined }
    } as unknown as PackDeps;
    const ctl = new PackController(() => 'p', deps);
    await ctl.run();
    expect(posts).toEqual([{ kind: 'pack' }]);
    expect(keys).not.toHaveBeenCalled();
    await ctl.observe(packJob('done'));
    expect(ctl.phase).toBe('idle');
  });

  // P1 (rule 16): two wordings only for a marker file that cannot give line markers: missing (none or stale) and unreadable.
  it('P1 status wording: none and stale read the same, unreadable differs, fresh is Up to date', () => {
    const line = (state: 'none' | 'stale' | 'unreadable' | 'fresh') => markersLine({ state, stale_scenes: [2] });
    expect(line('fresh')).toBe(PACK_WORDS.statusFresh);
    expect(line('none')).toBe(PACK_WORDS.missingNote);
    expect(line('stale')).toBe(PACK_WORDS.missingNote);
    expect(line('unreadable')).toBe(PACK_WORDS.unreadableWarning);
    expect(markersLine(undefined)).toBe(PACK_WORDS.missingNote);
  });
});
