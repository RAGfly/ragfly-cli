"""Answers that outlive the request, the answering guide, public URL ingestion and collections from a search."""
import json

import httpx
import pytest
from click.testing import CliRunner

from ragfly_cli import cli
from ragfly_cli.cli import app

PENDING = {"conversation_id": 7, "status": "IN_PROGRESS", "answer": None}
DONE = {"conversation_id": 7, "status": "COMPLETED", "answer": "Article 59."}


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.setenv("RAGFLY_API_KEY", "rf_test")
    monkeypatch.delenv("RAGFLY_TOKEN", raising=False)
    monkeypatch.setattr("ragfly_cli.config.get_config", lambda: type("C", (), {"codigo_grupo": ""})())

    class Wire:
        replies: list = []
        calls: list = []
        now = 0.0

    Wire.replies, Wire.calls, Wire.now = [], [], 0.0

    def fake_request(method, url, **kwargs):
        Wire.calls.append({"method": method, "url": url, **kwargs})
        reply = Wire.replies.pop(0) if len(Wire.replies) > 1 else Wire.replies[0]
        if isinstance(reply, Exception):
            raise reply
        status, payload = reply if isinstance(reply, tuple) else (200, reply)
        return httpx.Response(status, json=payload, request=httpx.Request(method, url))

    def sleep(seconds):
        Wire.now += seconds

    monkeypatch.setattr(httpx, "request", fake_request)
    monkeypatch.setattr(cli.time, "sleep", sleep)
    monkeypatch.setattr(cli.time, "monotonic", lambda: Wire.now)
    return Wire


def run(*args):
    return CliRunner().invoke(app, list(args))


def test_ask_waits_for_an_answer_that_is_still_being_generated(wire):
    wire.replies = [PENDING, PENDING, DONE]
    result = run("cloud", "chat", "ask", "which article?")
    assert result.exit_code == 0, result.output
    assert "Article 59." in result.stdout and "Still being generated" not in result.stdout
    assert [c["method"] for c in wire.calls] == ["POST", "GET", "GET"]
    assert wire.calls[1]["url"].endswith("/v1/conversations/7/answer")


def test_ask_json_prints_only_the_final_answer(wire):
    wire.replies = [PENDING, DONE]
    result = run("cloud", "chat", "ask", "q", "-o", "json")
    assert result.exit_code == 0 and json.loads(result.stdout) == DONE


def test_a_dropped_read_is_tried_again_and_a_refused_one_is_not(wire):
    wire.replies = [PENDING, httpx.ConnectError("down"), (502, {"message": "bad gateway"}), DONE]
    assert run("cloud", "chat", "ask", "q").exit_code == 0
    wire.replies, wire.calls[:] = [PENDING, (404, {"message": "gone"})], []
    assert run("cloud", "chat", "ask", "q").exit_code == 1
    assert len(wire.calls) == 2


def test_an_answer_that_does_not_arrive_in_time_says_how_to_read_it(wire):
    wire.replies = [PENDING]
    result = run("cloud", "chat", "ask", "q", "--wait", "10")
    assert result.exit_code == 2 and wire.now == 10
    assert result.stdout == "" and "ragfly cloud chat answer 7" in result.stderr


def test_wait_zero_returns_at_once_without_error(wire):
    wire.replies = [PENDING]
    result = run("cloud", "chat", "ask", "q", "--wait", "0", "-o", "json")
    assert result.exit_code == 0 and json.loads(result.stdout) == PENDING and len(wire.calls) == 1


@pytest.mark.parametrize("status, code", [("FAILED", 2), ("NO_QUESTION", 1)])
def test_answer_reports_failures_with_an_exit_code(wire, status, code):
    wire.replies = [{"conversation_id": 7, "status": status, "answer": None}]
    result = run("cloud", "chat", "answer", "7")
    assert result.exit_code == code and result.stdout == "" and "#7" in result.stderr


def test_a_server_without_status_still_prints_the_answer(wire):
    wire.replies = [{"answer": "A", "conversation_id": 1}]
    result = run("cloud", "chat", "ask", "q")
    assert result.exit_code == 0 and result.stdout.startswith("A\n") and len(wire.calls) == 1


def test_answering_guide_prints_the_guide_of_the_corpus(wire):
    wire.replies = [{"application": "REGfly", "guide": "Cite [the source].", "answer_check": "Check."}]
    result = run("cloud", "answering-guide", "--module", "regulation", "--country", "cl", "--workspace", "W")
    assert result.exit_code == 0 and result.stdout == "Cite [the source].\n"
    assert wire.calls[0]["params"] == {"module": "regulation", "country": "CL", "workspace_code": "W"}
    run("cloud", "answering-guide")
    assert wire.calls[1]["params"] is None
    run("cloud", "answering-guide", "--module", "private", "--workspace", "E1")
    assert wire.calls[2]["params"] == {"module": "private", "workspace_code": "E1"}
    assert run("cloud", "answering-guide", "--module", "regulation").exit_code != 0


def test_ingest_sends_a_key_and_shows_the_one_it_made_up(wire):
    reply = {"process_code": "P-1", "status": "PENDING", "document_code": None}
    wire.replies = [(202, reply)]
    result = run("cloud", "document", "ingest", "https://example.com/a.pdf", "-o", "json")
    assert result.exit_code == 0 and json.loads(result.stdout) == reply
    body = wire.calls[0]["json"]
    assert wire.calls[0]["url"].endswith("/v1/documents/public-url")
    assert body["url"] == "https://example.com/a.pdf" and body["idempotency_key"] in result.stderr
    run("cloud", "document", "ingest", "https://example.com/a.pdf", "--idempotency-key", "k1", "--workspace", "E1")
    assert wire.calls[1]["json"] == {"url": "https://example.com/a.pdf", "idempotency_key": "k1", "workspace_code": "E1"}


def test_ingest_status_fails_when_the_ingestion_failed(wire):
    wire.replies = [{"process_code": "P-1", "status": "ERROR", "error": "ROBOTS_DISALLOWED"}]
    result = run("cloud", "document", "ingest-status", "P-1")
    assert result.exit_code == 2 and "ROBOTS_DISALLOWED" in result.stdout
    assert wire.calls[0]["url"].endswith("/v1/documents/public-url/P-1")


def test_collection_from_search(wire):
    wire.replies = [{"created": True, "candidates": 3, "collection": {"collection_id": 9, "name": "N"}}]
    result = run("cloud", "collection", "from-search", "lease", "contracts", "--name", "N", "--max-documents", "20",
                 "--location", "L1", "--filter", '{"document_types": ["T1"]}')
    assert result.exit_code == 0 and "9" in result.stdout
    assert wire.calls[0]["url"].endswith("/v1/collections/from-search")
    assert wire.calls[0]["json"] == {"query": "lease contracts", "name": "N", "max_documents": 20,
                                     "collection_type": "SAVED", "location_code": "L1",
                                     "filter": {"document_types": ["T1"]}}
    wire.replies = [{"created": False, "candidates": 0, "collection": None}]
    assert "no collection was created" in run("cloud", "collection", "from-search", "x").stdout


def test_search_table_says_which_texts_are_not_in_force(wire):
    wire.replies = [{"documents": [{"code": "1", "name": "Act", "validity": {"status": "VALID"}},
                                   {"code": "2", "name": "Act 2017", "validity": {"status": "NOT_VALID"}}]}]
    assert "NOT_VALID" in run("cloud", "search", "x").stdout
    wire.replies = [{"documents": [{"code": "1", "name": "Mine"}]}]
    assert "Validity" not in run("cloud", "search", "x").stdout


def test_searches_wait_longer_than_the_server(wire):
    wire.replies = [{"documents": []}]
    run("cloud", "search", "x")
    run("cloud", "collection", "from-search", "x")
    assert [c["timeout"] for c in wire.calls] == [190, 190]


def test_answering_guide_of_information(wire):
    wire.replies = [{"application": "INFOfly", "guide": "Name the university.", "answer_check": "Check."}]
    result = run("cloud", "answering-guide", "--module", "information", "--corpus", "UNIV", "--workspace", "UDD")
    assert result.exit_code == 0, result.output
    assert wire.calls[0]["params"] == {"module": "information", "corpus": "UNIV", "workspace_code": "UDD"}
