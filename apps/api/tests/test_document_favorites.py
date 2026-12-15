"""Personal favorites in the library: per user, read access required, filterable."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from test_documents import ORIGIN, metadata, sign_in, upload

from yeonieum.main import create_app


@pytest.fixture
def library(tmp_path):
    clock = [datetime(datetime.now(timezone.utc).year, 6, 1, tzinfo=timezone.utc)]
    app = create_app(tmp_path / "favorites.sqlite3", lambda: clock[0])
    with TestClient(app, headers=ORIGIN) as client:
        sign_in(client)
        yield client, None, clock, app


def listing(client, **params):
    response = client.get("/api/documents", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def star(client, ident, value=True):
    return client.post(f"/api/documents/{ident}/favorite", json={"favorite": value})


def test_favorites_are_personal_and_filter_the_list(library):
    client, _, _, _ = library
    first = upload(client, b"first", metadata=metadata(title="가상 첫 자료"))
    second = upload(client, b"second", metadata=metadata(title="가상 둘째 자료"))

    assert star(client, first).status_code == 200
    assert star(client, first).status_code == 200  # idempotent
    items = {row["id"]: row["is_favorite"] for row in listing(client)["items"]}
    assert items == {first: True, second: False}
    favorites = listing(client, favorite="true")
    assert [row["id"] for row in favorites["items"]] == [first] and favorites["total"] == 1

    # Another reader of the same unit has their own, empty set of stars.
    sign_in(client, "student-head")
    if listing(client)["total"]:
        assert all(not row["is_favorite"] for row in listing(client)["items"])
    assert listing(client, favorite="true")["total"] == 0

    sign_in(client)
    assert star(client, first, False).status_code == 200
    assert listing(client, favorite="true")["total"] == 0
    assert client.get(f"/api/documents/{second}").json()["is_favorite"] is False


def test_starring_requires_current_read_access_and_strict_input(library):
    client, _, _, _ = library
    private = upload(client, b"private", metadata=metadata(audience="private", title="가상 개인 메모"))
    sign_in(client, "student-other")
    assert star(client, private).status_code == 404
    sign_in(client)
    assert client.post(f"/api/documents/{private}/favorite", json={"favorite": "yes"}).status_code == 422
    assert star(client, private).status_code == 200
    # A trashed item drops out of the favorites view, and stars cannot be added to it.
    revision = client.get(f"/api/documents/{private}").json()["revision"]
    assert (
        client.post(f"/api/documents/{private}/trash", json={"expected_revision": revision}).status_code
        == 200
    )
    assert listing(client, favorite="true")["total"] == 0
    assert star(client, private).status_code == 404
