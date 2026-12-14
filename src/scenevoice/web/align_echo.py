from .listen_scenes import listen_scenes
from .project_facts import ProjectFacts
from .script_revision import script_revision


def align_echo(facts: ProjectFacts, data: bytes, aligner: str | None = None) -> dict[str, object]:
    """What the server counts for an align start (J1): the scenes it would send to transcription (0 for a free run) and the script revision.

    The local aligners (`local` and `local-http`) never call a hosted provider, so they always echo 0 whatever the
    record says; `openrouter` is the record-driven estimate, local-voice scenes included. With no aligner named the
    same estimate is a deliberate upper bound: the CLI would keep local voices local and stop on a mismatched
    ElevenLabs scene, but the web always names the aligner (paid call without confirm).
    """
    scenes = 0 if aligner in ("local", "local-http") else listen_scenes(facts.scenes, facts.record, facts.audio.hashes)
    return {"scenes": scenes, "revision": script_revision(data)}
