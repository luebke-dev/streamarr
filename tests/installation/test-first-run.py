"""Exercise the setup wizard against an empty, disposable local installation."""

import argparse
import json
import os
import secrets
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:" + str(int(os.getenv("FRONTEND_PORT", "3000")))


def request_api(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if path == "install/setup" and os.getenv("STREAMARR_TEST_SETUP_KEY"):
        headers["X-Streamarr-Setup-Key"] = os.environ["STREAMARR_TEST_SETUP_KEY"]
    request = Request(BASE + "/api/" + path, data=data, headers=headers)
    with urlopen(request, timeout=30) as response:
        assert response.headers.get_content_type() == "application/json"
        return json.load(response)


def wizard(path, payload=None):
    return request_api("install/" + path, payload)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    with urlopen(BASE + "/install", timeout=10) as response:
        assert b'q-app' in response.read()
    account = {
        "first_name": "Install", "last_name": "Test",
        "email": "setup@example.org", "site_name": "Launch test",
        "password": os.getenv("TEST_PASSWORD") or secrets.token_hex(18) + "Aa1!",
    }
    if not args.verify:
        assert wizard("status")["installed"] is False
        assert wizard("setup", account)["success"] is True
    login = request_api("auth/local/login", {
        "email": account["email"], "password": account["password"],
    })
    assert login["access_token"]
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
