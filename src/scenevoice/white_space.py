import re

# Unicode White_Space exactly. Not \s and not str.split(): both also accept
# U+001C-001F, which are not White_Space.
WHITE_SPACE_CHARS = (
    "\u0009-\u000d \u0085\u00a0\u1680\u2000-\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
WHITE_SPACE_RUN = re.compile(f"[{WHITE_SPACE_CHARS}]+")
