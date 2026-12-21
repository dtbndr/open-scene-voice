import {
  CONTACT_EMAIL,
  CONTACT_MAILTO_URL,
  GITHUB_INSTALL_GUIDE_URL,
  GITHUB_REPO_URL,
  PHONE_DISPLAY,
  PHONE_TEL_URL,
  SCENEVOICE_LOCAL_WHEEL_URL,
  SCENEVOICE_WHEEL_URL,
  WHEEL_VERSION,
  WHATSAPP_URL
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

export interface ComparisonPath {
  id: 'self' | 'service';
  badge: string;
  title: string;
  subtitle: string;
  priceLine: string;
  bullets: string[];
  primaryCta: { label: string; href: string; external?: boolean };
  secondaryCta?: { label: string; href: string; external?: boolean };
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
  whatsappUrl: string;
  phoneDisplay: string;
  phoneTelUrl: string;
  contactEmail: string;
  contactMailtoUrl: string;
}

export interface HeroContent {
  eyebrow: string;
  headline: string;
  subheadline: string;
  primaryCta: { label: string; href: string };
  secondaryCta: { label: string; href: string };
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
  headline: 'Script to DaVinci Resolve voiceover timeline',
  subheadline:
    'Turn a scene-marked creator script into a ready-to-import DaVinci Resolve timeline with linked per-scene WAVs, scene markers, and line markers. Run the local Web Studio or CLI free on your own machine — offline or BYOK — or have us voice and pack it for you.',
  primaryCta: { label: 'Install free', href: '#install' },
  secondaryCta: { label: 'Want it done for you? Free sample scene →', href: '#paths' },
  highlights: [
    'Local Web Studio + CLI',
    'Offline voices & cloning or BYOK',
    'One-step DaVinci Resolve .otio import',
    'Re-voice 1 scene without redoing the video'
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
      'Parses your Markdown script with ## scene headings into ordered scenes, lines, and pacing metadata.'
  },
  {
    id: 'synth',
    command: 'scenevoice synth',
    title: '2. Synth voices',
    description:
      'Voices every scene with one consistent local or hosted model — or re-voices a single scene with --scene N.'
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
    command: 'scenevoice pack --editor resolve',
    title: '4. Pack timeline',
    description:
      'Writes resolve_timeline.otio with linked per-scene WAVs, scene and line markers, plus scene_manifest.csv.'
  }
];

export const CAPABILITIES: readonly CapabilityHighlight[] = [
  {
    title: 'Local Web Studio + CLI',
    description:
      'Use the browser UI with scene editors, quick /try auditions, and a Voice Library — or script the exact same pipeline from your terminal.'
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

export const COMPARISON_PATHS: readonly ComparisonPath[] = [
  {
    id: 'self',
    badge: 'Open Source · MIT',
    title: 'Run it yourself',
    subtitle: 'Install locally in 4 commands. Zero subscriptions, zero cloud lock-in.',
    priceLine: 'Free forever · MIT License',
    bullets: [
      'Full local Web Studio (scenevoice web) and CLI pipeline',
      'Offline voices, cloning, and alignment via optional scenevoice-local',
      'Bring your own OpenRouter, ElevenLabs, or Deepgram API keys',
      'DaVinci Resolve .otio timeline + linked WAVs + scene_manifest.csv',
      'Unlimited 1-scene revisions with zero per-export fees'
    ],
    primaryCta: { label: 'Install v0.8.0 below', href: '#install' },
    secondaryCta: { label: 'View source on GitHub', href: GITHUB_REPO_URL, external: true }
  },
  {
    id: 'service',
    badge: 'Managed Service',
    title: 'Done for you',
    subtitle: 'Send your script — Voice Your Scenes delivers the finished Resolve pack.',
    priceLine: 'Free sample scene · then quoted per script',
    bullets: [
      'Hear your own script voiced in a free sample scene before paying',
      'Voice casting, pacing direction, and pronunciation passes handled for you',
      'Delivered as a ready-to-import DaVinci Resolve .otio pack + WAVs + CSV',
      'Fast per-scene pickup revisions when your script changes',
      `Direct creator support via WhatsApp (${PHONE_DISPLAY}) or email`
    ],
    primaryCta: {
      label: `WhatsApp ${PHONE_DISPLAY}`,
      href: WHATSAPP_URL,
      external: true
    },
    secondaryCta: {
      label: `Email ${CONTACT_EMAIL}`,
      href: CONTACT_MAILTO_URL,
      external: true
    }
  }
];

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
    question: 'How does the done-for-you service work and what does it cost?',
    answer: `Message us on WhatsApp (${PHONE_DISPLAY}) or email ${CONTACT_EMAIL} with your script. We start with a free sample scene so you can hear the voice and test the DaVinci Resolve import first. Full scripts are quoted per script based on length and voice choice.`
  },
  {
    id: 'license',
    question: 'Is SceneVoice really free and open source?',
    answer:
      'Yes. The SceneVoice CLI, local Web Studio, and scenevoice-local companion are MIT-licensed on GitHub, and everything runs locally on your computer. The "SceneVoice" and "Voice Your Scenes" names, brand assets, demo media, and marketing copy remain reserved.'
  }
];

export const SITE_NOTICES: SiteNotices = {
  licenseNotice:
    'SceneVoice code is open source under the MIT License. "SceneVoice" and "Voice Your Scenes", along with associated brand assets, demo media, and marketing copy, are reserved and not covered by the MIT License.',
  aiVoiceDisclosure: 'Voices are AI-generated.',
  githubUrl: GITHUB_REPO_URL,
  whatsappUrl: WHATSAPP_URL,
  phoneDisplay: PHONE_DISPLAY,
  phoneTelUrl: PHONE_TEL_URL,
  contactEmail: CONTACT_EMAIL,
  contactMailtoUrl: CONTACT_MAILTO_URL
};
