"""Unit tests for to_curl(). No server needed: requests can prepare a request offline."""

import json
import shlex

import pytest
import requests

from tests.support.curl import to_curl


def prepare(method: str, url: str, **kwargs: object) -> requests.PreparedRequest:
    return requests.Session().prepare_request(requests.Request(method, url, **kwargs))


def argv(command: str) -> list[str]:
    """Split the command the way a shell would, with $TOKEN left unexpanded."""
    return shlex.split(command.replace("\\\n", " "))


def test_simple_get_has_no_method_flag_and_no_default_headers() -> None:
    command = to_curl(prepare("GET", "http://localhost:8000/contacts?limit=2"))

    assert command == "curl -i 'http://localhost:8000/contacts?limit=2'"


def test_bearer_token_is_redacted_to_a_shell_variable() -> None:
    command = to_curl(prepare("GET", "http://x/contacts", headers={"Authorization": "Bearer alice-token"}))

    assert "alice-token" not in command
    assert '-H "Authorization: Bearer $TOKEN"' in command


def test_other_authorization_schemes_are_redacted_too() -> None:
    command = to_curl(prepare("GET", "http://x/", headers={"Authorization": "Basic YWxpY2U6c2VjcmV0"}))

    assert "YWxpY2U6c2VjcmV0" not in command
    assert '-H "Authorization: $TOKEN"' in command


def test_custom_variable_name() -> None:
    command = to_curl(prepare("GET", "http://x/", headers={"Authorization": "Bearer t"}), token_variable="GH_TOKEN")

    assert "$GH_TOKEN" in command


def test_post_with_json_body_round_trips_through_the_shell() -> None:
    body = {"name": "O'Brien", "email": "ob@example.com"}  # a single quote is the classic quoting bug
    command = to_curl(prepare("POST", "http://x/contacts", json=body, headers={"Idempotency-Key": "k 1"}))

    args = argv(command)
    assert args[:4] == ["curl", "-i", "-X", "POST"]
    assert "Idempotency-Key: k 1" in args
    assert "Content-Type: application/json" in args
    assert json.loads(args[args.index("--data-raw") + 1]) == body


def test_one_option_per_line() -> None:
    command = to_curl(prepare("DELETE", "http://x/contacts/c_1", headers={"Authorization": "Bearer t"}))

    assert command.splitlines() == [
        "curl -i -X DELETE http://x/contacts/c_1 \\",
        '  -H "Authorization: Bearer $TOKEN"',
    ]


@pytest.mark.parametrize("url", ["http://x/a b", "http://x/$(rm -rf ~)", "http://x/?q=a&b=c"])
def test_urls_are_shell_safe(url: str) -> None:
    command = to_curl(prepare("GET", url))

    assert argv(command)[-1] == prepare("GET", url).url
