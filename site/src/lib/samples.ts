export type VoiceId = 'charon' | 'kore' | 'sulafat' | 'algenib' | 'gacrux';

export interface SampleScene {
  readonly index: number;
  readonly number: number;
  readonly title: string;
  readonly shortTitle: string;
  readonly text: string;
  readonly words: readonly string[];
  readonly wordEnds: readonly number[];
  readonly imagePath: string;
}

export interface SampleVoice {
  readonly id: VoiceId;
  readonly name: string;
  readonly style: string;
  readonly accent: string;
  readonly durationsSec: readonly [number, number, number, number, number];
  readonly totalSec: number;
}

export const DEMO_VIDEO_PATH = '/video/resolve-import.mp4';
export const DEMO_POSTER_PATH = '/video/resolve-import.jpg';

const TIMELINE_TOTAL_SEC = 99.04;

const RAW_SCENES: readonly { title: string; text: string }[] = [
  {
    title: 'Scene 1: The Opening Hook',
    text: 'Rome was burning, but one man refused to panic. In the winter of 169 AD, Emperor Marcus Aurelius faced plague, war, and betrayal, all at once. Most rulers would have crumbled. Marcus opened a notebook instead.'
  },
  {
    title: 'Scene 2: The Plague',
    text: 'It started along the eastern borders. Soldiers returning from campaign brought with them an unseen enemy. The Antonine Plague spread along the trade roads, through the cities, and into the heart of the empire. Entire villages emptied. Armies thinned. Some historians believe millions died.'
  },
  {
    title: 'Scene 3: War on the Danube',
    text: 'While the plague raged, the northern frontier collapsed. Germanic tribes, including the Marcomanni, poured across the Danube. Rome needed a general, but the man on the throne was a philosopher. He left the comforts of the capital and marched north. He would spend most of his final years in cold, muddy camps.'
  },
  {
    title: 'Scene 4: Philosophy in the Trenches',
    text: 'Every evening, after the fighting, Marcus retreated to his tent and wrote. These were not speeches for the public. They were private notes to himself, reminders of how to stay calm, stay fair, and stay human. We now know them as the Meditations.'
  },
  {
    title: 'Scene 5: The Lesson',
    text: 'The Meditations do not read like the diary of a man who was winning. They read like the notes of a man trying to hold steady while the world shook. Control what you can. Accept what you cannot. Do the next right thing. Nearly two thousand years later, that advice still works.'
  }
];

function computeWordEnds(text: string): { words: readonly string[]; wordEnds: readonly number[] } {
  const words = text.split(' ');
  const total = text.length || 1;
  let acc = 0;
  const wordEnds = words.map((word, index) => {
    acc += word.length + (index < words.length - 1 ? 1 : 0);
    return acc / total;
  });
  return { words, wordEnds };
}

export const SCENES: readonly SampleScene[] = RAW_SCENES.map((raw, index) => {
  const { words, wordEnds } = computeWordEnds(raw.text);
  const number = index + 1;
  return {
    index,
    number,
    title: raw.title,
    shortTitle: raw.title.replace(/^Scene \d+:\s*/, ''),
    text: raw.text,
    words,
    wordEnds,
    imagePath: `/img/scene-${number}.webp`
  };
});

interface RawVoice {
  readonly id: VoiceId;
  readonly name: string;
  readonly style: string;
  readonly accent: string;
  readonly weights: readonly [number, number, number, number, number];
}

const RAW_VOICES: readonly RawVoice[] = [
  {
    id: 'charon',
    name: 'Narrator',
    style: 'Assured',
    accent: 'British English',
    weights: [17.084, 22.132, 21.002, 17.569, 18.659]
  },
  {
    id: 'kore',
    name: 'Anchor',
    style: 'Crisp',
    accent: 'British English',
    weights: [16.236, 20.477, 21.405, 18.255, 18.174]
  },
  {
    id: 'sulafat',
    name: 'Storyteller',
    style: 'Inviting',
    accent: 'American English',
    weights: [16.438, 19.426, 21.446, 16.882, 19.103]
  },
  {
    id: 'algenib',
    name: 'Veteran',
    style: 'Gritty',
    accent: 'American English',
    weights: [16.034, 18.174, 19.911, 17.246, 19.952]
  },
  {
    id: 'gacrux',
    name: 'Elder',
    style: 'Seasoned',
    accent: 'Australian English',
    weights: [18.255, 22.859, 19.952, 19.305, 19.628]
  }
];

export const VOICES: readonly SampleVoice[] = RAW_VOICES.map((raw) => {
  const durationsSec = raw.weights.map((w) => (w * TIMELINE_TOTAL_SEC) / 100) as [
    number,
    number,
    number,
    number,
    number
  ];
  const totalSec = durationsSec.reduce((sum, d) => sum + d, 0);
  return {
    id: raw.id,
    name: raw.name,
    style: raw.style,
    accent: raw.accent,
    durationsSec,
    totalSec
  };
});

export function audioPathFor(voiceId: VoiceId, sceneIndex: number): string {
  return `/audio/${voiceId}/${String(sceneIndex + 1).padStart(3, '0')}.mp3`;
}

export function formatTime(seconds: number): string {
  const rounded = Math.max(0, Math.round(Number.isFinite(seconds) ? seconds : 0));
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, '0')}`;
}

export function sceneTimeRange(
  voice: SampleVoice,
  sceneIndex: number
): { startSec: number; endSec: number } {
  let startSec = 0;
  for (let i = 0; i < sceneIndex; i++) {
    startSec += voice.durationsSec[i] ?? 0;
  }
  const endSec = startSec + (voice.durationsSec[sceneIndex] ?? 0);
  return { startSec, endSec };
}

export function highlightedWordCount(
  wordEnds: readonly number[],
  currentTimeSec: number,
  durationSec: number
): number {
  if (
    wordEnds.length === 0 ||
    !Number.isFinite(durationSec) ||
    durationSec <= 0 ||
    !Number.isFinite(currentTimeSec) ||
    currentTimeSec <= 0
  ) {
    return 0;
  }
  const frac = Math.min(1, Math.max(0, currentTimeSec / durationSec));
  if (frac >= 1) {
    return wordEnds.length;
  }
  let count = 0;
  while (count < wordEnds.length && wordEnds[count] <= frac) {
    count++;
  }
  return count;
}
