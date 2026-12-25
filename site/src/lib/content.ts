import {
  CONTACT_EMAIL,
  CONTACT_MAILTO_URL,
  GITHUB_INSTALL_GUIDE_URL,
  GITHUB_REPO_URL,
  GITHUB_SCRIPT_FORMAT_URL,
  SCENEVOICE_LOCAL_WHEEL_URL,
  SCENEVOICE_WHEEL_URL,
  WHEEL_VERSION
} from './links';

export type Platform = 'unix' | 'windows';

export interface InstallStep {
  number: number;
  title: string;
  subtitle: string;
  commands: Record<Platform, string>;
  note: string;
}

export interface OptionalLocalCallout {
  title: string;
  summary: string;
  docsUrl: string;
  docsLabel: string;
  commands: Record<Platform, string>;
}

export interface WorkflowStage {
  id: string;
  command: string;
  title: string;
  description: string;
}

export interface CapabilityHighlight {
  title: string;
  description: string;
}

export interface MarkupCallout {
  title: string;
  summary: string;
  docsUrl: string;
  docsLabel: string;
  example: string;
}

export interface FaqEntry {
  id: string;
  question: string;
  answer: string;
}

export interface SiteNotices {
  licenseNotice: string;
  aiVoiceDisclosure: string;
  githubUrl: string;
  contactEmail: string;
  contactMailtoUrl: string;
}

export interface HeroContent {
  eyebrow: string;
  headline: string;
  subheadline: string;
  primaryCta: { label: string; href: string };
  secondaryCta: { label: string; href: string; external?: boolean };
  highlights: string[];
}

export const NAV_LINKS: readonly { label: string; href: string }[] = [
  { label: 'Demo', href: '#demo' },
  { label: 'Voices', href: '#samples' },
  { label: 'How it works', href: '#workflow' },
  { label: 'Install', href: '#install' },
  { label: 'FAQ', href: '#faq' }
];

export const HERO: HeroContent = {
  eyebrow: `Open Source · MIT License · v${WHEEL_VERSION}`,
  headline: 'Your local AI voiceover studio for scripted video',
  subheadline:
    'Write scene-marked scripts with portable pauses and delivery cues, audition, clone, or design voices, and export per-scene WAVs with synced markers and ready-to-import timelines. Run the Web Studio, CLI, or local MCP server free on your own machine — offline with local models or with your own API keys.',
  primaryCta: { label: 'Install free', href: '#install' },
  secondaryCta: { label: 'View on GitHub', href: GITHUB_REPO_URL, external: true },
  highlights: [
    'Local Web Studio, CLI & MCP server',
    'Offline voices, cloning & Voice Design',
    'BYOK cloud models (OpenRouter, ElevenLabs, Deepgram)',
    '1-scene revisions + timeline & marker export'
  ]
};

export const INSTALL_STEPS: readonly InstallStep[] = [
  {
    number: 1,
    title: 'Install uv',
    subtitle: 'Once',
    commands: {
      unix: 'curl -LsSf https://astral.sh/uv/install.sh | sh',
      windows: 'irm https://astral.sh/uv/install.ps1 | iex'
    },
    note: 'Installs uv, which manages SceneVoice and Python 3.12 for you. Close and reopen your terminal when it finishes.'
  },
  {
    number: 2,
    title: 'Install SceneVoice',
    subtitle: `Once · v${WHEEL_VERSION}`,
    commands: {
      unix: `uv tool install --python 3.12 ${SCENEVOICE_WHEEL_URL}`,
      windows: `uv tool install --python 3.12 ${SCENEVOICE_WHEEL_URL}`
    },
    note: 'No manual Python, Node, or ffmpeg install required. Tested on macOS (Apple Silicon), Linux, and Windows (experimental).'
  },
  {
    number: 3,
    title: 'Let your terminal find SceneVoice',
    subtitle: 'Once',
    commands: {
      unix: 'uv tool update-shell',
      windows: 'uv tool update-shell'
    },
    note: 'Adds the tool folder to your shell PATH. Close the terminal and open a fresh window before Step 4.'
  },
  {
    number: 4,
    title: 'Start SceneVoice',
    subtitle: 'Every session',
    commands: {
      unix: 'scenevoice web',
      windows: 'scenevoice web'
    },
    note: 'Opens the local Web Studio in your browser on a private localhost link. Keep the terminal window open while you work.'
  }
];

export const LOCAL_COMPANION_CALLOUT: OptionalLocalCallout = {
  title: 'Optional: offline voices & line timing on your machine',
  summary:
    'SceneVoice installs no ML packages by default. Add the optional scenevoice-local companion for zero-key offline ONNX voices, zero-shot cloning, and local Whisper line timing.',
  docsUrl: GITHUB_INSTALL_GUIDE_URL,
  docsLabel: 'Full install & local tools guide',
  commands: {
    unix: `uv tool install --python 3.12 ${SCENEVOICE_LOCAL_WHEEL_URL} && scenevoice-local setup --voice-pack kokoro`,
    windows: `uv tool install --python 3.12 ${SCENEVOICE_LOCAL_WHEEL_URL}; if ($?) { scenevoice-local setup --voice-pack kokoro }`
  }
};

export const WORKFLOW_STAGES: readonly WorkflowStage[] = [
  {
    id: 'plan',
    command: 'scenevoice plan',
    title: '1. Plan scenes',
    description:
      'Parses your Markdown script with ## scene headings and validates portable {{...}} pauses, vocal cues, and delivery spans.'
  },
  {
    id: 'synth',
    command: 'scenevoice synth',
    title: '2. Synth voices',
    description:
      'Compiles markup per local or hosted model (stitching exact pauses where native pause tags are absent), or re-voices a single scene with --scene N.'
  },
  {
    id: 'align',
    command: 'scenevoice align',
    title: '3. Align lines',
    description:
      'Computes line start times from recorded word timings, local Whisper, or hosted transcription for accurate markers.'
  },
  {
    id: 'pack',
    command: 'scenevoice pack',
    title: '4. Pack timeline',
    description:
      'Writes resolve_timeline.otio with linked per-scene WAVs, clean spoken scene and line markers, plus scene_manifest.csv.'
  }
];

export const CAPABILITIES: readonly CapabilityHighlight[] = [
  {
    title: 'Local Web Studio, CLI & AI agents',
    description:
      'Use the browser UI with scene editors, quick /try auditions, and a Voice Library — script the exact same pipeline in your terminal, or connect coding and desktop agents via CLI skills and the local stdio MCP server.'
  },
  {
    title: 'Offline local voices & cloning',
    description:
      'Install scenevoice-local for offline Kokoro, Kitten, Piper, and zero-shot local-pocket cloning, or point to your own loopback local-http server.'
  },
  {
    title: 'BYOK hosted models',
    description:
      'Bring your own OpenRouter (Gemini TTS, Fish Audio S3 Pro), ElevenLabs (Flash, v4, Voice Design, IVC), or Deepgram keys. Keys stay on your machine.'
  },
  {
    title: '1-scene revisions',
    description:
      'Changed one paragraph? Re-voice that single scene without touching or paying to regenerate the rest of the video, then re-pack the timeline.'
  }
];

export const MARKUP_CALLOUT: MarkupCallout = {
  title: 'Portable script markup ({{...}})',
  summary:
    'Add pauses, vocal cues, and inline delivery spans without locking your script to one TTS provider. Pauses work on every local and cloud model via native tags or exact silence stitching, Web Studio warns on unsupported cues before spending quota, and timeline markers always stay clean spoken text.',
  docsUrl: GITHUB_SCRIPT_FORMAT_URL,
  docsLabel: 'Script format & markup guide',
  example: [
    '## Opening',
    'Welcome back. {{pause:short}} {{breath}}',
    '{{whisper}}Watch closely.{{/whisper}}'
  ].join('\n')
};

export const FAQ_ENTRIES: readonly FaqEntry[] = [
  {
    id: 'editors',
    question: 'Which video editors are supported?',
    answer:
      'DaVinci Resolve is supported natively: File → Import → Timeline loads resolve_timeline.otio in one step with linked per-scene WAVs, pauses, scene markers, and line markers. Every pack also includes ordered per-scene WAVs and scene_manifest.csv with exact offsets and timeline positions so any other NLE can place the clips and markers manually.'
  },
  {
    id: 'keys',
    question: 'Do I need API keys, or can I run completely offline?',
    answer:
      'You can run completely offline with zero API keys by installing the optional scenevoice-local companion for local ONNX voice packs, zero-shot cloning, and local Whisper line timing. If you want hosted voices, bring your own OpenRouter, ElevenLabs, or Deepgram keys — they are saved locally on your machine and never sent to us.'
  },
  {
    id: 'cloning',
    question: 'Does SceneVoice support voice cloning and voice design?',
    answer:
      'Yes. Manage reference clips in the built-in Voice Library (Web Studio /voices or scenevoice voices) for offline zero-shot cloning with scenevoice-local (local-pocket), loopback local-http servers, OpenRouter Fish Audio S3 Pro, or ElevenLabs Instant Voice Cloning and Voice Design.'
  },
  {
    id: 'revisions',
    question: 'Can I revise one scene without re-voicing the whole video?',
    answer:
      'Yes. Edit the scene text and regenerate only that scene (one click in Web Studio or scenevoice synth --scene N in the CLI). Every other scene WAV stays untouched, and packing rebuilds the Resolve timeline with the updated clip and markers.'
  },
  {
    id: 'languages',
    question: 'What languages and accents are supported?',
    answer:
      'Language and accent coverage follows the voice model you choose. Hosted models on OpenRouter (Gemini TTS) and ElevenLabs support dozens of languages and regional accents, while local ONNX packs such as Kokoro and Piper cover fast English and multilingual voices.'
  },
  {
    id: 'service',
    question: 'Can you voice and pack a script for me?',
    answer: `Yes. Email ${CONTACT_EMAIL} with your script if you prefer not to run SceneVoice yourself. We start with a free sample scene so you can hear the voice and test the DaVinci Resolve import first; full scripts are quoted per script based on length and voice choice.`
  },
  {
    id: 'license',
    question: 'Is SceneVoice really free and open source?',
    answer:
      'Yes. The SceneVoice CLI, local Web Studio, and scenevoice-local companion are MIT-licensed on GitHub, and everything runs locally on your computer. The "SceneVoice" and "Voice Your Scenes" names, brand assets, demo media, and site copy remain reserved.'
  }
];

export const SITE_NOTICES: SiteNotices = {
  licenseNotice: 'MIT-licensed code · Brand names and site media reserved',
  aiVoiceDisclosure: 'Voices are AI-generated.',
  githubUrl: GITHUB_REPO_URL,
  contactEmail: CONTACT_EMAIL,
  contactMailtoUrl: CONTACT_MAILTO_URL
};
