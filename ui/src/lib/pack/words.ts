// Every new Pack string in one place. APPROVED (owner signed off 2026-11-23).
// Spec text already owner-reviewed is marked "spec". The label "Line markers" is shown once by the component; the
// status strings below carry no prefix (so "Line markers" + "Up to date"), never "Line markers: Up to date" twice.

/** More scenes than this are counted ("4 scenes") instead of listed ("scenes 2, 3 and 5"). */
export const LIST_LIMIT = 3;

export const PACK_WORDS = {
  markersLabel: 'Line markers', // spec
  missingNote:
    'Scenes without up-to-date line markers get scene markers only. To make them, go to Review.', // none or stale
  statusFresh: 'Up to date', // spec
  unreadableWarning:
    'Line markers are not available, because the timings file cannot be used. Pack still works, with scene markers only. To make the line markers again, go to Review.',
  packing: 'Packing…', // PROPOSED (owner gate, WS57 slice I)
  cancel: 'Cancel',
  listening: 'listening',
  waiting: 'waiting',
  done: 'done',
  title: 'Pack', // owner-approved 2026-12-01 (WS57 slice I); was the spec 'Pack for DaVinci Resolve'
  markersIntro: 'Markers in the timeline:', // spec
  sceneMarkers: 'Scene markers', // spec
  alwaysIncluded: 'always included', // spec
  lineHint: '(a marker at every line of the script, not only at each scene)', // spec
  packButton: 'Pack', // owner-approved 2026-12-01 (WS57 slice I); was the spec 'Pack for Resolve'
  packAgain: 'Pack again', // PROPOSED (owner gate, WS57 slice I): the re-run button once packed
  timelineCard: 'Timeline for DaVinci Resolve', // owner ruling 6 (WS57)
  spreadsheetCard: 'Audio and spreadsheet, for any editor', // owner ruling 6 (WS57)
  timelineCardText: 'One timeline file with the scene audio, the pauses and the markers in place. Import it into Resolve in one step.', // PROPOSED (owner gate, WS57)
  spreadsheetCardText:
    'One sound file per scene, and a spreadsheet (scene_manifest.csv) with one row per scene marker and one per line marker: the offset in the clip, the time in the timeline and the text.', // PROPOSED (owner gate, WS57), per the SPEC scene_manifest.csv wording
  optionLocal: 'Local starter (on this computer)',
  hintLocal: 'Free. No key needed.',
  optionLocalHttp: 'Local HTTP server',
  hintLocalHttp: 'Free. Uses your configured local server.',
  optionOpenRouter: 'OpenRouter',
  hintOpenRouter: 'Uses your OpenRouter quota. Needs its key.',
  localNotReady:
    'Local line timing is not ready. Set up Local starter or configure a Local HTTP server in Local tools, or use OpenRouter.',
  doneText: 'Done. Your files are in the "SceneVoice" folder in your Documents folder:', // spec (untrue for dev/--workspace launches: record, do not change)
  doneResolve: 'DaVinci Resolve', // PROPOSED (owner gate, WS57 slice I): done-card column heading
  doneOther: 'Any other editor', // PROPOSED (owner gate, WS57 slice I): done-card column heading
  timelineFile: 'resolve_timeline.otio', // spec name with the real extension, owner-approved 2026-12-01 (WS57 slice I)
  manifestFile: 'scene_manifest.csv', // spec name with the real extension, owner-approved 2026-12-01 (WS57 slice I)
  audioDir: 'audio/', // spec
  showInFinder: 'Open folder', // OS-neutral (WS61)
  downloadZip: 'Download as zip', // spec
  resolveStep: 'File > Import > Timeline, then choose "resolve_timeline".', // spec, split from the old Resolve hint (owner-approved 2026-12-01)
  otherStep: 'Import the audio files and use the spreadsheet to place them.', // spec, split from the old Resolve hint (owner-approved 2026-12-01)
  stoppedFree: 'Stopped. Check the current line-marker status above.',
  alignHeading: 'Line markers could not be made.',
  packHeading: 'SceneVoice could not pack this script.',
  generic: 'SceneVoice could not finish. Try again.',
  needsVoice: 'Packing needs every scene voiced first.',
  busy: 'SceneVoice is busy with another job. This works again when it finishes.',
  ended: 'This step has ended. Check the markers below, then carry on.',
  nextPack: 'Next: Pack',
  tryAgain: 'Try again',
  checkDetails: 'Check my details',
  back: 'Back',
  // The five OpenRouter sentences, copied by value from beats/flow.ts.
  badKey: 'OpenRouter did not accept your key. Check that you pasted all of it.',
  noCredit: 'Your OpenRouter account has no credit left. Add credit there, then try again.',
  tooMany: 'OpenRouter says there have been too many requests, or your allowance is used up. Wait a little, then try again.',
  down: 'OpenRouter had a problem. Try again in a minute.',
  connection:
    'The request failed or timed out, and may still have been charged. Check your internet connection, then try again in a minute.'
} as const;

/** "scene 2", "scenes 2 and 5", "scenes 2, 3 and 5", or "4 scenes" past the list limit. */
export function sceneList(scenes: readonly number[]): string {
  if (scenes.length > LIST_LIMIT) return `${scenes.length} scenes`;
  if (scenes.length === 1) return `scene ${scenes[0]}`;
  return `scenes ${scenes.slice(0, -1).join(', ')} and ${scenes[scenes.length - 1]}`;
}

export type LineMarkers = { state: 'none' | 'unreadable' | 'fresh' | 'stale'; stale_scenes: number[] };

/** The status text (no "Line markers" prefix): fresh, the missing/stale note (none and stale read the same), or the unreadable warning (rule 16). */
export function markersLine(markers: LineMarkers | undefined): string {
  switch (markers?.state) {
    case 'fresh':
      return PACK_WORDS.statusFresh;
    case 'unreadable':
      return PACK_WORDS.unreadableWarning;
    default:
      return PACK_WORDS.missingNote;
  }
}

/** "K of N scenes" (approved). */
export function progressLine(done: number, total: number): string {
  return `${done} of ${total} scenes`;
}

/** "Scene N: waiting|listening|done" (approved). */
export function rowLine(ordinal: number, status: 'waiting' | 'listening' | 'done'): string {
  return `Scene ${ordinal}: ${PACK_WORDS[status]}`;
}
