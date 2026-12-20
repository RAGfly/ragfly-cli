"""The CLI exposes the same /v1 operations as the SDKs and MCP: ask mode, filtered search, catalogs, collections, areas and locations."""
import json

import httpx
import pytest
from click.testing import CliRunner

from ragfly_cli.cli import app


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.setenv("RAGFLY_API_KEY", "rf_test")
    monkeypatch.delenv("RAGFLY_TOKEN", raising=False)
    monkeypatch.setattr("ragfly_cli.config.get_config", lambda: type("C", (), {"codigo_grupo": ""})())

    class Wire:
        reply = httpx.Response(200, json={})
        calls: list = []

    def fake_request(method, url, **kwargs):
        Wire.calls.append({"method": method, "url": url, **kwargs})
        response = Wire.reply
        response.request = httpx.Request(method, url)
        return response

    monkeypatch.setattr(httpx, "request", fake_request)
    Wire.calls = []
    return Wire


def run(*args):
    return CliRunner().invoke(app, list(args))


def test_ask_sends_mode_only_when_given(wire):
    wire.reply = httpx.Response(200, json={"answer": "A", "conversation_id": 1})
    assert run("cloud", "chat", "ask", "how do I release the workspace?", "--mode", "help").exit_code == 0
    assert wire.calls[0]["json"] == {"question": "how do I release the workspace?", "function_code": "CHAT-USER", "mode": "help"}
    assert run("cloud", "chat", "ask", "hello").exit_code == 0
    assert "mode" not in wire.calls[1]["json"]
    assert run("cloud", "chat", "ask", "hello", "--mode", "support").exit_code != 0


def test_search_takes_collection_and_structured_filter(wire):
    wire.reply = httpx.Response(200, json={"documents": []})
    flt = {"document_types": ["TDOC_cartola"], "attributes": [{"field": "language", "operator": "EQ", "value": "es"}]}
    result = run("cloud", "search", "cartolas", "--collection", "12", "--filter", json.dumps(flt), "-o", "json")
    assert result.exit_code == 0, result.output
    body = wire.calls[0]["json"]
    assert wire.calls[0]["url"].endswith("/v1/documents/search")
    assert body["query"] == "cartolas" and body["collection_id"] == 12 and body["filter"] == flt
    assert run("cloud", "search", "x", "--filter", "[1]").exit_code != 0  # a filter is a JSON object


def test_catalog_commands_call_the_public_catalog_routes(wire):
    wire.reply = httpx.Response(200, json={"document_types": [{"code": "T1", "name": "Statement", "parent_code": None, "document_count": 3}]})
    assert run("cloud", "document-type", "list", "--workspace", "E1", "-o", "id").output.strip() == "T1"
    assert wire.calls[0]["url"].endswith("/v1/catalog/document-types") and wire.calls[0]["params"] == {"workspace_code": "E1"}
    wire.reply = httpx.Response(200, json={"characteristics": []})
    assert run("cloud", "characteristic", "list", "--document-type", "T1", "--document-type", "T2", "-o", "json").exit_code == 0
    assert wire.calls[1]["url"].endswith("/v1/catalog/characteristics")
    assert wire.calls[1]["params"] == {"document_types": "T1,T2"}


def test_collection_commands_cover_compose_read_refresh_and_save(wire):
    wire.reply = httpx.Response(200, json={"collection_id": 9})
    assert run("cloud", "collection", "compose", "difference", "1", "2", "--name", "N", "--type", "SAVED").exit_code == 0
    assert wire.calls[0]["url"].endswith("/v1/collections/compose")
    assert wire.calls[0]["json"] == {"operation": "difference", "collection_id_a": 1, "collection_id_b": 2, "name": "N", "collection_type": "SAVED"}
    assert run("cloud", "collection", "read", "9", "--resolution", "chunks", "--query", "q", "--limit", "5").exit_code == 0
    assert wire.calls[1]["url"].endswith("/v1/collections/9/read")
    assert wire.calls[1]["json"] == {"resolution": "chunks", "query": "q", "limit": 5}
    assert run("cloud", "collection", "refresh", "9").exit_code == 0 and wire.calls[2]["url"].endswith("/v1/collections/9/refresh")
    assert run("cloud", "collection", "save", "9").exit_code == 0 and wire.calls[3]["url"].endswith("/v1/collections/9/save")


def test_area_set_and_release_send_the_area_focus(wire):
    wire.reply = httpx.Response(200, json={"active_area": "FIN", "active_workspace": "E1"})
    assert run("cloud", "area", "set", "FIN").exit_code == 0
    assert wire.calls[0]["url"].endswith("/v1/session/active-area") and wire.calls[0]["json"] == {"area_code": "FIN"}
    assert run("cloud", "area", "set", "--release").exit_code == 0
    assert wire.calls[1]["json"] == {"area_code": None}
    assert run("cloud", "area", "set").exit_code != 0  # one of AREA_CODE or --release
    assert run("cloud", "area", "set", "FIN", "--release").exit_code != 0


def test_area_and_location_lists_call_their_routes_with_paging(wire):
    wire.reply = httpx.Response(200, json={"items": [{"code": "A1", "name": "Finance", "parent_code": None,
                                                      "depth": 0, "workspace_code": "E1"}], "next_cursor": None})
    out = run("cloud", "area", "list", "--workspace", "E1", "--parent", "A0", "--query", "fin", "--limit", "10",
              "--cursor", "c1", "-o", "id")
    assert out.exit_code == 0 and out.output.strip() == "A1"
    assert wire.calls[0]["url"].endswith("/v1/areas")
    assert wire.calls[0]["params"] == {"workspace_code": "E1", "parent_code": "A0", "query": "fin", "limit": 10, "cursor": "c1"}
    assert run("cloud", "location", "list", "-o", "json").exit_code == 0
    assert wire.calls[1]["url"].endswith("/v1/locations") and wire.calls[1]["params"] == {"limit": 50}


def test_location_narrows_search_document_list_and_ask(wire):
    wire.reply = httpx.Response(200, json={"documents": [], "answer": "A", "conversation_id": 1})
    assert run("cloud", "search", "contracts", "--location", "L1", "-o", "json").exit_code == 0
    assert wire.calls[0]["json"]["location_code"] == "L1"
    assert run("cloud", "document", "list", "--location", "L1", "-o", "json").exit_code == 0
    assert wire.calls[1]["params"]["location_code"] == "L1"
    assert run("cloud", "chat", "ask", "renewal date?", "--location", "L1").exit_code == 0
    assert wire.calls[2]["json"]["location_code"] == "L1"
    assert run("cloud", "search", "contracts", "-o", "json").exit_code == 0
    assert "location_code" not in wire.calls[3]["json"]


def test_workspace_clear_is_the_published_flag_and_release_stays_an_alias(wire):
    wire.reply = httpx.Response(200, json={"active_workspace": None})
    assert run("cloud", "workspace", "set", "--clear").exit_code == 0
    assert run("cloud", "workspace", "set", "--release").exit_code == 0
    assert [c["json"] for c in wire.calls] == [{"workspace_code": None}, {"workspace_code": None}]


def test_workspace_unset_calls_the_delete_route_and_matches_set_clear(wire):
    """`cloud workspace unset` is `DELETE /v1/session/active-workspace`, the same release as `set --clear`."""
    wire.reply = httpx.Response(200, json={"active_workspace": None})
    result = run("cloud", "workspace", "unset", "-o", "json")
    assert result.exit_code == 0, result.output
    [call] = wire.calls
    assert call["method"] == "DELETE"
    assert call["url"].endswith("/v1/session/active-workspace")
    assert not call.get("json")
    assert json.loads(result.output) == {"active_workspace": None}


def test_search_with_destination(wire):
    wire.reply = httpx.Response(200, json={"documents": []})
    result = CliRunner().invoke(app, ["cloud", "search", "board", "meetings", "--module", "regulation",
                                      "--country", "cl", "--workspace", "MERCADO_VALORES", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert wire.calls[0]["json"]["destination"] == {"module": "regulation", "country": "CL",
                                                     "workspace_code": "MERCADO_VALORES"}
    assert "workspace_code" not in wire.calls[0]["json"]


def test_ask_with_destination_and_destinations(wire):
    wire.reply = httpx.Response(200, json={"answer": "A", "conversation_id": 1})
    result = CliRunner().invoke(app, ["cloud", "chat", "ask", "which", "rule?", "--module", "regulation", "--country", "CL"])
    assert result.exit_code == 0, result.output
    assert wire.calls[0]["json"]["destination"] == {"module": "regulation", "country": "CL"}
    wire.reply = httpx.Response(200, json={"destinations": [{"country": "CL", "module": "regulation", "enabled": False,
                                                             "workspaces": [{"workspace_code": "MERCADO_VALORES"}]}]})
    result = CliRunner().invoke(app, ["cloud", "destinations", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert wire.calls[-1]["method"] == "GET" and wire.calls[-1]["url"].endswith("/v1/destinations")


def test_regulation_without_country_is_a_usage_error(wire):
    result = CliRunner().invoke(app, ["cloud", "search", "x", "--module", "regulation"])
    assert result.exit_code != 0 and "--country" in result.output


def test_information_goes_by_corpus(wire):
    result = CliRunner().invoke(app, ["cloud", "search", "admission", "--module", "information", "--corpus", "univ",
                                      "--workspace", "UDD"])
    assert result.exit_code == 0, result.output
    assert wire.calls[0]["json"]["destination"] == {"module": "information", "corpus": "UNIV", "workspace_code": "UDD"}
    result = CliRunner().invoke(app, ["cloud", "chat", "ask", "which", "career?", "--module", "information"])
    assert result.exit_code == 0, result.output
    assert wire.calls[-1]["json"]["destination"] == {"module": "information"}


def test_information_does_not_take_country_and_corpus_needs_it(wire):
    assert CliRunner().invoke(app, ["cloud", "search", "x", "--module", "information", "--country", "CL"]).exit_code != 0
    assert CliRunner().invoke(app, ["cloud", "search", "x", "--module", "regulation", "--country", "CL",
                                    "--corpus", "UNIV"]).exit_code != 0
    assert CliRunner().invoke(app, ["cloud", "search", "x", "--corpus", "UNIV"]).exit_code != 0
    assert not wire.calls
