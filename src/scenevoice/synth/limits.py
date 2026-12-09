MAX_TEXT_BYTES = 8000
MAX_SCENES = 999
# Per-scene body caps in code points. Piper has no library limit: 5000 is a policy cap on time and memory
# (Piper probe 2026-11-27: a 5000-character scene took 7-46 s and under 520 MB). Local HF/HTTP models use 2500 by owner
# ruling (peak OS footprint 14.7 GB at 2500 characters vs 17.5 GB at 5000 on a 16 GB Mac).
CHAR_LIMITS = {
    "eleven_flash_v2_5": 40000,
    "eleven_v4": 10000,
    "piper": 5000,
    "hf-tts": 2500,
    "local-http": 2500,
}
