_SECRET_HEADERS = frozenset({"xi-api-key", "x-goog-api-key", "authorization"})
_AUTH_PREFIXES = ("Bearer ", "Token ")


def secret_header_values(headers: dict[str, str]) -> list[str]:
    """Return the credential values carried by the known secret headers.

    An Authorization value also yields the bare token after its `Bearer ` or
    `Token ` prefix, because an error body echoes the token, not the prefix.
    """
    values: list[str] = []
    for name, value in headers.items():
        if name.lower() not in _SECRET_HEADERS:
            continue
        values.append(value)
        for prefix in _AUTH_PREFIXES:
            if value.startswith(prefix):
                values.append(value[len(prefix) :])
                break
    return values
