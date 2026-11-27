"""Turn a sent request into a curl command anyone can paste into a terminal.

Attached to every failing API test (see tests/conftest.py), so a bug report
carries a one-paste reproduction. Secrets are replaced with shell variables,
e.g. ``-H "Authorization: Bearer $TOKEN"``, so the output is safe to share.
"""

import shlex

from requests import PreparedRequest

# Headers requests adds on its own. They add noise and curl sets its own equivalents.
_DEFAULT_HEADERS = {"user-agent", "accept-encoding", "connection", "content-length"}


def to_curl(request: PreparedRequest, *, token_variable: str = "TOKEN") -> str:
    """Return a multi-line curl command equivalent to ``request``."""
    # -i shows the status line and headers, which is what a bug report needs.
    method = f" -X {request.method}" if request.method and request.method != "GET" else ""
    lines = [f"curl -i{method} {shlex.quote(request.url or '')}"]

    for name, value in request.headers.items():
        lower = name.lower()
        if lower in _DEFAULT_HEADERS or (lower == "accept" and value == "*/*"):
            continue
        if lower == "authorization":
            # Double quotes so the shell expands $TOKEN; the real token never leaves the test.
            scheme = "Bearer " if value.lower().startswith("bearer ") else ""
            lines.append(f'-H "{name}: {scheme}${token_variable}"')
        else:
            lines.append(f"-H {shlex.quote(f'{name}: {value}')}")

    if request.body:
        body = request.body.decode() if isinstance(request.body, bytes) else str(request.body)
        lines.append(f"--data-raw {shlex.quote(body)}")

    # One option per line reads better in a bug report than one long line.
    return " \\\n  ".join(lines)
