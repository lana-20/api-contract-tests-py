"""Check a real HTTP response against an OpenAPI 3.1 document with ``jsonschema``.

Works for any 3.1 spec: our own (served at /openapi.json) and GitHub's published one.
"""

import re
from typing import Any
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from requests import Response

SPEC_URI = "urn:openapi"
METHODS = {"get", "put", "post", "patch", "delete", "head", "options"}


def _escape(segment: str) -> str:
    """JSON Pointer escaping (RFC 6901)."""
    return segment.replace("~", "~0").replace("/", "~1")


def _closest_branch(error: ValidationError) -> list[ValidationError]:
    """For anyOf/oneOf failures ("not valid under any of the given schemas"), return the
    errors of the branch that came closest (fewest errors). They name the actual field
    that is wrong, instead of printing the whole response body."""
    if not error.context:
        return [error]
    branches: dict[object, list[ValidationError]] = {}
    for sub in error.context:
        branches.setdefault(sub.schema_path[0], []).append(sub)
    return min(branches.values(), key=len)


class OpenApiContract:
    def __init__(self, spec: dict[str, Any]) -> None:
        if not str(spec.get("openapi", "")).startswith("3.1"):
            raise ValueError("Only OpenAPI 3.1 documents are supported (their schemas are JSON Schema 2020-12).")
        self.spec = spec
        # Register the whole document once, so schemas can $ref each other by JSON Pointer.
        resource = Resource.from_contents(spec, default_specification=DRAFT202012)
        self.registry: Registry[Any] = Registry().with_resource(SPEC_URI, resource)
        # Literal paths first, so /contacts wins over /{anything}.
        templates = sorted(spec["paths"], key=lambda t: (t.count("{"), t))
        self.paths = [(t, re.compile("^" + re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(t)) + "$")) for t in templates]

    def find_template(self, path: str) -> str | None:
        return next((template for template, pattern in self.paths if pattern.match(path)), None)

    def violations(self, response: Response) -> list[str]:
        """Human-readable problems; an empty list means the response conforms."""
        request = response.request
        method = (request.method or "").lower()
        path = urlsplit(request.url or "").path
        template = self.find_template(path)
        if template is None or method not in self.spec["paths"][template]:
            return [f"{method.upper()} {path} is not in the spec"]
        operation = self.spec["paths"][template][method]

        status = str(response.status_code)
        responses = operation["responses"]
        key = status if status in responses else f"{status[0]}XX" if f"{status[0]}XX" in responses else "default"
        documented = responses.get(key)
        if documented is None:
            return [f"status {status} is not documented for {method.upper()} {template} ({', '.join(responses)})"]

        problems = [
            f"required header {name} is missing"
            for name, header in documented.get("headers", {}).items()
            if header.get("required") and name not in response.headers  # requests headers are case-insensitive
        ]

        content = documented.get("content", {})
        if not content:
            if response.content:
                problems.append(f"expected no body for {status}")
            return problems

        media_type = response.headers.get("Content-Type", "").split(";")[0].strip()
        if media_type not in content:
            return [*problems, f'content-type "{media_type}" is not one of {", ".join(content)}']

        pointer = "/".join(
            _escape(s) for s in ["paths", template, method, "responses", key, "content", media_type, "schema"]
        )
        validator = Draft202012Validator(
            {"$ref": f"{SPEC_URI}#/{pointer}"}, registry=self.registry, format_checker=FormatChecker()
        )
        for error in validator.iter_errors(response.json()):
            for detail in _closest_branch(error):
                location = "/".join(str(p) for p in detail.absolute_path)
                message = detail.message if len(detail.message) <= 200 else detail.message[:200] + "..."
                problems.append(f"body/{location}: {message}")
        return problems

    def assert_conforms(self, response: Response) -> None:
        problems = self.violations(response)
        assert not problems, (
            f"{response.request.method} {response.url} -> {response.status_code} breaks the spec:\n  - "
            + "\n  - ".join(problems)
        )
