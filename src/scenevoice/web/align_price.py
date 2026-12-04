# The hosted aligner's price, recorded for the Review card's estimate (no live fetch, no network call).
ALIGN_PRICE_MODEL = "openai/whisper-large-v3-turbo"
# OpenRouter's catalog listed 0.00000333 for this model on 2026-12-01 without stating the unit. It is read here as US dollars per
# second of audio: an INFERRED reading of an undocumented unit, so the card words it as an estimate ("about"), never a quote.
ALIGN_PRICE_USD_PER_AUDIO_SECOND = 0.00000333
