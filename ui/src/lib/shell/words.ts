// Words for the app shell (AppBar, breadcrumb) and the shared page headers. "Projects" and "Keys" are the existing
// approved nav labels; everything marked PROPOSED waits for the owner's OK at the final smoke.
export const SHELL_WORDS = {
  projects: 'Projects',
  voices: 'Voices',
  try: 'Try',
  keys: 'Keys',
  tools: 'Local tools',
  guide: 'Guide', // PROPOSED (owner gate): nav link, opens the script guide in a new tab
  mainNav: 'Main', // PROPOSED (owner gate): screen-reader name of the header nav
  breadcrumb: 'Breadcrumb' // PROPOSED (owner gate): screen-reader name of the project breadcrumb
} as const;

// One line under each step page's title.
export const SUBTITLES = {
  voices: 'Upload, record, or design reusable voices for local and hosted cloning.',
  try: 'Test any voice, model, and style before writing or voicing a script.',
  voice: 'Choose a voice and a model, then voice every scene.', // PROPOSED (owner gate)
  review: 'Play each scene and mark the ones that sound good.', // PROPOSED (owner gate)
  pack: 'Put the audio and markers together for your editor.' // PROPOSED (owner gate)
} as const;
