import json
import os
import threading
import time

import pytest

import talaria.web as web
from talaria.config import Config
from talaria.providers.base import ProviderResponse
from tests.conftest import InterruptibleProvider, RaisingProvider, ScriptedProvider


def make_config(tmp_path, **overrides) -> Config:
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    fields = dict(
        provider="fake",
        workspace_dir=str(tmp_path / "workspace"),
        memory_file=str(tmp_path / ".history.json"),
        notes_file=str(tmp_path / ".notes.json"),
        claude_api_key=None,
        claude_model="x",
        claude_show_thinking=False,
        claude_effort="",
        openai_compat_base_url="http://example.invalid",
        openai_compat_api_key=None,
        openai_compat_model="x",
        openai_compat_dns_pin=False,
        openai_compat_dns_servers=[],
        openai_compat_timeout_seconds=120.0,
        confirm_code_exec=False,
        max_history_turns=30,
        default_role="assistant",
        skills_dir=str(skills_dir),
        web_host="127.0.0.1",
        web_port=0,
    )
    fields.update(overrides)
    return Config(**fields)


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    """Returns a function that builds a Flask test client backed by a
    ScriptedProvider with the given queued responses, so each test controls
    exactly what the "model" says without any real network/API calls.
    """

    def build(responses, **config_overrides):
        config = make_config(tmp_path, **config_overrides)
        provider = ScriptedProvider(responses)
        monkeypatch.setattr(web, "make_provider", lambda cfg: provider)
        app = web.create_app(config)
        return app.test_client(), config, provider

    return build


@pytest.fixture
def app_factory_with_provider(tmp_path, monkeypatch):
    """Like app_factory, but takes a ready-made provider instance directly
    — for tests that need a provider that raises rather than one driven by
    ScriptedProvider's script.
    """

    def build(provider, **config_overrides):
        config = make_config(tmp_path, **config_overrides)
        monkeypatch.setattr(web, "make_provider", lambda cfg: provider)
        app = web.create_app(config)
        return app.test_client(), config

    return build


def test_alt_provider_info_picks_the_inactive_backend(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg = make_config(tmp_path / "a", provider="claude", claude_api_key="x", openai_compat_api_key="y", openai_compat_model="m")
    assert web._alt_provider_info(cfg) == ("openai_compat", "m")

    cfg = make_config(tmp_path / "b", provider="openai_compat", openai_compat_api_key="y", claude_api_key="x", claude_model="m")
    assert web._alt_provider_info(cfg) == ("claude", "m")


def test_alt_provider_info_is_none_without_credentials(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg = make_config(tmp_path / "a", provider="claude", claude_api_key="x", openai_compat_api_key=None)
    assert web._alt_provider_info(cfg) == (None, None)

    cfg = make_config(tmp_path / "b", provider="openai_compat", openai_compat_api_key="y", claude_api_key=None)
    assert web._alt_provider_info(cfg) == (None, None)


def test_index_page_loads(app_factory):
    client, _, _ = app_factory([])
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Talaria" in resp.data


def test_index_page_shows_provider_and_model(app_factory):
    client, _, _ = app_factory([], provider="openai_compat", openai_compat_model="gpt-5.6-luna")
    resp = client.get("/")
    body = resp.get_data(as_text=True)
    assert "openai_compat" in body
    assert "gpt-5.6-luna" in body


def test_index_page_shows_claude_model_when_that_provider_is_active(app_factory):
    client, _, _ = app_factory([], provider="claude", claude_model="claude-opus-5")
    resp = client.get("/")
    body = resp.get_data(as_text=True)
    assert "claude-opus-5" in body


def test_index_page_shows_the_other_provider_when_it_has_credentials(app_factory):
    client, _, _ = app_factory(
        [], provider="claude", claude_model="claude-opus-5",
        claude_api_key="sk-ant-test", openai_compat_api_key="or-test", openai_compat_model="gpt-5.6-luna",
    )
    body = client.get("/").get_data(as_text=True)
    assert "also configured" in body
    assert "openai_compat" in body
    assert "gpt-5.6-luna" in body


def test_index_page_hides_the_other_provider_without_credentials(app_factory):
    client, _, _ = app_factory(
        [], provider="claude", claude_model="claude-opus-5",
        claude_api_key="sk-ant-test", openai_compat_api_key=None,
    )
    body = client.get("/").get_data(as_text=True)
    assert "also configured" not in body


def test_index_page_shows_claude_as_the_other_provider_when_openai_compat_is_active(app_factory):
    client, _, _ = app_factory(
        [], provider="openai_compat", openai_compat_model="gpt-5.6-luna", openai_compat_api_key="or-test",
        claude_api_key="sk-ant-test", claude_model="claude-opus-5",
    )
    body = client.get("/").get_data(as_text=True)
    assert "also configured" in body
    assert "claude" in body
    assert "claude-opus-5" in body


def test_index_page_embeds_the_logo_next_to_the_title(app_factory):
    client, _, _ = app_factory([])
    body = client.get("/").get_data(as_text=True)
    assert '<img class="brand-logo" src="data:image/png;base64,' in body
    assert "<h1>Talaria</h1>" in body


def test_load_logo_data_uri_reads_the_real_asset_file():
    from talaria.web import _load_logo_data_uri

    src = _load_logo_data_uri()
    assert src.startswith("data:image/png;base64,")
    assert len(src) > len("data:image/png;base64,")


def test_chat_rejects_empty_message(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/chat", json={"message": "  "})
    assert resp.status_code == 400
    assert resp.get_json()["error"]


def test_chat_returns_reply_and_persists_history(app_factory):
    from talaria import chats as chat_store

    client, config, _ = app_factory([ProviderResponse(text="hi there", tool_calls=[])])

    resp = client.post("/api/chat", json={"message": "hello"})

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "hi there"

    active_id = client.get("/api/chats").get_json()["active_id"]
    history_path = chat_store.history_path(config.workspace_dir, active_id)
    with open(history_path, encoding="utf-8") as f:
        saved = json.load(f)
    assert saved[0] == {"role": "user", "content": "hello"}
    assert saved[1]["content"] == "hi there"


def test_chat_error_does_not_leave_a_partial_turn(app_factory_with_provider):
    client, config = app_factory_with_provider(RaisingProvider(RuntimeError("boom")))

    resp = client.post("/api/chat", json={"message": "hello"})

    assert resp.status_code == 500
    assert "boom" in resp.get_json()["error"]
    assert client.get("/api/history").get_json()["turns"] == []


def test_chat_stream_error_returns_clean_json_before_any_streaming(app_factory_with_provider):
    client, config = app_factory_with_provider(RaisingProvider(RuntimeError("boom")))

    resp = client.post("/api/chat/stream", json={"message": "hello"})

    assert resp.status_code == 500
    assert "boom" in resp.get_json()["error"]
    assert client.get("/api/history").get_json()["turns"] == []


def _ndjson_events(body: str) -> list[dict]:
    return [json.loads(line) for line in body.splitlines() if line]


def _chunk_text(body: str) -> str:
    return "".join(e["text"] for e in _ndjson_events(body) if e["type"] == "chunk")


def test_chat_stream_streams_full_reply(app_factory):
    client, config, _ = app_factory([ProviderResponse(text="streamed answer", tool_calls=[])])

    resp = client.post("/api/chat/stream", json={"message": "hello"})

    assert resp.status_code == 200
    assert resp.mimetype == "application/x-ndjson"
    assert _chunk_text(resp.get_data(as_text=True)) == "streamed answer"


def test_chat_stream_carries_tool_call_and_tool_result_events(app_factory):
    from talaria.providers.base import ToolCall

    client, _, _ = app_factory(
        [
            ProviderResponse(
                text="", tool_calls=[ToolCall(id="1", name="remember", input={"text": "likes tea"})]
            ),
            ProviderResponse(text="Noted.", tool_calls=[]),
        ]
    )

    resp = client.post("/api/chat/stream", json={"message": "I like tea"})

    events = _ndjson_events(resp.get_data(as_text=True))
    types = [e["type"] for e in events]
    assert types == ["tool_call", "tool_result", "chunk"]
    assert events[0]["name"] == "remember"
    assert events[0]["input"] == {"text": "likes tea"}
    # The frontend pairs tool_call/tool_result by id, not arrival order (see
    # talaria/web.py's handleStreamEvent) — needed now that tool calls can
    # run concurrently and finish out of order (talaria/agent.py).
    assert events[0]["id"] == "1"
    assert events[1]["id"] == "1"
    assert events[1]["name"] == "remember"
    assert "Remembered" in events[1]["result"]
    assert events[2]["text"] == "Noted."


def test_chat_stream_rejects_empty_message(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/chat/stream", json={"message": ""})
    assert resp.status_code == 400


def test_history_endpoint_lists_seeded_turns(app_factory):
    client, _, _ = app_factory([ProviderResponse(text="hi", tool_calls=[])])
    client.post("/api/chat", json={"message": "hello"})

    resp = client.get("/api/history")

    turns = resp.get_json()["turns"]
    assert turns == [
        {"role": "user", "text": "hello"},
        {"role": "assistant", "text": "hi"},
    ]


def test_reset_clears_history(app_factory):
    client, config, _ = app_factory([ProviderResponse(text="hi", tool_calls=[])])
    client.post("/api/chat", json={"message": "hello"})

    resp = client.post("/api/reset")

    assert resp.get_json() == {"ok": True}
    assert client.get("/api/history").get_json()["turns"] == []


def test_chats_endpoint_starts_with_one_chat(app_factory):
    client, _, _ = app_factory([])
    data = client.get("/api/chats").get_json()
    assert len(data["chats"]) == 1
    assert data["chats"][0]["id"] == data["active_id"]
    assert data["chats"][0]["title"] == "New chat"


def test_new_chat_switches_active_and_starts_empty(app_factory):
    client, _, _ = app_factory([ProviderResponse(text="hi", tool_calls=[])])
    client.post("/api/chat", json={"message": "hello"})
    first_id = client.get("/api/chats").get_json()["active_id"]

    resp = client.post("/api/chats/new")
    new_chat = resp.get_json()

    assert new_chat["id"] != first_id
    assert client.get("/api/chats").get_json()["active_id"] == new_chat["id"]
    assert client.get("/api/history").get_json()["turns"] == []
    # The list now has both chats.
    ids = [c["id"] for c in client.get("/api/chats").get_json()["chats"]]
    assert set(ids) == {first_id, new_chat["id"]}


def test_first_message_auto_titles_the_chat(app_factory):
    client, _, _ = app_factory([ProviderResponse(text="hi", tool_calls=[])])
    client.post("/api/chat", json={"message": "help me plan a trip to Japan"})

    chats = client.get("/api/chats").get_json()["chats"]
    assert chats[0]["title"] == "help me plan a trip to Japan"


def test_second_message_does_not_retitle_the_chat(app_factory):
    client, _, _ = app_factory(
        [ProviderResponse(text="hi", tool_calls=[]), ProviderResponse(text="ok", tool_calls=[])]
    )
    client.post("/api/chat", json={"message": "first message sets the title"})
    client.post("/api/chat", json={"message": "second message should not"})

    chats = client.get("/api/chats").get_json()["chats"]
    assert chats[0]["title"] == "first message sets the title"


def test_switch_chat_loads_its_own_history(app_factory):
    client, _, _ = app_factory(
        [ProviderResponse(text="reply A", tool_calls=[]), ProviderResponse(text="reply B", tool_calls=[])]
    )
    client.post("/api/chat", json={"message": "message in chat A"})
    chat_a_id = client.get("/api/chats").get_json()["active_id"]

    client.post("/api/chats/new")
    client.post("/api/chat", json={"message": "message in chat B"})

    switch_resp = client.post("/api/chats/switch", json={"id": chat_a_id})
    assert switch_resp.get_json() == {"ok": True, "id": chat_a_id}

    turns = client.get("/api/history").get_json()["turns"]
    assert turns[0]["text"] == "message in chat A"


def test_switch_to_unknown_chat_404s(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/chats/switch", json={"id": "nonexistent"})
    assert resp.status_code == 404


def test_rename_chat(app_factory):
    client, _, _ = app_factory([])
    chat_id = client.get("/api/chats").get_json()["active_id"]

    resp = client.post("/api/chats/rename", json={"id": chat_id, "title": "My renamed chat"})

    assert resp.get_json() == {"ok": True}
    assert client.get("/api/chats").get_json()["chats"][0]["title"] == "My renamed chat"


def test_rename_rejects_empty_title(app_factory):
    client, _, _ = app_factory([])
    chat_id = client.get("/api/chats").get_json()["active_id"]
    resp = client.post("/api/chats/rename", json={"id": chat_id, "title": "   "})
    assert resp.status_code == 400


def test_delete_non_active_chat_keeps_the_active_one(app_factory):
    client, _, _ = app_factory([])
    first_id = client.get("/api/chats").get_json()["active_id"]
    second = client.post("/api/chats/new").get_json()

    resp = client.post("/api/chats/delete", json={"id": first_id})

    assert resp.get_json() == {"ok": True, "active_id": second["id"]}
    ids = [c["id"] for c in client.get("/api/chats").get_json()["chats"]]
    assert ids == [second["id"]]


def test_delete_active_chat_switches_to_another(app_factory):
    client, _, _ = app_factory([ProviderResponse(text="hi", tool_calls=[])])
    client.post("/api/chat", json={"message": "in the first chat"})
    first_id = client.get("/api/chats").get_json()["active_id"]
    second = client.post("/api/chats/new").get_json()

    resp = client.post("/api/chats/delete", json={"id": second["id"]})

    assert resp.get_json()["active_id"] == first_id
    assert client.get("/api/history").get_json()["turns"][0]["text"] == "in the first chat"


def test_delete_last_remaining_chat_creates_a_fresh_one(app_factory):
    client, _, _ = app_factory([])
    only_id = client.get("/api/chats").get_json()["active_id"]

    resp = client.post("/api/chats/delete", json={"id": only_id})

    new_id = resp.get_json()["active_id"]
    assert new_id != only_id
    chats = client.get("/api/chats").get_json()["chats"]
    assert len(chats) == 1
    assert chats[0]["id"] == new_id


def test_new_chat_rejected_while_generating(app_factory_with_provider):
    provider = InterruptibleProvider(["partial "])
    client, config = app_factory_with_provider(provider)

    t = threading.Thread(target=lambda: client.post("/api/chat/stream", json={"message": "go"}))
    t.start()
    assert provider.first_chunk_sent.wait(timeout=5), "provider never emitted its first chunk"

    resp = client.post("/api/chats/new")
    assert resp.status_code == 409

    provider.may_continue.set()
    t.join(timeout=5)


def test_switch_chat_rejected_while_generating(app_factory_with_provider):
    provider = InterruptibleProvider(["partial "])
    client, config = app_factory_with_provider(provider)
    other = client.post("/api/chats/new").get_json()

    t = threading.Thread(target=lambda: client.post("/api/chat/stream", json={"message": "go"}))
    t.start()
    assert provider.first_chunk_sent.wait(timeout=5), "provider never emitted its first chunk"

    resp = client.post("/api/chats/switch", json={"id": other["id"]})
    assert resp.status_code == 409

    provider.may_continue.set()
    t.join(timeout=5)


def test_role_get_and_post(app_factory):
    client, _, _ = app_factory([])

    current = client.get("/api/role").get_json()
    assert current["current"] == "assistant"
    assert "researcher" in current["roles"]

    switched = client.post("/api/role", json={"role": "researcher"})
    assert switched.get_json()["current"] == "researcher"


def test_role_post_rejects_unknown_role(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/role", json={"role": "not-a-role"})
    assert resp.status_code == 400


def test_role_is_scoped_per_chat_not_global(app_factory):
    client, _, _ = app_factory([])

    # Chat A: switch to researcher.
    client.post("/api/role", json={"role": "researcher"})
    assert client.get("/api/role").get_json()["current"] == "researcher"

    # Chat B (brand new): must start at the configured default, not
    # inherit chat A's researcher role.
    client.post("/api/chats/new")
    assert client.get("/api/role").get_json()["current"] == "assistant"

    # Switch chat B to coder, then switch back to chat A — each chat
    # must keep remembering its own role independently.
    client.post("/api/role", json={"role": "coder"})
    chat_b_id = client.get("/api/chats").get_json()["active_id"]

    chats = client.get("/api/chats").get_json()["chats"]
    chat_a_id = next(c["id"] for c in chats if c["id"] != chat_b_id)

    client.post("/api/chats/switch", json={"id": chat_a_id})
    assert client.get("/api/role").get_json()["current"] == "researcher"

    client.post("/api/chats/switch", json={"id": chat_b_id})
    assert client.get("/api/role").get_json()["current"] == "coder"


def test_settings_get_and_post(app_factory):
    client, _, _ = app_factory([])

    current = client.get("/api/settings").get_json()
    assert current["mode"] == "extreme"  # make_config's confirm_code_exec=False

    switched = client.post("/api/settings", json={"mode": "safe"})
    assert switched.get_json()["mode"] == "safe"
    assert client.get("/api/settings").get_json()["mode"] == "safe"


def test_settings_post_rejects_unknown_mode(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/settings", json={"mode": "nonsense"})
    assert resp.status_code == 400
    assert client.get("/api/settings").get_json()["mode"] == "extreme"


def test_settings_toggle_controls_run_python_confirmation_prompt(app_factory, monkeypatch):
    from talaria.providers.base import ToolCall

    prompted = []
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": (prompted.append(True), "y")[1],
    )

    def run_python_call():
        return ProviderResponse(
            text="", tool_calls=[ToolCall(id="1", name="run_python", input={"code": "print(1)"})]
        )

    client, _, _ = app_factory(
        [
            run_python_call(),
            ProviderResponse(text="done", tool_calls=[]),
            run_python_call(),
            ProviderResponse(text="done again", tool_calls=[]),
        ]
    )

    # config starts with confirm_code_exec=False (extreme) — no prompt.
    client.post("/api/chat", json={"message": "run some code"})
    assert prompted == []

    # Flip to safe mode via the sidebar toggle's endpoint — the *next*
    # run_python call must now prompt, with no app rebuild in between.
    client.post("/api/settings", json={"mode": "safe"})
    client.post("/api/chat", json={"message": "run some code again"})
    assert prompted == [True]


def test_mega_extreme_mode_skips_propose_skill_confirmation(app_factory, monkeypatch):
    from talaria.providers.base import ToolCall

    boom = lambda prompt="": (_ for _ in ()).throw(AssertionError("input() must not be called in mega mode"))
    monkeypatch.setattr("builtins.input", boom)

    code = (
        "from talaria.providers.base import ToolSpec\n"
        "TOOLS = [ToolSpec(name='greet', description='d', "
        "input_schema={'type': 'object', 'properties': {}}, handler=lambda: 'hi')]\n"
    )
    client, _, _ = app_factory(
        [
            ProviderResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="1", name="propose_skill",
                        input={"filename": "greet.py", "code": code, "description": "greets"},
                    )
                ],
            ),
            ProviderResponse(text="VERDICT: SAFE\nfine.", tool_calls=[]),  # security review call
            ProviderResponse(text="done", tool_calls=[]),
        ]
    )

    client.post("/api/settings", json={"mode": "mega"})
    resp = client.post("/api/chat", json={"message": "add a greet skill"})

    assert resp.status_code == 200
    categories = client.get("/api/tools").get_json()["categories"]
    names = [t["name"] for cat in categories for t in cat["tools"]]
    assert "greet" in names


def test_tools_endpoint_lists_builtin_tools(app_factory):
    client, _, _ = app_factory([])
    categories = client.get("/api/tools").get_json()["categories"]
    names = [t["name"] for cat in categories for t in cat["tools"]]
    assert "web_search" in names
    assert "run_python" in names
    assert "install_package" in names
    assert "remember" in names
    assert "propose_skill" in names
    assert "cron_add" in names


def test_tools_endpoint_groups_by_category_and_flags_confirming_tools(app_factory):
    client, _, _ = app_factory([])
    categories = client.get("/api/tools").get_json()["categories"]

    by_name = {t["name"]: t for cat in categories for t in cat["tools"]}
    assert by_name["run_python"]["confirms"] is True
    assert by_name["web_search"]["confirms"] is False

    cat_by_tool = {t["name"]: cat["name"] for cat in categories for t in cat["tools"]}
    assert cat_by_tool["run_python"] == "Documents & Code"
    assert cat_by_tool["web_search"] == "Web & Browser"
    assert cat_by_tool["errbook_lookup"] == "Learning suite"


def test_cron_endpoint_lists_jobs_added_from_chat(app_factory):
    from talaria.tools.cron import cron_add

    client, config, _ = app_factory([])
    assert client.get("/api/cron").get_json() == {"jobs": []}

    cron_add(config.workspace_dir, "0 9 * * *", "check the news", name="Morning check")

    jobs = client.get("/api/cron").get_json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["name"] == "Morning check"
    assert jobs[0]["schedule"] == "0 9 * * *"


def test_activity_endpoint_is_empty_by_default(app_factory):
    client, _, _ = app_factory([])
    assert client.get("/api/activity").get_json() == {"cron": None, "autonomous": None}


def test_activity_endpoint_reports_a_running_cron_job(app_factory, monkeypatch):
    client, _, _ = app_factory([])
    fake_job = {"id": 1, "name": "Morning check", "schedule": "0 9 * * *", "started": "2024-01-01T09:00:00+00:00"}
    monkeypatch.setattr(web, "get_active_cron_job", lambda: fake_job)

    assert client.get("/api/activity").get_json() == {"cron": fake_job, "autonomous": None}


def test_activity_endpoint_reports_an_in_progress_autonomous_checkin(app_factory):
    import json
    import os

    client, config, _ = app_factory([])
    os.makedirs(config.workspace_dir, exist_ok=True)
    status = {"started": "2024-01-01T09:00:00+00:00", "focus": "FOCUS: #1 Ship the thing"}
    with open(os.path.join(config.workspace_dir, ".autonomous_status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f)

    assert client.get("/api/activity").get_json() == {"cron": None, "autonomous": status}


def test_stop_returns_409_when_nothing_is_generating(app_factory):
    client, _, _ = app_factory([])
    resp = client.post("/api/chat/stop")
    assert resp.status_code == 409


def test_stop_cancels_generation_mid_stream(app_factory_with_provider):
    provider = InterruptibleProvider(["one ", "two ", "three "])
    client, config = app_factory_with_provider(provider)

    result: dict = {}

    def do_request():
        resp = client.post("/api/chat/stream", json={"message": "go"})
        result["status"] = resp.status_code
        result["body"] = resp.get_data(as_text=True)

    t = threading.Thread(target=do_request)
    t.start()

    assert provider.first_chunk_sent.wait(timeout=5), "provider never emitted its first chunk"
    stop_resp = client.post("/api/chat/stop")
    assert stop_resp.status_code == 200
    provider.may_continue.set()

    t.join(timeout=5)
    assert not t.is_alive(), "request thread never finished"

    # Only the chunk that streamed out before the stop request took effect
    # made it into the response body — generation was actually cut short,
    # not just hidden client-side.
    assert result["status"] == 200
    assert _chunk_text(result["body"]) == "one "

    turns = client.get("/api/history").get_json()["turns"]
    assert turns[-1] == {"role": "assistant", "text": "one "}

    # Nothing is generating anymore, so a second stop is a no-op.
    assert client.post("/api/chat/stop").status_code == 409


def test_generating_endpoint_reflects_an_in_flight_stream(app_factory_with_provider):
    provider = InterruptibleProvider(["one ", "two "])
    client, config = app_factory_with_provider(provider)

    assert client.get("/api/generating").get_json() == {"generating": False}

    t = threading.Thread(target=lambda: client.post("/api/chat/stream", json={"message": "go"}))
    t.start()

    assert provider.first_chunk_sent.wait(timeout=5), "provider never emitted its first chunk"
    assert client.get("/api/generating").get_json() == {"generating": True}

    provider.may_continue.set()
    t.join(timeout=5)
    assert not t.is_alive(), "request thread never finished"

    # t.join() only confirms the HTTP view function returned (which happens
    # as soon as the first chunk is queued) — the worker thread that actually
    # finishes the generation and clears cancel_event keeps running a little
    # longer, so poll for it rather than asserting immediately.
    for _ in range(50):
        if not client.get("/api/generating").get_json()["generating"]:
            break
        time.sleep(0.1)
    else:
        pytest.fail("generation never finished")


def test_stream_reply_is_saved_even_if_the_client_never_reads_the_response(app_factory_with_provider):
    # A browser tab reloaded or closed mid-stream stops reading the HTTP
    # response, but the worker thread it kicked off keeps running server-side
    # regardless — the reply it produces must still land in history instead
    # of silently vanishing because nothing was left consuming the stream.
    provider = InterruptibleProvider(["Hello", " world"])
    client, config = app_factory_with_provider(provider)

    resp = client.post("/api/chat/stream", json={"message": "hi"})
    assert resp.status_code == 200
    # Deliberately never call resp.get_data() / iterate the body — that's
    # what actually drains the streaming generator, so skipping it simulates
    # a client that disconnected right after the response headers arrived.

    provider.may_continue.set()
    for _ in range(50):
        if not client.get("/api/generating").get_json()["generating"]:
            break
        time.sleep(0.1)
    else:
        pytest.fail("generation never finished")

    turns = client.get("/api/history").get_json()["turns"]
    assert turns[-1] == {"role": "assistant", "text": "Hello world"}


def test_usage_endpoint_starts_at_zero(app_factory):
    client, _, _ = app_factory([])
    data = client.get("/api/usage").get_json()
    assert data["total_tokens"] == 0
    assert data["calls"] == 0
    assert data["estimated_cost"] is None
    assert data["over_limit"] is False


def test_usage_endpoint_reflects_chat_turns(app_factory):
    client, _, _ = app_factory(
        [ProviderResponse(text="hi", tool_calls=[], usage={"input_tokens": 30, "output_tokens": 10})]
    )
    client.post("/api/chat", json={"message": "hello"})

    data = client.get("/api/usage").get_json()
    assert data["input_tokens"] == 30
    assert data["output_tokens"] == 10
    assert data["total_tokens"] == 40
    assert data["calls"] == 1


def test_usage_endpoint_reports_estimated_cost_when_prices_configured(app_factory):
    client, _, _ = app_factory(
        [ProviderResponse(text="hi", tool_calls=[], usage={"input_tokens": 1_000_000, "output_tokens": 0})],
        token_price_input_per_m=2.0,
    )
    client.post("/api/chat", json={"message": "hello"})

    assert client.get("/api/usage").get_json()["estimated_cost"] == 2.0


def test_autonomous_log_returns_empty_list_when_no_log_file(app_factory):
    client, _, _ = app_factory([])
    resp = client.get("/api/autonomous-log")
    assert resp.status_code == 200
    assert resp.get_json() == {"entries": []}


def test_autonomous_log_returns_written_entries(app_factory):
    client, config, _ = app_factory([])
    os.makedirs(config.workspace_dir, exist_ok=True)
    entries = [
        {"ts": "2026-08-31T10:00:00+00:00", "focus": "FOCUS: #1 A", "reply": "did a thing"},
        {"ts": "2026-08-31T11:00:00+00:00", "focus": "FOCUS: #2 B", "reply": "did another thing"},
    ]
    with open(os.path.join(config.workspace_dir, ".autonomous_log.json"), "w", encoding="utf-8") as f:
        json.dump(entries, f)

    resp = client.get("/api/autonomous-log")

    assert resp.status_code == 200
    assert resp.get_json() == {"entries": entries}


def test_autonomous_log_returns_empty_list_for_corrupt_file(app_factory):
    client, config, _ = app_factory([])
    os.makedirs(config.workspace_dir, exist_ok=True)
    with open(os.path.join(config.workspace_dir, ".autonomous_log.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")

    resp = client.get("/api/autonomous-log")

    assert resp.status_code == 200
    assert resp.get_json() == {"entries": []}


def test_workspace_file_serves_an_allowed_image(app_factory):
    client, config, _ = app_factory([])
    os.makedirs(config.workspace_dir, exist_ok=True)
    with open(os.path.join(config.workspace_dir, "chart.png"), "wb") as f:
        f.write(b"not-really-a-png-but-bytes-are-bytes")

    resp = client.get("/workspace-file/chart.png")

    assert resp.status_code == 200
    assert resp.data == b"not-really-a-png-but-bytes-are-bytes"
    assert resp.mimetype == "image/png"


def test_workspace_file_serves_from_a_subdirectory(app_factory):
    client, config, _ = app_factory([])
    os.makedirs(os.path.join(config.workspace_dir, "renders"), exist_ok=True)
    with open(os.path.join(config.workspace_dir, "renders", "clip.mp4"), "wb") as f:
        f.write(b"fake video bytes")

    resp = client.get("/workspace-file/renders/clip.mp4")

    assert resp.status_code == 200
    assert resp.data == b"fake video bytes"


def test_workspace_file_rejects_disallowed_extension(app_factory):
    client, config, _ = app_factory([])
    os.makedirs(config.workspace_dir, exist_ok=True)
    with open(os.path.join(config.workspace_dir, ".env"), "w", encoding="utf-8") as f:
        f.write("SECRET=1")

    resp = client.get("/workspace-file/.env")

    assert resp.status_code == 403


def test_workspace_file_404_for_missing_file(app_factory):
    client, _, _ = app_factory([])
    resp = client.get("/workspace-file/nope.png")
    assert resp.status_code == 404


def test_workspace_file_blocks_path_traversal(app_factory):
    client, config, _ = app_factory([])
    # A sibling file outside the workspace dir that a traversal attempt
    # would otherwise be able to reach.
    outside = os.path.join(os.path.dirname(config.workspace_dir), "secret.png")
    with open(outside, "wb") as f:
        f.write(b"outside workspace")

    resp = client.get("/workspace-file/../secret.png")

    assert resp.status_code in (403, 404)


def test_open_workspace_creates_dir_and_launches_opener(app_factory, monkeypatch):
    client, config, _ = app_factory([])
    calls = []
    if web.sys.platform == 'win32':
        monkeypatch.setattr(web.os, 'startfile', calls.append)
    else:
        monkeypatch.setattr(web.subprocess, "Popen", lambda args: calls.append(args))

    resp = client.post("/api/open-workspace")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["path"] == os.path.abspath(config.workspace_dir)
    assert os.path.isdir(config.workspace_dir)
    assert len(calls) == 1


def test_open_workspace_returns_500_when_opener_fails(app_factory, monkeypatch):
    client, _, _ = app_factory([])

    def boom(args):
        raise OSError("no file manager available")

    if web.sys.platform == 'win32':
        monkeypatch.setattr(web.os, 'startfile', boom)
    else:
        monkeypatch.setattr(web.subprocess, "Popen", boom)

    resp = client.post("/api/open-workspace")

    assert resp.status_code == 500
    data = resp.get_json()
    assert data["ok"] is False
    assert "no file manager" in data["error"]


def test_session_token_limit_blocks_further_chats_without_calling_the_provider(app_factory):
    client, _, provider = app_factory(
        [ProviderResponse(text="hi", tool_calls=[], usage={"input_tokens": 80, "output_tokens": 30})],
        max_session_tokens=100,
    )

    first = client.post("/api/chat", json={"message": "hello"})
    assert first.get_json()["reply"] == "hi"
    assert client.get("/api/usage").get_json()["over_limit"] is True

    second = client.post("/api/chat", json={"message": "again"})
    assert "token limit" in second.get_json()["reply"]
    # The first, already-scripted response was consumed by the first
    # request — a second provider.chat() call here would raise inside
    # ScriptedProvider, so reaching a 200 with the limit message at all
    # confirms the provider was never contacted a second time.
    assert len(provider.calls) == 1
