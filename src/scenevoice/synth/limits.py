MAX_TEXT_BYTES = 8000
MAX_SCENES = 999
SPEAK_MAX_CHARS = 1000
OPENROUTER_DEFAULT_CHAR_LIMIT = 10000
# Per-scene body caps in code points. Local starter and Local HTTP models use 2500 by owner ruling.
CHAR_LIMITS = {
    "deepgram-aura-2": 2000,
    "deepgram-flux": 2000,
    "eleven_flash_v2_5": 40000,
    "eleven_v4": 10000,
    "local-kokoro": 2500,
    "local-kitten": 2500,
    "local-piper": 2500,
    "local-pocket": 2500,
    "local-custom": 2500,
    "local-http": 2500,
}
