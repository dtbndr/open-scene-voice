// Shapes the M12 routes answer, written from the server code (src/scenevoice/web). Unknown fields pass through untyped.

export const KEY_NAMES = ['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY'] as const;
export type KeyName = (typeof KEY_NAMES)[number];

export interface KeyStatus {
  saved: boolean;
  value?: string;
}
export interface KeysView {
  path: string;
  keys: Record<string, KeyStatus>;
  ignored_environment: string[];
}

export type ToolState = 'checking' | 'ready' | 'not_ready';
export interface StarterModel {
  id: string;
  pack: string | null;
  model_type: string;
  speakers: string[];
  default_speaker: string | null;
  supports_cloning?: boolean;
  requires_espeak?: boolean;
}
export interface ToolEntry {
  name: string;
  state: ToolState;
  available: boolean;
  path: string | null;
  message: string | null;
  models?: StarterModel[];
  espeak_ready?: boolean;
  asr_ready?: boolean;
  custom_model?: StarterModel | null;
  custom_error?: string | null;
}
export interface ToolSetting {
  name: string;
  value: string | null;
  source: 'environment' | 'tools file' | null;
  problem: string | null;
}
export interface ToolPlatform {
  os: 'macos' | 'linux' | 'windows';
  arch: 'arm64' | 'x64' | 'other';
}
export interface ToolsView {
  path: string;
  tools: ToolEntry[];
  settings: ToolSetting[];
  platform?: ToolPlatform;
  version?: string;
}

export interface ProjectEntry {
  id: string;
  modified: number;
}
export interface ProjectList {
  workspace: string;
  projects: ProjectEntry[];
}
export interface CreatedProject {
  id: string;
}

export type JobKind = 'synth' | 'synth-scene' | 'beats' | 'beats-redo' | 'align' | 'pack';
export type JobMode = 'all' | 'rest' | 'restart';
export type JobState = 'idle' | 'starting' | 'running' | 'cancelling' | 'done' | 'failed' | 'cancelled';
export type FailureKind = 'missing_key' | 'bad_key' | 'quota' | 'provider_down' | 'invalid_input' | 'other';

export interface JobFailure {
  kind: FailureKind;
  message: string;
  scene: number | null;
  status: number | null;
}
export interface JobInfo {
  kind: JobKind;
  mode: JobMode | null;
  project: string;
  scene: number | null;
  started: boolean;
  finished: boolean;
  completed: boolean;
  total: number;
  scenes_done: number;
  failure: JobFailure | null;
  notice: string | null;
  /** The run id (32 hex): Cancel and the lookup name it. */
  run: string;
}
/** GET /api/jobs/current, also the 202 answer to a job start. */
export interface CurrentJob {
  state: JobState;
  job: JobInfo | null;
}

/** `state` and `end` events carry the current-job JSON plus `seq`; scene, note, ok and fail come from the child. */
export type StateEvent = CurrentJob & { type: 'state'; seq: number };
export type EndEvent = CurrentJob & { type: 'end'; seq: number };
export interface SceneEvent {
  type: 'scene';
  seq: number;
  command: string | null;
  message: string;
  state: 'started' | 'done';
  scene: number | null;
  total: number | null;
  path?: string;
}
export interface NoteEvent {
  type: 'note' | 'ok';
  seq: number;
  command: string | null;
  message: string;
}
export interface FailEvent {
  type: 'fail';
  seq: number;
  command: string | null;
  message: string;
  kind: FailureKind;
  scene: number | null;
  line: number | null;
  status: number | null;
}
export type JobEvent = StateEvent | EndEvent | SceneEvent | NoteEvent | FailEvent;

/** Availability from disk, per kind; it does not carry busy. */
export interface Can {
  synth: { all: boolean; rest: boolean; restart: boolean };
  synth_scene: boolean;
  align: boolean;
  beats: boolean;
  beats_redo: boolean;
  pack: boolean;
}

export interface AudioScene {
  ordinal: number;
  voiced: boolean;
  sha256?: string | null; // the WAV version; null when unvoiced
  duration_ms?: number | null; // WAV length in ms when readable; null when unvoiced or unreadable
  recorded: boolean;
  wav_matches_record: boolean | null; // null when the scene is unvoiced or unrecorded
  text_matches: boolean | null;
  // What was voiced: the witness's text, else the plan body when text_matches is null (not checked yet, common before
  // Pack); null when unvoiced.
  voiced_text?: string | null;
}

export interface AudioSettings {
  voice?: string | null;
  model?: string | null;
  instruction?: string | null;
  custom_model?: string | null;
}

export interface AudioView {
  scenes: AudioScene[];
  extra_ordinals: number[];
  record: unknown;
  settings?: AudioSettings | null;
}

/** GET /api/catalog: `voices` is null when the voice is a pasted ID (ElevenLabs). `installed` is null for a hosted
 * provider; for a local one (e.g. local-http) it maps each model to whether its endpoint or runtime is ready on
 * this computer. `id` is the provider's registry key. */
export type CloningMode = 'only' | 'both';

export type VoiceSource = 'upload' | 'record' | 'design';

export interface VoiceElevenLabsLink {
  voice_id: string;
  ref_sha256: string;
}

export interface CatalogCustomVoiceElevenLabsLink extends VoiceElevenLabsLink {
  stale: boolean;
}

export interface CatalogCustomVoice {
  slug: string;
  name: string;
  source: VoiceSource;
  duration_s: number;
  elevenlabs?: CatalogCustomVoiceElevenLabsLink | null;
}

export interface ModelMarkupCapabilities {
  native_pauses: boolean;
  cues: string[];
  spans: string[];
}

export interface SceneMarkup {
  tags: string[];
  pause_requests: number;
}

export interface CatalogProvider {
  id: string;
  models: string[];
  env_names: string[];
  voices: string[] | null;
  accepts_instruction: boolean;
  installed: Record<string, boolean> | null;
  checking?: boolean;
  voices_by_model?: Record<string, string[]>;
  default_voices_by_model?: Record<string, string>;
  model_labels?: Record<string, string>;
  accepts_custom_model?: boolean;
  cloning_by_model?: Record<string, CloningMode>;
  custom_model_cloning?: CloningMode;
  markup_by_model?: Record<string, ModelMarkupCapabilities>;
}
export interface Catalog {
  providers: Record<string, CatalogProvider>;
  custom_voices?: CatalogCustomVoice[];
  aligner_checking?: boolean;
  local_http_aligner_checking?: boolean;
}

/** The parts of GET /api/projects/{id} that the confirm builder reads; everything else passes through. */
export interface ProjectDetail {
  script: {
    present?: boolean;
    ok?: boolean;
    revision: string | null;
    problem?: { line: number; message: string } | null;
    scenes: { ordinal: number; title?: string; characters: number; markup?: SceneMarkup }[];
    total_characters: number;
    [field: string]: unknown;
  };
  audio?: AudioView;
  /** `state` is none | fresh | stale | invalid; the page never derives availability from it (use `can`). */
  beats?: { state?: string; [field: string]: unknown };
  /** Availability from disk, per kind; it does not carry busy. */
  can?: Can;
  /** The server always sends all three fields; `stale_scenes` is empty unless `state` is `stale`. */
  line_markers?: {
    state: 'none' | 'unreadable' | 'fresh' | 'stale';
    stale_scenes: number[];
    listen_scenes: number;
    /** Total length of the voiced scenes in seconds; null when a duration could not be read. */
    audio_seconds?: number | null;
    /** The recorded OpenRouter price in USD per audio second (inferred reading of an undocumented unit); null when unknown. */
    hosted_price_usd_per_second?: number | null;
  };
  /** Which pack outputs exist on disk (scene_manifest.csv, resolve_timeline.otio). */
  pack?: { manifest: boolean; timeline: boolean };
  /** The local starter aligner is ready by cached smoke check. */
  aligner_ready?: boolean;
  /** True while the local starter aligner's background check is still running. */
  aligner_checking?: boolean;
  /** The local HTTP aligner is ready by cached smoke check. */
  local_http_aligner_ready?: boolean;
  /** True while the local HTTP aligner's background check is still running. */
  local_http_aligner_checking?: boolean;
  [field: string]: unknown;
}

export type Aligner = 'local' | 'local-http' | 'openrouter';

/** The body of POST /api/projects/{id}/jobs. */
export interface StartBody {
  kind: JobKind;
  mode?: JobMode;
  scene?: number;
  voice?: string;
  model?: string;
  instruction?: string;
  confirm?: { scenes: number; characters?: number; model?: string; revision: string };
  /** align only: which aligner runs (the echo and the confirm must match it). */
  aligner?: Aligner;
}

/** GET /api/projects/{id}/script. */
export interface ScriptText {
  text: string;
}
/** POST /api/projects/{id}/check: the first problem only. */
export type CheckAnswer =
  | { ok: true; scenes: number }
  | { ok: false; problems: { line: number; message: string }[] };

/** GET /api/projects/{id}/timings: per fresh scene the stored lines; a stale, unvoiced or unreadable scene is absent. */
export interface ScenesTimings {
  scenes: { ordinal: number; lines: { text: string; start_ms: number | null; first_word_unheard?: boolean }[] }[];
}

/** GET /api/projects/{id}/beats: the sidecar as parsed, light-checked only; the page type-guards what it renders. */
export interface BeatsDocument {
  version: number;
  script_sha256: string;
  scenes: unknown[];
}

/** POST /api/audition request body. */
export interface AuditionRequest {
  text: string;
  model: string;
  voice: string;
  confirm: { characters: number; model: string };
  instruction?: string;
}

/** Structured provider/CLI failure returned in a 200 `{ ok: false, failure }` audition answer. */
export interface AuditionFailure {
  kind: FailureKind;
  message: string;
  status: number | null;
}

/** POST /api/audition 200 response union. */
export type AuditionResponse =
  | { ok: true; id: string; audio_url: string; duration_s: number }
  | { ok: false; failure: AuditionFailure };

/** POST /api/audition/check request body. */
export interface AuditionCheckRequest {
  text: string;
  model: string;
}

/** POST /api/audition/check 200 response union. */
export type AuditionCheckResponse =
  | { ok: false; message: string }
  | { ok: true; unsupported_tags: string[]; pause_requests: number };

/** Stored Voice Library record returned by `/api/voices`. */
export interface VoiceRecord {
  slug: string;
  name: string;
  source: VoiceSource;
  created_at: string;
  duration_s: number;
  sha256: string;
  transcript: string | null;
  design_prompt: string | null;
  elevenlabs: VoiceElevenLabsLink | null;
}

/** Loopback `local-http` VoiceDesign readiness reported by `GET /api/voices`. */
export interface VoiceDesignStatus {
  configured: boolean;
  url: string | null;
  model: string | null;
  problem: string | null;
}

/** GET /api/voices response body. */
export interface VoicesView {
  voices: VoiceRecord[];
  design: VoiceDesignStatus;
}

/** POST /api/voices request body (either browser-encoded WAV upload/recording or a VoiceDesign preview). */
export type VoiceCreateRequest =
  | {
      slug: string;
      name?: string;
      source: 'upload' | 'record';
      transcript?: string | null;
      wav_base64: string;
      force?: boolean;
    }
  | {
      slug: string;
      name?: string;
      source?: 'design';
      transcript?: string | null;
      preview_id: string;
      force?: boolean;
    };

export type VoiceDesignProvider = 'local-http' | 'elevenlabs';

/** Confirmation echo required for hosted ElevenLabs `POST /api/voices/design`. */
export interface VoiceDesignConfirm {
  provider: 'elevenlabs';
  prompt: string;
  text: string | null;
  model: string | null;
}

/** POST /api/voices/design request body. */
export interface VoiceDesignRequest {
  provider?: VoiceDesignProvider;
  prompt: string;
  text?: string | null;
  model?: string | null;
  confirm?: VoiceDesignConfirm;
}

/** One server-held preview item in a `POST /api/voices/design` response. */
export interface VoiceDesignPreviewItem {
  id: string;
  index: number;
  audio_url: string;
  duration_s: number;
  sha256: string;
}

/** Structured provider/CLI failure returned in hosted ElevenLabs voice routes. */
export interface HostedVoiceFailure {
  kind: FailureKind;
  message: string;
  status: number | null;
}

/** POST /api/voices/design 200 response union. */
export type VoiceDesignResponse =
  | {
      ok: true;
      provider: 'local-http';
      id: string;
      audio_url: string;
      duration_s: number;
      sha256: string;
      transcript: string;
      design_prompt: string;
      previews: VoiceDesignPreviewItem[];
    }
  | {
      ok: true;
      provider: 'elevenlabs';
      transcript: string;
      design_prompt: string;
      previews: VoiceDesignPreviewItem[];
    }
  | {
      ok: false;
      failure: { message: string; kind?: FailureKind; status?: number | null };
    };

/** POST /api/voices/design/save-remote request body (never includes `transcript`). */
export interface VoiceSaveRemoteRequest {
  preview_id: string;
  slug: string;
  name?: string;
  force?: boolean;
  confirm: { preview_id: string; slug: string; save_remote: true };
}

/** POST /api/voices/design/save-remote 200 response union. */
export type VoiceSaveRemoteResponse =
  | { ok: true; voice: VoiceRecord }
  | { ok: false; failure: HostedVoiceFailure };

/** POST /api/voices/{slug}/elevenlabs/upload request body. */
export interface VoiceElevenLabsUploadRequest {
  name?: string;
  remove_background_noise?: boolean;
  confirm: { slug: string; sha256: string };
}

/** POST /api/voices/{slug}/elevenlabs/upload 200 response union. */
export type VoiceElevenLabsUploadResponse =
  | { ok: true; voice: VoiceRecord; requires_verification: boolean }
  | { ok: false; failure: HostedVoiceFailure };

/** POST /api/voices/{slug}/elevenlabs/unlink request body. */
export type VoiceElevenLabsUnlinkRequest =
  | { delete_remote?: false }
  | { delete_remote: true; confirm: { slug: string; voice_id: string } };

/** POST /api/voices/{slug}/elevenlabs/unlink 200 response union. */
export type VoiceElevenLabsUnlinkResponse =
  | { ok: true; voice: VoiceRecord }
  | { ok: false; failure: HostedVoiceFailure };

/** POST /api/voices/{slug}/delete request body (remote ElevenLabs delete). */
export interface VoiceDeleteRemoteRequest {
  delete_remote: true;
  confirm: { slug: string; voice_id: string };
}

/** POST /api/voices/{slug}/delete 200 response union. */
export type VoiceDeleteRemoteResponse =
  | { ok: true; deleted: string }
  | { ok: false; failure: HostedVoiceFailure };
