// The one typed client every screen uses (U6). URLs come only from validated project ids and key-name constants.
import { ApiError, FIXED_MESSAGE, NetworkError, notifyStaleLink } from './errors';
import type {
  AuditionCheckRequest,
  AuditionCheckResponse,
  AuditionRequest,
  AuditionResponse,
  Catalog,
  BeatsDocument,
  ScenesTimings,
  CheckAnswer,
  CreatedProject,
  CurrentJob,
  KeyName,
  KeysView,
  ProjectDetail,
  ProjectList,
  ScriptText,
  StartBody,
  ToolsView,
  VoiceCreateRequest,
  VoiceDeleteRemoteRequest,
  VoiceDeleteRemoteResponse,
  VoiceDesignRequest,
  VoiceDesignResponse,
  VoiceElevenLabsUnlinkRequest,
  VoiceElevenLabsUnlinkResponse,
  VoiceElevenLabsUploadRequest,
  VoiceElevenLabsUploadResponse,
  VoiceRecord,
  VoiceSaveRemoteRequest,
  VoiceSaveRemoteResponse,
  VoicesView
} from './types';

async function request<T>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, credentials: 'same-origin' };
  if (method === 'POST' || method === 'PUT') {
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(body ?? {});
  }
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new NetworkError();
  }
  let parsed: unknown = null;
  try {
    parsed = await response.json();
  } catch {
    parsed = null;
  }
  if (response.ok) return parsed as T;
  const error = envelope(parsed);
  const failure = error
    ? new ApiError(response.status, error.kind, error.message)
    : new ApiError(response.status, 'internal_error', FIXED_MESSAGE);
  if (response.status === 401 && failure.kind === 'stale_link') notifyStaleLink();
  throw failure;
}

function envelope(value: unknown): { kind: string; message: string } | null {
  if (typeof value !== 'object' || value === null) return null;
  const inner = (value as { error?: unknown }).error;
  if (typeof inner !== 'object' || inner === null) return null;
  const { kind, message } = inner as { kind?: unknown; message?: unknown };
  return typeof kind === 'string' && typeof message === 'string' ? { kind, message } : null;
}

// A project id is checked by the server's pattern before it reaches a URL; the segment is still encoded.
const PROJECT_ID = /^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$/;
export function isProjectId(id: string): boolean {
  return PROJECT_ID.test(id);
}
function projectPath(id: string, tail = ''): string {
  if (!isProjectId(id)) throw new Error('not a project id');
  return `/api/projects/${encodeURIComponent(id)}${tail}`;
}

// A voice slug is strictly ASCII [a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?; preview ids are 32 lowercase hex chars.
const VOICE_SLUG = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;
const DESIGN_PREVIEW_ID = /^[0-9a-f]{32}$/;

function voicePath(slug: string, tail = ''): string {
  if (!VOICE_SLUG.test(slug)) throw new Error('not a voice slug');
  return `/api/voices/${slug}${tail}`;
}

export const api = {
  keys: () => request<KeysView>('GET', '/api/keys'),
  saveKey: (name: KeyName, value: string) =>
    request<KeysView>('PUT', `/api/keys/${encodeURIComponent(name)}`, { value }),
  removeKey: (name: KeyName) => request<KeysView>('DELETE', `/api/keys/${encodeURIComponent(name)}`),
  tools: () => request<ToolsView>('GET', '/api/tools'),
  saveTool: (name: string, value: string) =>
    request<ToolsView>('PUT', `/api/tools/${encodeURIComponent(name)}`, { value }),
  removeTool: (name: string) => request<ToolsView>('DELETE', `/api/tools/${encodeURIComponent(name)}`),
  checkTools: (tool?: string) =>
    request<ToolsView>('POST', '/api/tools/check', tool === undefined ? {} : { tool }),
  projects: () => request<ProjectList>('GET', '/api/projects'),
  createProject: (name: string) => request<CreatedProject>('POST', '/api/projects', { name }),
  project: (id: string) => request<ProjectDetail>('GET', projectPath(id)),
  script: (id: string) => request<ScriptText>('GET', projectPath(id, '/script')),
  saveScript: (id: string, text: string) => request<{ saved: boolean }>('PUT', projectPath(id, '/script'), { text }),
  checkScript: (id: string, text: string) => request<CheckAnswer>('POST', projectPath(id, '/check'), { text }),
  catalog: () => request<Catalog>('GET', '/api/catalog'),
  beats: (id: string) => request<BeatsDocument>('GET', projectPath(id, '/beats')),
  startJob: (id: string, body: StartBody) => request<CurrentJob>('POST', projectPath(id, '/jobs'), body),
  timings: (id: string) => request<ScenesTimings>('GET', projectPath(id, '/timings')),
  marks: (id: string) => request<{ ordinals: number[] }>('GET', projectPath(id, '/marks')),
  setMark: (id: string, ordinal: number, sha256: string, marked: boolean) =>
    request<{ saved: boolean }>('POST', projectPath(id, '/marks'), { ordinal, sha256, marked }),
  reveal: (id: string) => request<{ ok: boolean }>('POST', projectPath(id, '/reveal')),
  currentJob: () => request<CurrentJob>('GET', '/api/jobs/current'),
  cancelJob: (run: string) => request<{ cancelling: boolean }>('POST', '/api/jobs/current/cancel', { run }),
  getJobByRun: (run: string) => request<CurrentJob>('GET', `/api/jobs/current?run=${encodeURIComponent(run)}`),
  audition: (body: AuditionRequest) => request<AuditionResponse>('POST', '/api/audition', body),
  checkAudition: (body: AuditionCheckRequest) => request<AuditionCheckResponse>('POST', '/api/audition/check', body),
  voices: () => request<VoicesView>('GET', '/api/voices'),
  addVoice: (body: VoiceCreateRequest) => request<{ voice: VoiceRecord }>('POST', '/api/voices', body),
  deleteVoice: (slug: string) => request<{ deleted: string }>('DELETE', voicePath(slug)),
  designVoice: (body: VoiceDesignRequest) => request<VoiceDesignResponse>('POST', '/api/voices/design', body),
  saveRemoteDesign: (body: VoiceSaveRemoteRequest) =>
    request<VoiceSaveRemoteResponse>('POST', '/api/voices/design/save-remote', body),
  uploadVoiceElevenLabs: (slug: string, body: VoiceElevenLabsUploadRequest) =>
    request<VoiceElevenLabsUploadResponse>('POST', voicePath(slug, '/elevenlabs/upload'), body),
  unlinkVoiceElevenLabs: (slug: string, body: VoiceElevenLabsUnlinkRequest) =>
    request<VoiceElevenLabsUnlinkResponse>('POST', voicePath(slug, '/elevenlabs/unlink'), body),
  deleteVoiceRemote: (slug: string, body: VoiceDeleteRemoteRequest) =>
    request<VoiceDeleteRemoteResponse>('POST', voicePath(slug, '/delete'), body)
};

export const getCatalog = api.catalog;

/**
 * The audio route's URL; ordinals are zero-padded to NNN.wav (the server takes three to six digits). With `sha256` the
 * server serves the file only while it is that version (409 `changed` otherwise), so every range request is checked.
 */
export function audioUrl(projectId: string, ordinal: number, sha256?: string | null): string {
  const url = projectPath(projectId, `/audio/${String(ordinal).padStart(3, '0')}.wav`);
  return sha256 ? `${url}?sha256=${encodeURIComponent(sha256)}` : url;
}

/** The pack zip download URL (same-origin GET navigation; the cookie authenticates it). */
export function packZipUrl(projectId: string): string {
  return projectPath(projectId, '/pack.zip');
}

/** The same-origin stream URL; the job store opens it. */
export const EVENTS_URL = '/api/jobs/current/events';

/** Validated voice reference audio URL (`/api/voices/{slug}/audio.wav`). */
export function voiceAudioUrl(slug: string): string {
  return voicePath(slug, '/audio.wav');
}

/** Validated VoiceDesign preview audio URL (`/api/voices/design/previews/{id}.wav`). */
export function designPreviewAudioUrl(id: string): string {
  if (!DESIGN_PREVIEW_ID.test(id)) throw new Error('not a design preview id');
  return `/api/voices/design/previews/${id}.wav`;
}
