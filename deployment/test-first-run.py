"""Exercise the setup wizard against an empty, disposable local installation."""

import json
import secrets
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:3000"


def wizard(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(BASE + "/api/install/" + path, data=data,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        assert response.headers.get_content_type() == "application/json"
        return json.load(response)


def main():
    with urlopen(BASE + "/install", timeout=10) as response:
        assert b'id="q-app"' in response.read()
    assert wizard("status")["installed"] is False
    account = {
        "first_name": "Install", "last_name": "Test",
        "email": "setup@example.org", "site_name": "Launch test",
        "password": secrets.token_hex(18) + "Aa1!",
    }
    assert wizard("setup", account)["success"] is True
    status = wizard("status")
    assert status["installed"] and status["has_users"]
    assert status["site_name"] == account["site_name"]
    try:
        wizard("setup", account)
    except HTTPError as exc:
        if exc.code != 403:
            raise
    else:
        raise AssertionError("The initial setup endpoint must close after creating an admin")
    print("SPA, API routing, initial setup and repeat-setup protection passed")


if __name__ == "__main__":
    main()
