"""`ragfly login` on an account with two-step verification stores the verified session, never the first-step token."""
import httpx
import pytest
from click.testing import CliRunner

from ragfly_cli import cloud_commands
from ragfly_cli.cli import app


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr("ragfly_cli.config.get_config", lambda: type("C", (), {"codigo_grupo": ""})())

    class Server:
        good_code = "123456"
        mfa = True
        session = (200, {"active_group": "G1", "active_workspace": "W1"}, {})
        calls: list = []
        stored: list = []

    Server.calls, Server.stored = [], []

    def reply(method, url, status, payload, headers=None):
        return httpx.Response(status, json=payload, headers=headers or {}, request=httpx.Request(method, url))

    def post(url, **kwargs):
        return reply("POST", url, 200, {"access_token": "first", "expires_in": 3600, "mfa_required": Server.mfa,
                                        "factor_id": "F" if Server.mfa else None})

    def request(method, url, **kwargs):
        Server.calls.append((url.rsplit("/", 1)[1], kwargs["headers"]["Authorization"], kwargs.get("json")))
        if url.endswith("/auth/mfa/challenge"):
            return reply(method, url, 200, {"factor_id": "F", "challenge_id": "C"})
        if url.endswith("/auth/mfa/verify"):
            if kwargs["json"]["code"] != Server.good_code:
                return reply(method, url, 401, {"detail": "invalid code"})
            return reply(method, url, 200, {"access_token": "verified", "refresh_token": "r", "expires_in": 3600})
        return reply(method, url, *Server.session)

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "request", request)
    monkeypatch.setattr(cloud_commands.keyring_store, "guardar", lambda token, email: Server.stored.append(token))
    return Server


def login(*args, input="pw\n"):
    return CliRunner().invoke(app, ["login", "--email", "a@b.c", "--password-stdin", *args], input=input)


def test_the_code_is_asked_for_and_the_verified_session_is_stored(server):
    result = login(input="pw\n123 456\n")
    assert result.exit_code == 0, result.output
    assert server.stored == ["verified"] and "Active group:      G1" in result.output
    assert server.calls[1] == ("verify", "Bearer first", {"factor_id": "F", "challenge_id": "C", "code": "123456"})
    assert server.calls[2][:2] == ("session", "Bearer verified")


def test_a_wrong_code_can_be_typed_again(server):
    assert login(input="pw\n000000\n123456\n").exit_code == 0
    assert server.stored == ["verified"]


def test_a_wrong_code_option_fails_and_stores_nothing(server):
    result = login("--code", "000000")
    assert result.exit_code == 1 and "not valid or has expired" in result.output and server.stored == []


def test_an_account_without_two_step_is_not_asked_for_a_code(server):
    server.mfa = False
    assert login().exit_code == 0
    assert server.stored == ["first"] and [c[0] for c in server.calls] == ["session"]


def test_an_administrator_without_two_step_is_told_what_to_do(server):
    server.mfa = False
    server.session = (403, {"code": "FORBIDDEN", "message": "no"}, {"X-MFA-Enrollment-Required": "1"})
    result = login()
    output = " ".join(result.output.split())  # the console wraps long lines
    assert "two-step verification" in output and "RAGFLY_API_KEY" in output
