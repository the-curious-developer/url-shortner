"""End-to-end tests. They run against a temporary Docker stack, never your real data."""

import os
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker", "compose", "-p", "url-shortener-test",
    "-f", "compose.yaml", "-f", "backend/tests/compose.yaml",
]
ENV = {
    **os.environ,
    "LOG_LEVEL": "INFO",
    "JWT_SECRET": "test-secret-test-secret-test-secret",
    "MYSQL_DATABASE": "url_shortener_test",
    "MYSQL_USER": "test",
    "MYSQL_PASSWORD": "test",
    "MYSQL_ROOT_PASSWORD": "test",
    "RABBITMQ_DEFAULT_USER": "test",
    "RABBITMQ_DEFAULT_PASS": "test",
}
PASSWORD = "password1234"


def compose(*args: str) -> str:
    result = subprocess.run([*COMPOSE, *args], cwd=ROOT, env=ENV, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def query(sql: str) -> list[str]:
    command = f'MYSQL_PWD=test mysql -N -utest url_shortener_test -e "{sql}"'
    return compose("exec", "-T", "mysql", "sh", "-c", command).splitlines()


@pytest.fixture(scope="session")
def client():
    compose("down", "-v", "-t", "3")
    try:
        compose("up", "--build", "-d", "--wait")
        address = compose("port", "api", "8000").strip()
        with httpx.Client(base_url=f"http://{address}", timeout=15) as http:
            yield http
    finally:
        compose("down", "-v", "-t", "3")


def sign_up(client) -> str:
    email = f"{uuid.uuid4().hex}@example.com"
    response = client.post("/api/v1/user", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201
    return email


def log_in(client, email: str, password: str = PASSWORD) -> httpx.Response:
    return client.post("/api/v1/auth/login", data={"username": email, "password": password})


def new_user(client) -> dict:
    """Create a user and return the headers that authenticate them."""
    token = log_in(client, sign_up(client)).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def owner(client) -> dict:
    return new_user(client)


def shorten(client, headers: dict, url: str = "https://example.com/page") -> str:
    response = client.post("/api/v1/url", json={"long_url": url}, headers=headers)
    assert response.status_code == 201
    return response.json()["short_url"].rsplit("/", 1)[1]


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_duplicate_email_is_rejected(client):
    email = sign_up(client)
    response = client.post("/api/v1/user", json={"email": email, "password": PASSWORD})
    assert response.status_code == 409


def test_login_checks_the_password(client):
    email = sign_up(client)
    assert log_in(client, email).status_code == 200
    assert log_in(client, email, "wrong-password").status_code == 400


def test_creating_a_link_requires_login(client):
    response = client.post("/api/v1/url", json={"long_url": "https://example.com"})
    assert response.status_code == 401


def test_invalid_url_is_rejected(client, owner):
    response = client.post("/api/v1/url", json={"long_url": "not a url"}, headers=owner)
    assert response.status_code == 422


def test_short_link_redirects(client, owner):
    code = shorten(client, owner, "https://example.com/hello")
    assert len(code) == 7
    response = client.get(f"/{code}")
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/hello"


def test_codes_that_differ_only_by_case_are_separate_links(client, owner):
    # 62 consecutive IDs always include codes such as 100000a and 100000A.
    links = {}
    for number in range(62):
        url = f"https://example.com/{number}"
        links[shorten(client, owner, url)] = url
    assert len(links) == 62
    assert len({code.lower() for code in links}) < 62
    for code, url in links.items():
        assert client.get(f"/{code}").headers["location"] == url


def test_updated_link_redirects_to_the_new_url(client, owner):
    code = shorten(client, owner)
    client.get(f"/{code}")  # Cache the old destination first.
    response = client.patch(
        f"/api/v1/url/{code}", json={"long_url": "https://example.com/new"}, headers=owner
    )
    assert response.status_code == 200
    assert client.get(f"/{code}").headers["location"] == "https://example.com/new"


def test_deleted_link_returns_404(client, owner):
    code = shorten(client, owner)
    client.get(f"/{code}")  # Cache the link first.
    assert client.delete(f"/api/v1/url/{code}", headers=owner).status_code == 204
    assert client.get(f"/{code}").status_code == 404


def test_other_users_cannot_change_a_link(client, owner):
    code = shorten(client, owner, "https://example.com/mine")
    stranger = new_user(client)
    path = f"/api/v1/url/{code}"
    update = client.patch(path, json={"long_url": "https://example.com/theirs"}, headers=stranger)
    assert update.status_code == 404
    assert client.delete(path, headers=stranger).status_code == 404
    assert client.get(f"/{code}").headers["location"] == "https://example.com/mine"


def test_clicks_are_saved(client, owner):
    code = shorten(client, owner)
    headers = {"Referer": "https://news.example/", "X-Country-Code": "in"}
    for _ in range(3):
        assert client.get(f"/{code}", headers=headers).status_code == 302

    # The worker saves a batch after 100 clicks or 10 seconds.
    sql = f"SELECT country, referrer FROM click_analytics WHERE short_code = '{code}'"
    deadline = time.monotonic() + 40
    while len(rows := query(sql)) < 3 and time.monotonic() < deadline:
        time.sleep(1)
    assert rows == ["IN\thttps://news.example/"] * 3


def create(client, headers: dict, **fields) -> httpx.Response:
    body = {"long_url": "https://example.com/custom", **fields}
    return client.post("/api/v1/url", json=body, headers=headers)


def later(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def test_custom_alias(client, owner):
    alias = f"my-{uuid.uuid4().hex[:8]}"
    response = create(client, owner, alias=alias)
    assert response.status_code == 201
    assert response.json()["short_url"].endswith(f"/{alias}")
    assert client.get(f"/{alias}").headers["location"] == "https://example.com/custom"
    assert create(client, new_user(client), alias=alias).status_code == 409
    # A deleted alias is never reused.
    assert client.delete(f"/api/v1/url/{alias}", headers=owner).status_code == 204
    assert create(client, owner, alias=alias).status_code == 409


def test_longest_alias_can_be_clicked(client, owner):
    alias = f"{uuid.uuid4().hex[:28]}-x"
    assert create(client, owner, alias=alias).status_code == 201
    assert client.get(f"/{alias}").status_code == 302
    sql = f"SELECT short_code FROM click_analytics WHERE short_code = '{alias}'"
    deadline = time.monotonic() + 40
    while not (rows := query(sql)) and time.monotonic() < deadline:
        time.sleep(1)
    assert rows == [alias]


@pytest.mark.parametrize(
    "alias", ["", "abc", "a" * 29 + "-b", "abc1234", "has space", "no/slash", "docs", "Health"]
)
def test_invalid_alias_is_rejected(client, owner, alias):
    assert create(client, owner, alias=alias).status_code == 422


@pytest.mark.parametrize("expires_at", ["2000-01-01T00:00:00Z", "2099-01-01T00:00:00", "soon"])
def test_invalid_expiry_is_rejected(client, owner, expires_at):
    assert create(client, owner, expires_at=expires_at).status_code == 422


def test_link_stops_working_when_it_expires(client, owner):
    response = create(client, owner, expires_at=later(3))
    assert response.status_code == 201
    code = response.json()["short_url"].rsplit("/", 1)[1]
    assert client.get(f"/{code}").status_code == 302  # Now cached.
    time.sleep(4)
    assert client.get(f"/{code}").status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "ftp://example.com",
        "example.com",
        "https://",
        "https:///path",
        "https://:443/path",
        "https://example.com:abc",
        "https://[bad",
        "https://exa mple.com",
        "https://example.com/\n",
        "https://example.com/" + "a" * 2029,
    ],
)
def test_unsafe_or_broken_url_is_rejected(client, owner, url):
    assert create(client, owner, long_url=url).status_code == 422
    code = shorten(client, owner)
    response = client.patch(f"/api/v1/url/{code}", json={"long_url": url}, headers=owner)
    assert response.status_code == 422


def test_url_of_exactly_2048_characters_is_accepted(client, owner):
    url = "https://example.com/" + "a" * 2028
    assert len(url) == 2048
    code = shorten(client, owner, url)
    assert client.get(f"/{code}").headers["location"] == url


def clicks(client, code: str, headers: dict) -> httpx.Response:
    return client.get(f"/api/v1/url/{code}/clicks", headers=headers)


def test_owner_sees_the_click_count(client, owner):
    code = shorten(client, owner)
    assert clicks(client, code, owner).json() == {"short_code": code, "clicks": 0}
    for _ in range(3):
        client.get(f"/{code}")
    deadline = time.monotonic() + 40
    while clicks(client, code, owner).json()["clicks"] < 3 and time.monotonic() < deadline:
        time.sleep(1)
    assert clicks(client, code, owner).json()["clicks"] == 3
    # A deleted link keeps its count.
    assert client.delete(f"/api/v1/url/{code}", headers=owner).status_code == 204
    assert clicks(client, code, owner).json()["clicks"] == 3


def test_only_the_owner_sees_the_click_count(client, owner):
    code = shorten(client, owner)
    assert clicks(client, code, {}).status_code == 401
    assert clicks(client, code, new_user(client)).status_code == 404
    assert clicks(client, "nosuchlink", owner).status_code == 404


def test_links_are_listed_ten_per_page_newest_first(client):
    headers = new_user(client)
    codes = [shorten(client, headers) for _ in range(12)]
    first = client.get("/api/v1/url", headers=headers).json()
    second = client.get("/api/v1/url?page=2", headers=headers).json()
    assert (first["total"], first["page_size"], second["page"]) == (12, 10, 2)
    listed = [link["short_code"] for link in first["items"] + second["items"]]
    assert len(first["items"]) == 10 and listed == codes[::-1]
    assert client.get("/api/v1/url?page=3", headers=headers).json()["items"] == []


def test_list_keeps_deleted_links_and_their_clicks_when_asked(client):
    headers = new_user(client)
    code = shorten(client, headers)
    client.get(f"/{code}")
    deadline = time.monotonic() + 40
    while clicks(client, code, headers).json()["clicks"] < 1 and time.monotonic() < deadline:
        time.sleep(1)
    assert client.delete(f"/api/v1/url/{code}", headers=headers).status_code == 204
    assert client.get("/api/v1/url", headers=headers).json()["total"] == 0
    page = client.get("/api/v1/url?include_deleted=true", headers=headers).json()
    assert (page["total"], page["total_clicks"]) == (1, 1)
    assert page["items"][0]["is_deleted"] is True and page["items"][0]["clicks"] == 1


def test_list_shows_only_your_own_links(client, owner):
    shorten(client, owner)
    assert client.get("/api/v1/url").status_code == 401
    assert client.get("/api/v1/url", headers=new_user(client)).json()["total"] == 0
    assert client.get("/api/v1/url?page=0", headers=owner).status_code == 422


def test_owner_sees_the_details_of_each_click(client):
    headers = new_user(client)
    code = shorten(client, headers)
    path = f"/api/v1/url/{code}/clicks?page=1"
    assert client.get(path, headers=headers).json() == {
        "short_code": code, "clicks": 0, "page": 1, "page_size": 10, "items": [],
        "time_zone": "UTC",
    }
    client.get(f"/{code}", headers={"referer": "https://news.example/", "x-country-code": "in"})
    deadline = time.monotonic() + 40
    while clicks(client, code, headers).json()["clicks"] < 1 and time.monotonic() < deadline:
        time.sleep(1)
    click = client.get(path, headers=headers).json()["items"][0]
    assert (click["country"], click["referrer"]) == ("IN", "https://news.example/")
    assert click["clicked_at"].endswith("Z")
    assert client.get(path).status_code == 401
    assert client.get(path, headers=new_user(client)).status_code == 404
