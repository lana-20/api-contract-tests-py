"""A real-world contract check: do live GitHub REST API responses match the OpenAPI
description GitHub publishes (github/rest-api-description)?

This is the same check as for our own API, pointed at a provider we don't control.
It runs unauthenticated and makes three requests (one of them, /rate_limit, does not
count against the limit), well inside GitHub's 60 requests/hour for anonymous clients.
It is skipped, not failed, when the network or the rate limit gets in the way:
those say nothing about the contract.

Run it with:  uv run pytest -m live
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import requests

from tests.support.client import ApiClient
from tests.support.openapi_contract import OpenApiContract

pytestmark = pytest.mark.live

# Pinned to a commit, so the expected contract only changes when we decide to update it.
SPEC_COMMIT = "d560905bbf50d79e40d6a006ce2e5834cfd86a31"
# descriptions-next holds the OpenAPI 3.1 version; the file name is the REST API version.
API_VERSION = "2022-11-28"
SPEC_URL = (
    "https://raw.githubusercontent.com/github/rest-api-description/"
    f"{SPEC_COMMIT}/descriptions-next/api.github.com/api.github.com.{API_VERSION}.json"
)
CACHE = Path(__file__).resolve().parents[2] / ".cache" / f"github-openapi-{SPEC_COMMIT[:12]}.json"


@pytest.fixture(scope="module")
def github_contract() -> OpenApiContract:
    """GitHub's published spec (~14 MB), downloaded once and cached on disk (and in CI)."""
    if not CACHE.exists():
        try:
            response = requests.get(SPEC_URL, timeout=60)
            response.raise_for_status()
        except requests.RequestException as error:
            pytest.skip(f"could not download GitHub's OpenAPI description: {error}")
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_bytes(response.content)
    return OpenApiContract(json.loads(CACHE.read_text()))


@pytest.fixture
def github(make_client: Callable[..., Any]) -> ApiClient:
    client: ApiClient = make_client("https://api.github.com", cls=ApiClient)
    client.session.headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION})
    return client


def get_or_skip(client: ApiClient, path: str) -> requests.Response:
    try:
        response = client.request("GET", path)
    except requests.RequestException as error:
        pytest.skip(f"network problem calling GitHub: {error}")
    if response.status_code in (403, 429) and response.headers.get("X-RateLimit-Remaining") == "0":
        pytest.skip("GitHub's anonymous rate limit is used up for this IP (common on shared CI runners)")
    return response


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("/rate_limit", id="rate limit"),  # free: does not count against the limit
        pytest.param("/users/octocat", id="public user"),
        pytest.param("/repos/octocat/Hello-World", id="public repository"),
    ],
)
def test_live_response_matches_githubs_published_spec(
    github: ApiClient, github_contract: OpenApiContract, path: str
) -> None:
    response = get_or_skip(github, path)

    assert response.status_code == 200
    github_contract.assert_conforms(response)
