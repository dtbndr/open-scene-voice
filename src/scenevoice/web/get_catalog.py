from __future__ import annotations

import os
import threading
from collections.abc import Mapping
from typing import Any

from scenevoice.markup import model_markup_capabilities
from scenevoice.synth import PROVIDERS, ProviderSpec
from scenevoice.voices import VoiceRecord, list_voices

from .aligner_ready import aligner_checking, local_http_aligner_checking
from .json_response import json_response
from .request import Request
from .response import Response
from .route_table import Handler
from .tools_cache import PROVIDER_TOOLS, CachedStarterModel, ToolsCache

_LOCAL_PACK_MODELS: tuple[tuple[str, str, str], ...] = (
    ("local-kokoro", "kokoro", "Local \u2014 Kokoro"),
    ("local-kitten", "kitten", "Local \u2014 Kitten"),
    ("local-piper", "piper", "Local \u2014 Piper"),
    ("local-pocket", "pocket", "Local \u2014 Pocket (Clone)"),
)


def _list_custom_voices(
    env: Mapping[str, str],
    voices_lock: threading.Lock | None,
) -> list[VoiceRecord]:
    try:
        if voices_lock is not None:
            with voices_lock:
                return list_voices(env)
        return list_voices(env)
    except Exception:
        return []


def _local_starter_fields(
    spec: ProviderSpec,
    tools_cache: ToolsCache | None,
    custom_voice_ids: list[str],
) -> tuple[dict[str, bool], dict[str, list[str]], dict[str, str], dict[str, str], dict[str, str]]:
    cloning_by_model: dict[str, str] = dict(spec.cloning_by_model or {})
    if tools_cache is None:
        return dict.fromkeys(spec.models, False), {}, {}, {}, cloning_by_model
    snap = tools_cache.starter_snapshot()
    espeak = snap.espeak_ready is True
    by_pack: dict[str, CachedStarterModel] = {
        m.pack: m for m in (snap.models or ()) if m.pack is not None
    }
    installed: dict[str, bool] = {}
    voices_by_model: dict[str, list[str]] = {}
    default_voices_by_model: dict[str, str] = {}
    model_labels: dict[str, str] = {}
    for model_id, pack_name, label in _LOCAL_PACK_MODELS:
        model = by_pack.get(pack_name)
        installed[model_id] = model is not None and (not model.requires_espeak or espeak)
        model_labels[model_id] = label
        if model is not None:
            if model.supports_cloning:
                voices_by_model[model_id] = list(custom_voice_ids)
            else:
                voices_by_model[model_id] = list(model.speakers)
            if model.default_speaker is not None:
                default_voices_by_model[model_id] = model.default_speaker
    custom = snap.custom_model
    installed["local-custom"] = custom is not None and (not custom.requires_espeak or espeak)
    model_labels["local-custom"] = (
        f"Local \u2014 Custom ({custom.id})" if custom is not None else "Local \u2014 Custom"
    )
    if custom is not None:
        if custom.supports_cloning:
            cloning_by_model["local-custom"] = "only"
            voices_by_model["local-custom"] = list(custom_voice_ids)
        else:
            voices_by_model["local-custom"] = list(custom.speakers)
        if custom.default_speaker is not None:
            default_voices_by_model["local-custom"] = custom.default_speaker
    return installed, voices_by_model, default_voices_by_model, model_labels, cloning_by_model


def _installed(spec: ProviderSpec, environ: Mapping[str, str], tools_cache: ToolsCache | None) -> dict[str, bool] | None:
    """None for a hosted provider; for a local one, per model: from cached smoke check when available, else presence."""
    if spec.check_ready is None:
        return None
    if spec.id == "local":
        return _local_starter_fields(spec, tools_cache, [])[0]
    if tools_cache is not None and spec.id in PROVIDER_TOOLS:
        ready = tools_cache.tool_state(PROVIDER_TOOLS[spec.id]) == "ready"
        return dict.fromkeys(spec.models, ready)
    return {model: spec.check_ready(environ, model) is None for model in spec.models}


def _checking(spec: ProviderSpec, tools_cache: ToolsCache | None) -> bool:
    if tools_cache is None or spec.id not in PROVIDER_TOOLS:
        return False
    return tools_cache.tool_state(PROVIDER_TOOLS[spec.id]) == "checking"


def _voices(spec: ProviderSpec, environ: Mapping[str, str], tools_cache: ToolsCache | None) -> list[str] | None:
    if spec.id == "local":
        return []
    static = spec.voices_for(environ)
    if static is not None:
        return list(static)
    if tools_cache is not None and spec.id in PROVIDER_TOOLS:
        discovered = tools_cache.tool_speakers(PROVIDER_TOOLS[spec.id])
        if discovered:
            return list(discovered)
    return None


def _markup_by_model(spec: ProviderSpec) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for model in spec.models:
        caps = model_markup_capabilities(model)
        result[model] = {
            "native_pauses": caps.native_pauses,
            "cues": list(caps.cues),
            "spans": list(caps.spans),
        }
    return result


def _provider_entry(
    spec: ProviderSpec,
    env: Mapping[str, str],
    tools_cache: ToolsCache | None,
    custom_voice_ids: list[str],
) -> dict[str, Any]:
    markup_by_model = _markup_by_model(spec)
    if spec.id == "local":
        installed, voices_by_model, default_voices_by_model, model_labels, cloning_by_model = _local_starter_fields(
            spec, tools_cache, custom_voice_ids
        )
        return {
            "id": spec.id,
            "models": list(spec.models),
            "env_names": list(spec.env_names),
            "voices": [],
            "accepts_custom_model": spec.matches_model is not None,
            "accepts_instruction": spec.accepts_instruction,
            "installed": installed,
            "checking": _checking(spec, tools_cache),
            "voices_by_model": voices_by_model,
            "default_voices_by_model": default_voices_by_model,
            "model_labels": model_labels,
            "cloning_by_model": cloning_by_model,
            "markup_by_model": markup_by_model,
        }
    entry: dict[str, Any] = {
        "id": spec.id,
        "models": list(spec.models),
        "env_names": list(spec.env_names),
        "voices": _voices(spec, env, tools_cache),
        "accepts_custom_model": spec.matches_model is not None,
        "accepts_instruction": spec.accepts_instruction,
        "installed": _installed(spec, env, tools_cache),
        "checking": _checking(spec, tools_cache),
        "markup_by_model": markup_by_model,
    }
    if spec.cloning_by_model is not None:
        entry["cloning_by_model"] = dict(spec.cloning_by_model)
    if spec.custom_model_cloning is not None:
        entry["custom_model_cloning"] = spec.custom_model_cloning
    if spec.voices_by_model is not None:
        entry["voices_by_model"] = {model: list(voices) for model, voices in spec.voices_by_model.items()}
    if spec.default_voices_by_model is not None:
        entry["default_voices_by_model"] = dict(spec.default_voices_by_model)
    return entry


def get_catalog(
    environ: Mapping[str, str] | None = None,
    *,
    tools_cache: ToolsCache | None = None,
    voices_lock: threading.Lock | None = None,
) -> dict[str, dict[str, Handler]]:
    """GET /api/catalog: per provider id its models, env names, voices (None when the voice is a pasted ID), capabilities and, for a local provider, whether it is installed/checking."""
    env = os.environ if environ is None else environ

    def handle(request: Request) -> Response:
        records = _list_custom_voices(env, voices_lock)
        custom_voice_ids = [f"custom:{v.slug}" for v in records]
        custom_voices = [
            {
                "slug": v.slug,
                "name": v.name,
                "source": v.source,
                "duration_s": v.duration_s,
                "elevenlabs": (
                    None
                    if v.elevenlabs is None
                    else {
                        "voice_id": v.elevenlabs.voice_id,
                        "ref_sha256": v.elevenlabs.ref_sha256,
                        "stale": v.elevenlabs.ref_sha256 != v.sha256,
                    }
                ),
            }
            for v in records
        ]
        providers = {spec.id: _provider_entry(spec, env, tools_cache, custom_voice_ids) for spec in PROVIDERS}
        return json_response(
            200,
            {
                "providers": providers,
                "custom_voices": custom_voices,
                "aligner_checking": aligner_checking(tools_cache),
                "local_http_aligner_checking": local_http_aligner_checking(tools_cache),
            },
        )

    return {"/api/catalog": {"GET": handle}}
