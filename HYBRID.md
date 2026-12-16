# Hybrid chat: Unsloth Studio + optional cloud providers

Use the API base URL shown by Studio. Create a dedicated key under Settings → API. With the key already set in the PowerShell process environment, list model IDs:

```powershell
(Invoke-RestMethod 'http://192.168.1.100:8888/v1/models' -Headers @{Authorization="Bearer $env:UNSLOTH_API_KEY"}).data.id
```

Set these in the local `.env` and restart Talaria:

```dotenv
LLM_PROVIDER=unsloth
UNSLOTH_BASE_URL=http://192.168.1.100:8888/v1
UNSLOTH_MODEL=replace-with-exact-model-id
UNSLOTH_API_KEY=replace-with-studio-key
UNSLOTH_TIMEOUT_SECONDS=600
RECALL_TOOL_ERRORS=true
```

A bare server URL gets `/v1` appended. An explicit path is used as supplied. Studio key is required; cloud keys are never substituted. HTTP exposes prompts and credentials to network observers; prefer HTTPS. Keep Talaria's UI on loopback.

Configure `ANTHROPIC_API_KEY` / `CLAUDE_MODEL` and/or `OPENAI_COMPAT_BASE_URL` / `OPENAI_COMPAT_API_KEY` / `OPENAI_COMPAT_MODEL` to enable the other choices. The sidebar selects the backend for new messages in this tab. Reload resets to `LLM_PROVIDER`, also used for CLI and background jobs. No automatic cloud failover. The chat endpoints accept an optional `provider` field (`unsloth`, `claude`, `openai_compat`). The browser asks before sending to another provider when Unsloth is configured. API callers must handle consent themselves.

**Switching does not isolate data.** Chat history, workspace notes, tool results and retrieved lessons can reach the selected backend. Use separate workspaces for sensitive projects. Local inference does not disable network tools. Usage and price settings are shared, not per provider.

## Local chat controls

Selecting Unsloth queries the configured `/v1/models` endpoint with the server-side key. **Check Unsloth · Refresh** repeats the probe. Online means the model list responded, not that generation succeeded. `●` loaded, `○` not loaded, no dot means unknown. When `UNSLOTH_MODEL=default` and exactly one model is loaded, the UI selects it. Otherwise choose a model explicitly. The selection travels with each chat request, not CLI or scheduled jobs. Only IDs in the latest discovery result are allowed as overrides.

`UNSLOTH_TOOL_LIMIT=12` shortlists named tools and matches common Russian/English task words for the first local chat/CLI inference. Explicit names take priority and may exceed this soft limit. Ambiguous tasks and follow-up steps get the complete catalog. This is a prompt optimization, not a permissions boundary. Use `0` to disable it.

The sidebar shows the **last inference call**: elapsed seconds, output tokens divided by total call time (including prompt processing), tools sent/available, input and output token counts. Missing usage is shown as a dash. Set `UNSLOTH_CONTEXT_TOKENS` to the actual configured context size to show the input count relative to it; `0` hides the denominator.

With `RECALL_TOOL_ERRORS=true`, a recognized failure followed by a non-error result from the same tool on a later step offers **Review retry** in the stream. Verify the result yourself, remove sensitive details, and enter the fix. Saving updates the workspace errbook, not model weights. The review flow writes nothing automatically; the existing `errbook_add` tool remains available independently.

## Research review

Run `python -m talaria.review_dataset` from the repository root. It reads `research/dataset.sqlite3` (the legacy `research_dataset` skill, independent of WORKSPACE_DIR) read-only. High confidence and a source domain are filters, not proof. Check each observation against the source and for sensitive data before approving with `y`. The command creates `WORKSPACE_DIR/learning/reviewed.jsonl` exclusively; move the old file before repeating. This prepares chat-format examples, not a training job. No automatic upload. The legacy database is tracked in Git: do not commit local observations.

`research_store` and `research_workbench` share a separate schema under `WORKSPACE_DIR/research.sqlite3`. Either can now initialize it. If you previously configured a custom workspace, copy the old `workspace/research.sqlite3` there while the app is stopped (back up first). `semantic_search` ranks vocabulary overlap, not embeddings.

`RECALL_TOOL_ERRORS` defaults to false. When enabled, CLI and web chat look up up to three distinct errors per turn in the existing errbook. Use `errbook_add` to record a verified fix without secrets. Matching examples are temporary hints, not automatic retries, independent verification or model training. The model can still quote them in its reply. To test, ask the model to invoke `current_time` and check for an actual tool event, not just a textual answer.
