"""A minimal local web chat UI for Talaria, as an alternative to the
CLI. Binds to localhost only by default — do NOT expose this port on an
untrusted network, since run_python/install_package/propose_skill can
execute code with your OS-level permissions.

Streaming browser requests have their own confirmation channel. CLI and
non-streaming integrations retain the terminal prompt. This
reuses the exact same Agent/tool code as the CLI; only the transport is
different.
"""

import json
import os
import queue
import subprocess
import sys
import threading

from flask import Flask, Response, abort, jsonify, render_template_string, request, send_file

import talaria.chats as chat_store
from talaria.agent import Agent
from talaria.compaction import compact_history
from talaria.config import Config, load_config
from talaria.cron_scheduler import get_active_job as get_active_cron_job, start_cron_scheduler
from talaria.memory import clear_history, load_history, save_history
from dataclasses import replace
from talaria.providers import make_provider
from talaria.roles import DEFAULT_ROLE, ROLES
from talaria.system_prompt import build_system
from talaria.tool_categories import CATEGORY_ORDER, CONFIRMING_TOOLS, categorize
from talaria.tools.cron import load_jobs as load_cron_jobs
from talaria.tools.registry import build_tools
from talaria.tools.skill_authoring import make_propose_skill_tool
from talaria.tools.workspace import WorkspaceError, resolve_path
from talaria.usage import UsageTracker

# Extensions servable via /workspace-file/<path> for inline chat display —
# an allowlist rather than serving anything under WORKSPACE_DIR, so an
# image/video markdown tag can't be (ab)used to read .env-adjacent state
# files (.history.json, .goals.json, ...) that also live there.
_MEDIA_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
    ".mp4", ".webm", ".ogg", ".mov",
}

_ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")


def _load_logo_data_uri() -> str:
    # Read fresh from disk rather than baking it into this module, so
    # replacing assets/logo.png (as happened more than once already)
    # doesn't also require touching this file. Embedded as a data: URI
    # rather than served from a route, since there's no static-file
    # serving set up for assets/ (unlike WORKSPACE_DIR's dedicated
    # /workspace-file/ route) and this file is small. Empty string
    # (renders nothing) if it's ever missing, rather than a broken-image
    # icon or a hard failure.
    import base64

    try:
        with open(os.path.join(_ASSETS_DIR, "logo.png"), "rb") as f:
            encoded = base64.b64encode(f.read()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    except OSError:
        return ""


def _alt_provider_info(config: Config) -> tuple[str | None, str | None]:
    """The OTHER backend's name/model, for the sidebar's informational
    "also configured" line - or (None, None) if it has no credentials
    set, so the UI never claims something's usable when it isn't.
    Config always loads both claude_* and openai_compat_* fields
    regardless of which LLM_PROVIDER is active (see talaria/config.py),
    so this is just picking out whichever one ISN'T config.provider."""
    if config.provider == "claude":
        if config.openai_compat_api_key:
            return "openai_compat", config.openai_compat_model
    elif config.claude_api_key:
        return "claude", config.claude_model
    return None, None


WEB_MEDIA_HINT = (
    "\n\nThis is the web chat UI, which renders Markdown images and "
    "videos inline. When you create or already have an image/video file "
    "in the workspace worth showing, reference it in your reply with "
    "standard Markdown image syntax, e.g. ![description](chart.png) — "
    "relative paths resolve against the workspace — so it displays "
    "directly in the chat instead of just being a filename."
)

INDEX_HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Talaria</title>
<script>
(() => {
  let theme;
  try { theme = localStorage.getItem('talaria-theme'); } catch {}
  document.documentElement.dataset.theme = ['dark','light'].includes(theme) ? theme :
    (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light');
})();
</script>
<style>
  :root { color-scheme: light dark; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
    display: flex; background: #f5f5f7; color: #1a1a1a;
  }
  #sidebar {
    width: 300px; flex-shrink: 0; height: 100vh; overflow-y: auto;
    border-right: 1px solid #ddd; background: #fafafa; padding: 16px;
  }
  .brand { display: flex; align-items: center; gap: 8px; }
  /* Sized to the cap-height of the "T" next to it (h1 is 24px), not the
     full line box — an icon at font-size would look oversized next to
     text this size. */
  .brand-logo { display: block; height: 17px; width: auto; flex-shrink: 0; }
  #sidebar h1 { font-size: 24px; margin: 0 0 2px; }
  .meta-block { margin-bottom: 18px; }
  #sidebar .meta { font-size: 18px; color: #666; }
  /* The OTHER configured backend (see talaria/config.py — Config always
     loads both claude_* and openai_compat_* fields regardless of which
     LLM_PROVIDER is active) — purely informational, shown only when it
     actually has credentials set, not just defaulted; switching which
     one is active needs LLM_PROVIDER in .env + a restart, no live
     toggle here (unlike Safe/Extreme). */
  .meta-alt { font-size: 14.5px; color: #999; margin-top: 2px; }
  .sidebar-section { margin-bottom: 18px; }
  .sidebar-section-title {
    font-size: 16.5px; text-transform: uppercase; letter-spacing: 0.04em;
    color: #888; margin-bottom: 6px;
  }
  #role-select {
    width: 100%; padding: 6px 8px; border-radius: 6px; border: 1px solid #ccc;
    background: #fff; font-size: 19.5px;
  }
  #reset-btn, #open-workspace-btn {
    width: 100%; padding: 8px; border-radius: 6px; border: 1px solid #ccc;
    background: #fff; cursor: pointer; font-size: 19.5px;
  }
  #open-workspace-btn { margin-top: 8px; }

  /* Safe / Extreme / Mega Extreme: a 3-way escalation, not just an on/off
     switch — each step removes another confirmation gate (see the README's
     "Streaming and code execution" section), so the active color escalates
     too (blue -> amber -> red) as a constant visual reminder of which one
     is live. */
  .mode-group {
    display: flex; border-radius: 8px; overflow: hidden; border: 1px solid #ccc;
  }
  .mode-btn {
    flex: 1; padding: 6px 2px; border: none; border-right: 1px solid #ccc;
    background: #fff; color: #555; cursor: pointer; font-size: 14.5px; font-weight: 600;
  }
  .mode-btn:last-child { border-right: none; }
  .mode-btn[data-mode="safe"].active { background: #2b6cb0; color: #fff; }
  .mode-btn[data-mode="extreme"].active { background: #b45309; color: #fff; }
  .mode-btn[data-mode="mega"].active { background: #a4231d; color: #fff; }
  #mode-desc { margin-top: 6px; font-size: 16.5px; line-height: 1.4; color: #777; }

  .tool-item, .log-item { padding: 6px 0; border-bottom: 1px solid #e5e5e5; font-size: 18px; }
  .tool-item:last-child, .log-item:last-child { border-bottom: none; }
  .tool-item .tname, .log-item .tname { font-weight: 600; font-family: ui-monospace, monospace; }
  .tool-item .tdesc, .log-item .tdesc { color: #777; margin-top: 2px; line-height: 1.35; }
  .log-item .tname { font-family: inherit; font-weight: 400; color: #555; font-size: 0.9em; }

  /* Collapsed by default: with ~80 built-in tools now, this panel is
     reference material, not something glanced at every session - the
     category header (reusing .tool-toggle's rotate-on-expand from the
     think/tool-call blocks above) gives a count without forcing a scroll
     through every tool's full description. */
  .tool-category { margin-bottom: 2px; }
  .tool-category-header {
    display: flex; align-items: center; gap: 6px; padding: 5px 2px;
    cursor: pointer; user-select: none; font-size: 17px; color: #555;
    border-radius: 6px;
  }
  .tool-category-header:hover { background: rgba(0, 0, 0, 0.04); }
  .tool-category.expanded .tool-toggle { transform: rotate(90deg); }
  .tool-category-count {
    margin-left: auto; font-size: 13px; color: #999; background: rgba(0, 0, 0, 0.05);
    border-radius: 10px; padding: 1px 7px;
  }
  .tool-category-body { display: none; padding-left: 14px; }
  .tool-category.expanded .tool-category-body { display: block; }
  .confirms-badge {
    margin-left: 6px; font-size: 11px; font-weight: 600; color: #b45309;
    background: rgba(180, 83, 9, 0.12); border-radius: 4px; padding: 1px 5px;
    text-transform: uppercase; letter-spacing: 0.03em; vertical-align: middle;
  }

  .chat-item {
    display: flex; align-items: center; gap: 2px; padding: 6px 8px; border-radius: 6px;
    cursor: pointer; font-size: 17px;
  }
  .chat-item:hover { background: rgba(0, 0, 0, 0.05); }
  .chat-item.active { background: rgba(43, 108, 176, 0.12); font-weight: 600; }
  .chat-item .chat-title {
    flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0;
  }
  .chat-action {
    flex-shrink: 0; padding: 2px 5px; border-radius: 4px; color: #888;
    text-decoration: none; font-size: 14px; opacity: 0;
  }
  .chat-item:hover .chat-action { opacity: 1; }
  .chat-action:hover { background: rgba(0, 0, 0, 0.1); color: #333; }

  .sidebar-section-title a {
    float: right; text-decoration: none; color: inherit; font-weight: 400;
    text-transform: none; letter-spacing: normal; cursor: pointer;
  }
  .sidebar-section-title a:hover { color: #2b6cb0; }

  #usage-box { font-size: 16.5px; color: #555; line-height: 1.5; }
  #usage-box .over-limit { color: #a4231d; font-weight: 600; }

  #sidebar-resizer {
    width: 5px; flex-shrink: 0; height: 100vh; cursor: col-resize;
    background: transparent;
  }
  #sidebar-resizer:hover, #sidebar-resizer.dragging { background: #2b6cb0; }

  #main { flex: 1; display: flex; flex-direction: column; min-width: 0; height: 100vh; }
  #messages { flex: 1; overflow-y: auto; min-height: 0; }
  #messages-inner {
    max-width: 760px; margin: 0 auto; padding: 24px 20px 12px;
    display: flex; flex-direction: column; gap: 18px;
  }

  .msg { white-space: pre-wrap; word-wrap: break-word; line-height: 1.55; font-size: 18px; }
  .msg.user {
    align-self: flex-end; max-width: 75%; background: #2b6cb0; color: #fff;
    padding: 8px 12px; border-radius: 10px;
  }
  .msg.assistant { align-self: stretch; }
  .msg.error { align-self: stretch; color: #a4231d; }
  .msg.pending { align-self: stretch; color: #888; font-style: italic; }
  .msg.working {
    align-self: stretch; display: flex; align-items: center; gap: 8px;
    color: #888; font-size: 17px;
  }
  .working-dots { display: inline-flex; gap: 3px; }
  .working-dots span {
    width: 6px; height: 6px; border-radius: 50%; background: #999;
    animation: working-bounce 1.1s infinite ease-in-out;
  }
  .working-dots span:nth-child(2) { animation-delay: 0.15s; }
  .working-dots span:nth-child(3) { animation-delay: 0.3s; }
  @keyframes working-bounce {
    0%, 80%, 100% { transform: scale(0.6); opacity: 0.4; }
    40% { transform: scale(1); opacity: 1; }
  }
  .working-timer { font-variant-numeric: tabular-nums; }

  /* Thinking / tool-call blocks: what would otherwise only ever print to
     the terminal running this server (see talaria/agent.py's
     EventCallback), shown as small collapsible panels above the reply
     text — the thinking block starts expanded (it streams live) and
     collapses once real reply text starts; tool-call blocks start
     collapsed (their result arrives all at once, not token by token) and
     expand on click. */
  .think-block, .tool-call-block {
    margin-bottom: 8px; font-size: 16px; border: 1px solid rgba(0, 0, 0, 0.08);
    border-radius: 8px; overflow: hidden;
  }
  .think-header, .tool-call-header {
    display: flex; align-items: center; gap: 6px; padding: 6px 10px;
    background: rgba(0, 0, 0, 0.03); color: #666; cursor: pointer; user-select: none;
  }
  .think-toggle, .tool-toggle { display: inline-block; transition: transform 0.15s; font-size: 0.8em; }
  .think-block.expanded .think-toggle, .tool-call-block.expanded .tool-toggle { transform: rotate(90deg); }
  .think-body, .tool-call-body {
    display: none; padding: 8px 10px; font-size: 0.85em; color: #555;
    white-space: pre-wrap; word-wrap: break-word; border-top: 1px solid rgba(0, 0, 0, 0.06);
    max-height: 300px; overflow-y: auto;
  }
  .think-block.expanded .think-body, .tool-call-block.expanded .tool-call-body { display: block; }
  .tool-name { font-family: ui-monospace, monospace; font-weight: 600; }
  .tool-args { color: #888; font-family: ui-monospace, monospace; font-size: 0.85em; }
  .tool-status { margin-left: auto; font-style: italic; color: #999; font-size: 0.85em; }

  .msg code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    background: rgba(0, 0, 0, 0.07); padding: 1px 5px; border-radius: 4px; font-size: 0.9em;
  }
  .msg pre.codeblock {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    background: rgba(0, 0, 0, 0.07); border: 1px solid rgba(0, 0, 0, 0.08);
    border-radius: 8px; padding: 12px 14px; margin: 4px 0;
    white-space: pre; overflow-x: auto; font-size: 0.85em; line-height: 1.5;
  }
  .msg pre.codeblock code { background: none; padding: 0; border-radius: 0; font-size: 1em; }
  .msg .tok-k { color: #a626a4; font-weight: 600; }
  .msg .tok-s { color: #50a14f; }
  .msg .tok-c { color: #a0a1a7; font-style: italic; }
  .msg .tok-n { color: #986801; }
  .msg ul { margin: 4px 0; padding-left: 20px; }
  .msg li { margin: 2px 0; }
  .msg .table-wrap { overflow-x: auto; max-width: 100%; margin: 6px 0; }
  .msg table { border-collapse: collapse; font-size: 0.9em; }
  .msg th, .msg td { border: 1px solid rgba(0, 0, 0, 0.15); padding: 6px 10px; text-align: left; }
  .msg th { font-weight: 600; background: rgba(0, 0, 0, 0.04); }
  .msg h1, .msg h2, .msg h3 { margin: 0.5em 0 0.25em; line-height: 1.3; }
  .msg h1 { font-size: 1.3em; }
  .msg h2 { font-size: 1.15em; }
  .msg h3 { font-size: 1.05em; }
  .msg img, .msg video {
    max-width: 100%; border-radius: 8px; margin: 6px 0; display: block;
    border: 1px solid rgba(0, 0, 0, 0.08);
  }

  form#composer {
    display: flex; gap: 8px; padding: 12px 20px; border-top: 1px solid #ddd;
    background: #fff; flex-shrink: 0;
  }
  #input {
    flex: 1; padding: 10px 12px; border-radius: 8px; border: 1px solid #ccc; font-size: 17.5px;
    font-family: inherit; resize: none; overflow-y: auto; max-height: 200px; line-height: 1.4;
  }
  #send { padding: 10px 18px; border-radius: 8px; border: none; background: #2b6cb0; color: #fff; font-size: 17.5px; cursor: pointer; }
  #send:disabled { opacity: 0.5; cursor: default; }
  #send.stop { background: #a4231d; }

  :where(html[data-theme="dark"]) {
    body { background: #17181c; color: #e6e6e6; }
    #sidebar { background: #1b1c20; border-color: #2c2d31; }
    #sidebar .meta { color: #999; }
    .meta-alt { color: #777; }
    .sidebar-section-title { color: #888; }
    #role-select, #reset-btn, #open-workspace-btn { background: #24262c; color: #e6e6e6; border-color: #444; }
    .tool-item, .log-item { border-color: #2c2d31; }
    .tool-item .tdesc, .log-item .tdesc { color: #999; }
    .tool-category-header { color: #aaa; }
    .tool-category-header:hover { background: rgba(255, 255, 255, 0.06); }
    .tool-category-count { background: rgba(255, 255, 255, 0.08); color: #888; }
    .confirms-badge { color: #e8a33d; background: rgba(232, 163, 61, 0.15); }
    #mode-desc { color: #999; }
    .mode-group { border-color: #444; }
    .mode-btn { background: #24262c; color: #ccc; border-color: #444; }
    .log-item .tname { color: #999; }
    .chat-item:hover { background: rgba(255, 255, 255, 0.07); }
    .chat-item.active { background: rgba(91, 159, 212, 0.18); }
    .chat-action { color: #999; }
    .chat-action:hover { background: rgba(255, 255, 255, 0.12); color: #eee; }
    .sidebar-section-title a:hover { color: #5a9fd4; }
    #usage-box { color: #aaa; }
    form#composer { background: #1f2126; border-color: #333; }
    #input { background: #24262c; color: #e6e6e6; border-color: #444; }
    .msg code { background: rgba(255, 255, 255, 0.12); }
    .msg pre.codeblock { background: rgba(255, 255, 255, 0.06); border-color: rgba(255, 255, 255, 0.1); }
    .msg .tok-k { color: #c678dd; }
    .msg .tok-s { color: #98c379; }
    .msg .tok-c { color: #7f848e; }
    .msg .tok-n { color: #d19a66; }
    .msg th, .msg td { border-color: rgba(255, 255, 255, 0.15); }
    .msg th { background: rgba(255, 255, 255, 0.06); }
    .msg img, .msg video { border-color: rgba(255, 255, 255, 0.12); }
    .think-block, .tool-call-block { border-color: rgba(255, 255, 255, 0.1); }
    .think-header, .tool-call-header { background: rgba(255, 255, 255, 0.04); color: #aaa; }
    .think-body, .tool-call-body { color: #bbb; border-top-color: rgba(255, 255, 255, 0.08); }
    .tool-args, .tool-status { color: #888; }
  }
</style>
<link rel="stylesheet" href="/static/studio.css">
<script defer src="/static/studio.js"></script>
<link rel="stylesheet" href="/static/workspace.css">
<script defer src="/static/workspace.js"></script>
</head>
<body>
<div id="sidebar">
  <div class="brand">
    <img class="brand-logo" src="{{ logo_src }}" alt="">
    <h1>Talaria</h1>
  </div>
  <a id="new-chat-btn" href="#" title="Start a new chat, separate from the current one">＋  Новый чат</a>
  <nav id="navigation" aria-label="Разделы">
    <button data-page="chat" aria-pressed="true"><svg viewBox="0 0 24 24"><path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2ZM8 9h8M8 13h5"/></svg>Диалоги</button>
    <button data-page="learn"><svg viewBox="0 0 24 24"><path d="m2 9 10-5 10 5-10 5L2 9Zm4 2v6q6 5 12 0v-6m4-2v7"/></svg>Обучение</button>
    <button data-page="tools"><svg viewBox="0 0 24 24"><path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 17h6m-3-3v6"/></svg>Инструменты</button>
    <button data-page="activity"><svg viewBox="0 0 24 24"><path d="M2 12h5l3-9 4 18 3-9h5"/></svg>Активность</button>
    {% for key, label, icon in [('overview','Обзор','M3 3h7v7H3zM14 3h7v4h-7zM3 14h7v7H3zM14 11h7v10h-7z'),('models','Модели','M12 2 2 7l10 5 10-5-10-5ZM2 12l10 5 10-5M2 17l10 5 10-5'),('knowledge','Знания','M12 6Q7 2 2 5v14q5-3 10 0 5-3 10 0V5q-5-3-10 1v13'),('research','Исследования','M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6'),('automation','Автоматизация','M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6v6l4 2'),('preferences-page','Настройки','M3 6h18M3 12h18M3 18h18M8 4v4m8 2v4m-7 2v4')] %}
    <button data-page="{{ key }}"><svg viewBox="0 0 24 24"><path d="{{ icon }}"/></svg>{{ label }}</button>
    {% endfor %}
  </nav>
  <div class="sidebar-section">
    <div class="sidebar-section-title">
      История
    </div>
    <label class="history-filter"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/></svg><input id="chat-filter" type="search" placeholder="Найти диалог" aria-label="Найти диалог" autocomplete="off"><kbd>Ctrl K</kbd></label>
    <div id="chats-list">Загрузка…</div>
    <div hidden id="no-chats" role="status">Нет совпадений</div>
  </div>
  <details id="preferences"><summary>Рабочая область</summary>
  <div class="sidebar-section">
    <button id="reset-btn" type="button" title="Clears this chat's messages without deleting the chat itself">Очистить диалог</button>
    <button id="open-workspace-btn" type="button" title="Opens the workspace folder on the machine running this server">Открыть рабочую папку</button>
  </div>
  </details>
  <div id="activity-content">
  <div class="sidebar-section">
    <div class="sidebar-section-title">Расход токенов</div>
    <div id="usage-box">Загрузка…</div>
  </div>
  <div class="sidebar-section" id="activity-section" hidden>
    <div class="sidebar-section-title">В работе</div>
    <div id="activity-list"></div>
  </div>
  <div class="sidebar-section">
    <div class="sidebar-section-title">
      Журнал агента
      <a id="autonomous-log-refresh" href="#" title="Reload — this updates outside the web UI's own requests">&#8635;</a>
    </div>
    <div id="autonomous-log">Загрузка…</div>
  </div>
  <div class="sidebar-section">
    <div class="sidebar-section-title">
      Расписание
      <a id="cron-refresh" href="#" title="Reload — jobs can be added/changed from chat (cron_add etc.) or by the scheduler firing them">&#8635;</a>
    </div>
    <div id="cron-list">Загрузка…</div>
  </div>
  </div>
  <div class="sidebar-section sidebar-tools">
    <div class="sidebar-section-title">Tools</div>
    <div id="tools-list">Загрузка…</div>
  </div>
</div>
<div id="sidebar-resizer"></div>
<div id="main">
  <header id="topbar"><button id="toggle-nav" aria-label="Меню" aria-controls="sidebar">☰</button><strong id="page-title">Диалоги</strong><button id="show-files" title="Документы и результаты" aria-label="Документы и результаты">Файлы</button><button id="theme" aria-label="Переключить тему"><svg viewBox="0 0 24 24" aria-hidden="true"><path class="moon" d="M21 13A9 9 0 1 1 11 3a8 8 0 0 0 10 10Z"/><path class="sun" d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0"/></svg></button></header>
  <div id="messages"><div id="messages-inner"></div>
    <section id="welcome"><div class="symbol" aria-hidden="true">✳</div><h2>С чего начнём?</h2>
    <p>Задайте вопрос или выберите задачу для Talaria.</p>
    <div class="starters">
      <button data-start="Составь план исследования по теме: "><b>Исследовать ↗</b>Сравнить источники и факты</button>
      <button data-start="Помоги разобрать документ: "><b>Разобрать файл ↗</b>Извлечь главное из документа</button>
      <button data-start="Предложи план автоматизации для задачи: "><b>Автоматизировать ↗</b>Спланировать рабочий процесс</button>
    </div></section>
  </div>
  <section id="panel" hidden><div class="sheet" id="learn" hidden></div>
    <div class="sheet" id="tools" hidden><h2>Инструменты</h2><input type="search" id="find-tool" placeholder="Поиск по названию или описанию" aria-label="Поиск инструментов"></div>
    {% for key in ['overview','models','knowledge','research','automation','preferences-page'] %}<div class="sheet" id="{{ key }}" hidden></div>{% endfor %}
    <div class="sheet" id="activity" hidden><h2>Активность</h2></div>
  </section>
  <form id="composer">
    <div id="steps" aria-live="polite" hidden></div>
    <div id="attachments"></div>
    <div id="perf" aria-live="polite"></div>
    <textarea id="input" placeholder="Сообщение для Talaria…" aria-label="Сообщение" rows="1"></textarea>
    <div id="command-row">
      <button type="button" id="attach" title="Прикрепить файл" aria-label="Прикрепить файл">＋</button>
      <input type="file" multiple hidden id="pick-files" accept=".pdf,.png,.jpg,.jpeg,.gif,.webp,.txt,.md,.csv,.docx,.xlsx,.json">
      <div id="agent-controls">
        <details class="picker" id="model-picker" name="agent-settings">
          <summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 2 7.5 12 13l10-5.5L12 2ZM2 12l10 5.5L22 12M2 16.5 12 22l10-5.5"/></svg><span id="model-value">Модель</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg></summary>
          <div class="options">
            <label for="backend">Модель чата</label>
            <select id="backend" style="width:100%">
              {% for key, label in models.items() %}
              <option value="{{ key }}" {% if key == provider_name %}selected{% endif %}>{{ key }} · {{ label }}</option>
              {% endfor %}
            </select>
            {% if 'unsloth' in models %}
            <div id="studio-panel" style="margin:10px 0">
              <button id="probe-studio" type="button">Проверить Unsloth ↻</button>
              <div class="meta-alt" role="status" id="studio-state"></div>
              <select aria-label="Unsloth model" id="studio-id" style="width:100%"><option value="">Из настроек</option></select>
            </div>
            {% endif %}
            <div class="meta-alt">Фоновые задачи: {{ provider_name }} · {{ model_name }}</div>
            {% if alt_provider_name %}
            <div class="meta-alt" title="also configured">Также доступно: {{ alt_provider_name }} &middot; {{ alt_model_name }}</div>
            {% endif %}
          </div>
        </details>
        <details class="picker" id="role-picker" name="agent-settings">
          <summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 21v-2a6 6 0 0 0-6-6h-4a6 6 0 0 0-6 6v2M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0"/></svg><span id="role-value">Роль</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg></summary>
          <div class="options">
            <label for="role-select">Роль в этом диалоге</label>
            <select id="role-select">
              {% for name, info in roles.items() %}
              <option value="{{ name }}" {% if name == role %}selected{% endif %}>{{ {'assistant':'Ассистент','researcher':'Исследователь','coder':'Программист','analyst':'Аналитик'}.get(name,name) }}</option>
              {% endfor %}
            </select>
          </div>
        </details>
        <details class="picker" id="access-picker" name="agent-settings">
          <summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 4 5v6q0 7 8 11 8-4 8-11V5ZM8.5 12l2.5 2.5 4.5-5"/></svg><span id="access-value">Доступ</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg></summary>
          <div class="options">
            <div class="sidebar-section-title">Доступ · для всех диалогов</div>
            <div class="mode-group" title="Подтверждения для браузерного чата появляются в этом окне. В CLI — в терминале.">
              <button type="button" class="mode-btn" data-mode="safe">Safe</button>
              <button type="button" class="mode-btn" data-mode="extreme">Extreme</button>
              <button type="button" class="mode-btn" data-mode="mega">Mega Extreme</button>
            </div>
            <div id="mode-desc" class="tdesc">Загрузка режима доступа…</div>
          </div>
        </details>
      </div>
      <button id="send" type="submit" aria-label="Отправить" title="Отправить (Enter)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20V4m-7 7 7-7 7 7"/></svg>
      </button>
    </div>
  </form>
</div>
<aside id="drawer" hidden><button class="close" aria-label="Закрыть">×</button><h2>Файлы</h2><div id="file-results"></div></aside>
<dialog id="preview"><button class="close" aria-label="Закрыть">×</button><div id="preview-body"></div></dialog>
<dialog id="approval"><h2>Запрос разрешения</h2><p></p><pre></pre><strong></strong><input autocomplete="off" placeholder="Введите фразу из предупреждения"><footer><button id="deny" autofocus>Отклонить</button><button id="allow">Разрешить</button></footer></dialog>
<div id="notice" role="status" hidden></div>
<script>
const studioPanel = document.getElementById('studio-panel');
if (studioPanel) {
  const providerSelect = document.getElementById('backend');
  const probe = document.getElementById('probe-studio');
  const modelSelect = document.getElementById('studio-id');
  const message = document.getElementById('studio-state');
  async function refreshStudio() {
    if (probe.disabled) return;
    probe.disabled = true;
    message.textContent = 'Проверка…';
    try {
      const res = await fetch('/api/unsloth/models', {cache:'no-store'});
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      const previous = modelSelect.value;
      modelSelect.length = 1;
      for (const m of data.models) {
        const label = m.loaded === true ? '● ' : m.loaded === false ? '○ ' : '';
        modelSelect.add(new Option(label + m.id, m.id));
      }
      const loaded = data.models.filter(m => m.loaded === true);
      if (data.models.some(m => m.id === previous)) modelSelect.value = previous;
      else if (!previous && loaded.length === 1 && data.auto) modelSelect.value = loaded[0].id;
      message.textContent = `API доступен · моделей: ${data.models.length} · ${data.ms} мс` +
        (previous && !modelSelect.value ? ' · выбор сброшен' : '');
    } catch (err) { message.textContent = 'API недоступен: ' + err.message; }
    finally { probe.disabled = false; document.dispatchEvent(new Event('talaria:settings')); }
  }
  probe.onclick = refreshStudio;
  function toggleStudio() {
    studioPanel.hidden = providerSelect.value !== 'unsloth';
    if (!studioPanel.hidden) refreshStudio();
  }
  providerSelect.addEventListener('change', toggleStudio);
  toggleStudio();
}
const messagesEl = document.getElementById("messages-inner");
const scrollEl = document.getElementById("messages");
const form = document.getElementById("composer");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");
const chatsList = document.getElementById("chats-list");
const newChatBtn = document.getElementById("new-chat-btn");
const roleSelect = document.getElementById("role-select");
const resetBtn = document.getElementById("reset-btn");
const openWorkspaceBtn = document.getElementById("open-workspace-btn");
const toolsList = document.getElementById("tools-list");
const usageBox = document.getElementById("usage-box");
const activitySection = document.getElementById("activity-section");
const activityList = document.getElementById("activity-list");
const autonomousLog = document.getElementById("autonomous-log");
const autonomousLogRefresh = document.getElementById("autonomous-log-refresh");
const cronList = document.getElementById("cron-list");
const cronRefresh = document.getElementById("cron-refresh");
const sidebar = document.getElementById("sidebar");
const sidebarResizer = document.getElementById("sidebar-resizer");
const modeBtns = Array.from(document.querySelectorAll(".mode-btn"));
const modeDesc = document.getElementById("mode-desc");

function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// escapeHtml (above) leaves quotes alone — fine for element content, but
// an href built from unescaped input could smuggle in a quote and break
// out of the attribute (e.g. a URL containing '" onmouseover="...').
// Only used for values embedded inside an attribute, never for content.
function escapeAttr(s) {
  return s.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// A compact one-line preview of a tool call's arguments for the tool-call
// header — e.g. web_search(query: "talaria greek mythology"). Mirrors
// _format_tool_call() in talaria/agent.py (same truncation length), which
// formats the same call for the terminal log.
function formatToolArgs(input) {
  if (!input || typeof input !== "object") return "";
  const parts = Object.entries(input).map(([k, v]) => {
    let s = JSON.stringify(v);
    if (s && s.length > 80) s = s.slice(0, 77) + "...";
    return k + ": " + s;
  });
  return parts.length ? "(" + parts.join(", ") + ")" : "";
}

// Best-effort token coloring for Python fenced code blocks. Runs on text
// that is already HTML-escaped, in one pass so a keyword inside a string
// or comment can't get colored twice. Any other/unknown language is left
// as plain (but still monospaced/boxed) text rather than mis-highlighted.
function highlightCode(code, lang) {
  const l = (lang || "").toLowerCase();
  if (l && l !== "python" && l !== "py") return code;
  const pattern =
    /(#[^\n]*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')|\b(False|None|True|and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield)\b|\b(\d+\.?\d*)\b/g;
  return code.replace(pattern, (m, comment, str, kw, num) => {
    if (comment) return '<span class="tok-c">' + comment + "</span>";
    if (str) return '<span class="tok-s">' + str + "</span>";
    if (kw) return '<span class="tok-k">' + kw + "</span>";
    if (num) return '<span class="tok-n">' + num + "</span>";
    return m;
  });
}

// Turns one GFM-style pipe table (header row + |---|---| separator row +
// zero or more data rows, already split apart by the caller) into a real
// <table>. The separator row may carry alignment markers (:---, :---:,
// ---:), reflected as a text-align style on the matching column.
function renderTable(block) {
  const lines = block.split("\n").filter((l) => l.trim() !== "");
  if (lines.length < 2) return null;

  const splitRow = (line) => {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  };

  const header = splitRow(lines[0]);
  const aligns = splitRow(lines[1]).map((c) => {
    const left = c.startsWith(":");
    const right = c.endsWith(":");
    if (left && right) return "center";
    if (right) return "right";
    if (left) return "left";
    return "";
  });
  const dataRows = lines.slice(2).map(splitRow);

  const cell = (tag, c, i) =>
    "<" + tag + (aligns[i] ? ' style="text-align:' + aligns[i] + '"' : "") + ">" + c + "</" + tag + ">";

  let html = "<table><thead><tr>";
  html += header.map((c, i) => cell("th", c, i)).join("");
  html += "</tr></thead>";
  if (dataRows.length) {
    html += "<tbody>";
    html += dataRows.map((row) => "<tr>" + row.map((c, i) => cell("td", c, i)).join("") + "</tr>").join("");
    html += "</tbody>";
  }
  html += "</table>";
  return '<div class="table-wrap">' + html + "</div>";
}

const VIDEO_EXTENSIONS = new Set(["mp4", "webm", "ogg", "mov"]);

// A relative path (from the model's own workspace-relative filenames)
// resolves against the /workspace-file/ route below; an http(s)/data URL
// is used as-is. Segments are encoded individually so a path with a
// subdirectory still works ("/" itself must survive unencoded).
function resolveMediaSrc(src) {
  if (/^(https?:|data:)/i.test(src)) return src;
  const clean = src.replace(/^\.?\//, "");
  return "/workspace-file/" + clean.split("/").map(encodeURIComponent).join("/");
}

function renderMedia(alt, src) {
  const url = resolveMediaSrc(src);
  const ext = (src.split(".").pop() || "").toLowerCase();
  if (VIDEO_EXTENSIONS.has(ext)) {
    return '<video controls src="' + url + '">' + alt + "</video>";
  }
  return '<img src="' + url + '" alt="' + alt + '" loading="lazy">';
}

// Small, dependency-free renderer for the subset of Markdown models
// actually use in replies: headings, inline/fenced code, bold, italic,
// tables, images/videos, and "- " bullet lists. Input is HTML-escaped
// first, so nothing the model writes can inject markup — the only tags
// produced come from here.
function renderMarkdown(text) {
  let html = escapeHtml(text);

  // Fenced ```lang ... ``` blocks are pulled out into placeholders before
  // any other transform runs, so bold/italic/heading regexes below can't
  // reach into code and mangle it. Restored as real <pre><code> at the end.
  const codeBlocks = [];
  html = html.replace(/```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    code = code.replace(/\n$/, "");
    const idx = codeBlocks.length;
    codeBlocks.push("<pre class=\"codeblock\"><code>" + highlightCode(code, lang) + "</code></pre>");
    return " CB" + idx + " ";
  });

  html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  html = html.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, src) => renderMedia(alt, src));

  // Links — both `[text](url)` and bare URLs the model just pasted
  // in-line. Each is pulled into a placeholder (like the code blocks
  // above) as soon as it's built, so the bare-URL pass below can't reach
  // back into an href/text an earlier match already produced, and so
  // neither pass can be confused by a URL appearing inside link text.
  // Scheme is restricted to http(s)/mailto by the regexes themselves —
  // nothing else (e.g. javascript:) can ever reach an href here.
  //
  // The placeholder marker is built at runtime via String.fromCharCode
  // rather than written as a literal escape in this source, so this .py
  // file never has to carry a raw control byte itself.
  const LK_MARK = String.fromCharCode(0);
  const links = [];
  const pushLink = (text, href) => {
    const idx = links.length;
    links.push(
      '<a href="' + escapeAttr(href) + '" target="_blank" rel="noopener noreferrer">' + text + "</a>"
    );
    return LK_MARK + "LK" + idx + LK_MARK;
  };
  html = html.replace(
    /\[([^\]]*)\]\(((?:https?:\/\/|mailto:)[^)\s]+)\)/g,
    (_, text, href) => pushLink(text || href, href)
  );
  html = html.replace(/\bhttps?:\/\/[^\s<]+/g, (url) => {
    // Trailing punctuation is more often sentence punctuation than part
    // of the URL (e.g. "see https://x.com." at the end of a sentence).
    const m = url.match(/^(.*?)([.,;:!?)\]]*)$/);
    const clean = m[1];
    const trail = m[2];
    return clean ? pushLink(clean, clean) + trail : url;
  });

  html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  html = html.replace(
    /(^|\n)(\|[^\n]*\|[ \t]*\n\|[ \t:|-]+\|[ \t]*\n(?:\|[^\n]*\|[ \t]*(?:\n|$))*)/g,
    (match, pre, block) => {
      const rendered = renderTable(block);
      return rendered ? pre + rendered : match;
    }
  );
  html = html.replace(/(^|\n)### (.*)/g, (_, pre, t) => pre + "<h3>" + t + "</h3>");
  html = html.replace(/(^|\n)## (.*)/g, (_, pre, t) => pre + "<h2>" + t + "</h2>");
  html = html.replace(/(^|\n)# (.*)/g, (_, pre, t) => pre + "<h1>" + t + "</h1>");
  html = html.replace(/(^|\n)((?:- .*(?:\n|$))+)/g, (_, pre, block) => {
    const items = block.replace(/\n$/, "").split("\n")
      .map((l) => "<li>" + l.replace(/^- /, "") + "</li>").join("");
    return pre + "<ul>" + items + "</ul>";
  });
  html = html.replace(/\n/g, "<br>");
  html = html.replace(/ CB(\d+) /g, (_, i) => codeBlocks[Number(i)]);
  html = html.replace(new RegExp(LK_MARK + "LK(\\d+)" + LK_MARK, "g"), (_, i) => links[Number(i)]);
  return html;
}

// Drag the strip between the sidebar and the chat to resize it — the wider
// sidebar text (see CSS) needs more room to stay readable, so this is a
// user preference rather than a fixed width. Persisted per-browser.
(function initSidebarResize() {
  try {
    const saved = localStorage.getItem("talaria-sidebar-width");
    if (saved) sidebar.style.width = saved + "px";
  } catch (e) {}

  let dragging = false;
  sidebarResizer.addEventListener("mousedown", (e) => {
    dragging = true;
    sidebarResizer.classList.add("dragging");
    document.body.style.userSelect = "none";
    e.preventDefault();
  });
  document.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const w = Math.min(560, Math.max(220, e.clientX));
    sidebar.style.width = w + "px";
  });
  document.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    sidebarResizer.classList.remove("dragging");
    document.body.style.userSelect = "";
    try {
      localStorage.setItem("talaria-sidebar-width", parseInt(sidebar.style.width, 10));
    } catch (e) {}
  });
})();

// Grows the composer textarea to fit what's typed (up to the CSS
// max-height, beyond which it scrolls internally instead), and shrinks it
// back down as text is deleted — so a long pasted message stays fully
// visible instead of scrolling inside a single fixed-height line.
function autoGrowInput() {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
}
input.addEventListener("input", autoGrowInput);

// Enter sends the message (like a normal chat input); Shift+Enter inserts
// a literal newline instead, since a plain <textarea> would otherwise
// just add a newline on every Enter and never submit.
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    form.requestSubmit();
  }
});

function isNearBottom() {
  return scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 80;
}

function addMessage(text, cls, renderMd, forceScroll) {
  const div = document.createElement("div");
  div.className = "msg " + cls;
  if (renderMd) {
    div.innerHTML = renderMarkdown(text);
  } else {
    div.textContent = text;
  }
  messagesEl.appendChild(div);
  if (forceScroll !== false) {
    scrollEl.scrollTop = scrollEl.scrollHeight;
  }
  return div;
}

let generating = false;
let stopRequested = false;
let genStartTime = 0;
let genTimerInterval = null;
let workingDiv = null;

function formatElapsed(seconds) {
  if (seconds < 60) return seconds + "s";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

// Shared by an actual send and by noticing on page load that a reply kicked
// off before a reload is still running server-side (see checkOngoingGeneration)
// — both cases show the same "Thinking…" bubble + live timer and lock the
// composer the same way.
function startWorkingIndicator() {
  input.disabled = true;
  document.querySelectorAll(".picker").forEach(p => p.open = false);
  document.getElementById("agent-controls").inert = true;
  generating = true;
  sendBtn.classList.add("stop");
  sendBtn.title = 'Остановить';
  sendBtn.setAttribute('aria-label', 'Остановить');

  genStartTime = Date.now();
  workingDiv = addMessage("", "working", false, true);
  workingDiv.innerHTML =
    '<span class="working-dots"><span></span><span></span><span></span></span>' +
    '<span class="working-timer">Thinking… 0s</span>';
  genTimerInterval = setInterval(() => {
    const timerEl = workingDiv ? workingDiv.querySelector(".working-timer") : null;
    if (!timerEl) {
      clearInterval(genTimerInterval);
      return;
    }
    const elapsed = Math.floor((Date.now() - genStartTime) / 1000);
    timerEl.textContent = "Thinking… " + formatElapsed(elapsed);
  }, 500);
}

function stopWorkingIndicator() {
  clearInterval(genTimerInterval);
  if (workingDiv) { workingDiv.remove(); workingDiv = null; }
  input.disabled = false;
  document.getElementById("agent-controls").inert = false;
  generating = false;
  sendBtn.title = 'Отправить (Enter)';
  sendBtn.setAttribute('aria-label', 'Отправить');
  sendBtn.classList.remove("stop");
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();

  // While a reply is generating, the Send button turns into Stop — a
  // submit at that point (click or Enter) means "cancel", not "send".
  if (generating) {
    stopRequested = true;
    sendBtn.disabled = true;
    try {
      await fetch("/api/chat/stop", { method: "POST" });
    } finally {
      sendBtn.disabled = false;
    }
    return;
  }

  const text = window.studioChat?.message(input.value.trim()) ?? input.value.trim();
  if (!text || roleSelect.disabled) return;
  const backend = document.getElementById('backend').value;
  if (backend !== 'unsloth' && document.querySelector('#backend option[value="unsloth"]') &&
      !confirm('Отправить историю чата, заметки и результаты инструментов провайдеру ' + backend + '?')) return;
  window.studioChat?.begin();
  addMessage(text, "user");
  input.value = "";
  autoGrowInput();
  stopRequested = false;
  startWorkingIndicator();

  // One assistant turn can carry, in order: a thinking block, zero or more
  // tool-call blocks, then the final reply text — all three are things
  // that used to only ever print to this server's own terminal (see
  // talaria/agent.py's EventCallback). turnDiv is created lazily on
  // whichever of those happens first, replacing the working indicator.
  let turnDiv = null;
  let thinkBlock = null;
  let thinkBody = null;
  let thinkText = "";
  const toolBlocksById = new Map();
  let replyDiv = null;
  let fullText = "";

  function ensureTurnDiv() {
    if (!turnDiv) {
      if (workingDiv) { workingDiv.remove(); workingDiv = null; }
      turnDiv = document.createElement("div");
      turnDiv.className = "msg assistant";
      messagesEl.appendChild(turnDiv);
    }
    return turnDiv;
  }

  function handleStreamEvent(evt) {
    window.studioChat?.event(evt);
    if (evt.type === 'performance') {
      const panel = document.getElementById('perf');
      if (panel) panel.textContent = `${evt.seconds}s · ${evt.rate ?? '—'} tok/s · tools ${evt.tools}/${evt.total} · input ${evt.input ?? '—'}${evt.capacity ? '/' + evt.capacity : ''} · output ${evt.output ?? '—'}`;
    } else if (evt.type === 'review_retry') {
      const btn = document.createElement('button');
      btn.textContent = 'Проверить повтор: ' + evt.tool;
      btn.onclick = async () => {
        const error = prompt('Проверьте результат и удалите из ошибки конфиденциальные данные:', evt.error);
        if (!error) return;
        const solution = prompt('Что помогло? Укажите проверенное решение. Совпадающая запись обновится:');
        if (!solution) return;
        const response = await fetch('/api/lessons', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({error, solution})});
        if (response.ok) { btn.textContent = 'Урок сохранён'; btn.disabled = true; }
        else alert('Not saved. Check lesson and settings.');
      };
      ensureTurnDiv().appendChild(btn);
    } else if (evt.type === "thinking") {
      ensureTurnDiv();
      if (!thinkBlock) {
        thinkBlock = document.createElement("div");
        thinkBlock.className = "think-block expanded";
        const header = document.createElement("div");
        header.className = "think-header";
        header.innerHTML = '<span class="think-toggle">▸</span> Thinking';
        header.addEventListener("click", () => thinkBlock.classList.toggle("expanded"));
        thinkBody = document.createElement("div");
        thinkBody.className = "think-body";
        thinkBlock.appendChild(header);
        thinkBlock.appendChild(thinkBody);
        turnDiv.appendChild(thinkBlock);
      }
      thinkText += evt.text;
      thinkBody.textContent = thinkText;
    } else if (evt.type === "tool_call") {
      ensureTurnDiv();
      const block = document.createElement("div");
      block.className = "tool-call-block";
      const header = document.createElement("div");
      header.className = "tool-call-header";
      header.innerHTML =
        '<span class="tool-toggle">▸</span> <span class="tool-name">' +
        escapeHtml(evt.name) + "</span>" +
        '<span class="tool-args">' + escapeHtml(formatToolArgs(evt.input)) + "</span>" +
        '<span class="tool-status">running…</span>';
      const body = document.createElement("div");
      body.className = "tool-call-body";
      block.appendChild(header);
      block.appendChild(body);
      header.addEventListener("click", () => block.classList.toggle("expanded"));
      turnDiv.appendChild(block);
      toolBlocksById.set(evt.id, { header, body });
    } else if (evt.type === "tool_result") {
      // Tool calls can now run concurrently (talaria/agent.py), so results
      // don't necessarily arrive in the same order their calls were
      // announced in — match by id (added to the on_event payload for
      // exactly this reason) rather than assuming FIFO order.
      const pending = toolBlocksById.get(evt.id);
      if (pending) {
        const status = pending.header.querySelector(".tool-status");
        if (status) status.remove();
        pending.body.textContent = evt.result;
        toolBlocksById.delete(evt.id);
      }
    } else if (evt.type === "chunk") {
      ensureTurnDiv();
      // The thinking block streamed live while it was happening — once
      // real reply text starts, collapse it out of the way (still there,
      // one click away) instead of leaving two things visibly growing
      // at once.
      if (thinkBlock) thinkBlock.classList.remove("expanded");
      if (!replyDiv) {
        replyDiv = document.createElement("div");
        turnDiv.appendChild(replyDiv);
      }
      fullText += evt.text;
      replyDiv.innerHTML = renderMarkdown(fullText);
    } else if (evt.type === "error") {
      addMessage("Error: " + evt.message, "error");
    }
  }

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Talaria":"studio" },
      body: JSON.stringify({ message: text, provider: backend,
        model: backend === 'unsloth' ? document.getElementById('studio-id').value : '' }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      addMessage("Error: " + (data.error || res.statusText), "error");
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buffer.indexOf("\n")) !== -1) {
        const line = buffer.slice(0, nl);
        buffer = buffer.slice(nl + 1);
        if (!line) continue;
        let evt;
        try {
          evt = JSON.parse(line);
        } catch (parseErr) {
          continue;
        }
        // Only follow the stream to the bottom if the user was already
        // there — lets them scroll up and read older messages while a
        // reply is still being generated, instead of getting yanked back
        // down on every event.
        const wasNearBottom = isNearBottom();
        handleStreamEvent(evt);
        if (wasNearBottom) {
          scrollEl.scrollTop = scrollEl.scrollHeight;
        }
      }
    }
    if (!turnDiv) {
      addMessage("(no response)", "pending");
    } else if (stopRequested) {
      addMessage("(generation stopped)", "pending");
    }
  } catch (err) {
    addMessage("Network error: " + err, "error");
  } finally {
    stopWorkingIndicator();
    window.studioChat?.finish();
    input.focus();
    loadUsage();
    // The chat may have just been auto-titled from this message (if it
    // was the first one) and/or moved to the top of the list (most
    // recently active) — refresh so the sidebar reflects that.
    loadChats();
  }
});

async function loadHistory() {
  const res = await fetch("/api/history");
  const data = await res.json();
  // Idempotent (clears first) — also reused once a resumed generation
  // finishes, to pull in the reply that arrived while this page was gone.
  messagesEl.innerHTML = "";
  for (const turn of data.turns) {
    if (turn.role === "user") {
      addMessage(turn.text, "user", false, false);
    } else {
      addMessage(turn.text, "assistant", true, false);
    }
  }
  scrollEl.scrollTop = scrollEl.scrollHeight;
}

async function loadChats() {
  const res = await fetch("/api/chats");
  const data = await res.json();
  document.dispatchEvent(new CustomEvent('studio:chat',{detail:data.active_id}));
  const active = data.chats.find(c => c.id === data.active_id);
  if (active?.role && !roleSelect.disabled) roleSelect.value = active.role;
  document.dispatchEvent(new Event('talaria:settings'));
  chatsList.innerHTML = "";
  for (const c of data.chats) {
    const item = document.createElement("div");
    item.className = "chat-item" + (c.id === data.active_id ? " active" : "");

    const title = document.createElement("span");
    title.className = "chat-title";
    title.textContent = c.title === 'New chat' ? 'Новый чат' : c.title;
    item.appendChild(title);

    const renameLink = document.createElement("a");
    renameLink.className = "chat-action";
    renameLink.href = "#";
    renameLink.title = "Rename this chat";
    renameLink.textContent = "✎";
    renameLink.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      renameChat(c.id, c.title);
    });
    item.appendChild(renameLink);

    const deleteLink = document.createElement("a");
    deleteLink.className = "chat-action";
    deleteLink.href = "#";
    deleteLink.title = "Delete this chat";
    deleteLink.textContent = "×";
    deleteLink.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      deleteChat(c.id, c.title);
    });
    item.appendChild(deleteLink);

    item.tabIndex = 0;
    item.addEventListener('keydown', e => {
      if (e.target === item && e.key === 'Enter') item.click();
    });
    item.addEventListener("click", () => switchChat(c.id));
    chatsList.appendChild(item);
  }
}

async function switchChat(id) {
  // Switching mid-generation would race the streaming worker's own
  // state["history"]/save at the end of that turn (see the server-side
  // guard on /api/chats/switch) — block it here too, before the request.
  if (generating) return;
  const res = await fetch("/api/chats/switch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    addMessage("Error: " + (data.error || res.statusText), "error");
    return;
  }
  await loadHistory();
  await loadChats();
}

newChatBtn.addEventListener("click", async (e) => {
  e.preventDefault();
  if (generating) return;
  const res = await fetch("/api/chats/new", { method: "POST" });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    addMessage("Error: " + (data.error || res.statusText), "error");
    return;
  }
  await loadHistory();
  await loadChats();
  input.focus();
});

async function renameChat(id, currentTitle) {
  const title = prompt("Rename chat:", currentTitle);
  if (title === null) return;
  const trimmed = title.trim();
  if (!trimmed || trimmed === currentTitle) return;
  await fetch("/api/chats/rename", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, title: trimmed }),
  });
  await loadChats();
}

async function deleteChat(id, title) {
  if (!confirm("Delete chat \"" + title + "\"? This can't be undone.")) return;
  const res = await fetch("/api/chats/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    addMessage("Error: " + (data.error || res.statusText), "error");
    return;
  }
  await loadHistory();
  await loadChats();
}

// A reply kicked off before a reload (or from another tab) keeps running
// server-side regardless — this notices that on load and shows the same
// working indicator a live send would, instead of the page just looking
// idle while the model is still actually working.
async function checkOngoingGeneration() {
  let res;
  try {
    res = await fetch("/api/generating");
  } catch (err) {
    return;
  }
  const data = await res.json();
  if (!data.generating) return;

  stopRequested = false;
  startWorkingIndicator();

  const poll = setInterval(async () => {
    let r;
    try {
      r = await fetch("/api/generating");
    } catch (err) {
      return;
    }
    const d = await r.json();
    if (!d.generating) {
      clearInterval(poll);
      stopWorkingIndicator();
      await loadHistory();
      loadUsage();
      loadChats();
    }
  }, 1000);
}

(async () => {
  await loadHistory();
  await loadChats();
  await checkOngoingGeneration();
})();

async function loadUsage() {
  const res = await fetch("/api/usage");
  const u = await res.json();
  let text = u.total_tokens.toLocaleString() + " tokens (" +
    u.input_tokens.toLocaleString() + " in / " + u.output_tokens.toLocaleString() +
    " out), " + u.calls + " call" + (u.calls === 1 ? "" : "s");
  if (u.estimated_cost !== null) {
    text += " · ≈ $" + u.estimated_cost.toFixed(4);
  }
  if (u.max_tokens) {
    text += " · limit " + u.max_tokens.toLocaleString();
  }
  usageBox.textContent = text;
  usageBox.classList.toggle("over-limit", u.over_limit);
}
loadUsage();

// Formats an ISO-8601 UTC timestamp (as written by talaria.autonomous) in
// the browser's own local time/format, falling back to the raw string if
// parsing fails for some reason.
function formatLogTimestamp(iso) {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString();
}

async function loadAutonomousLog() {
  const res = await fetch("/api/autonomous-log");
  const data = await res.json();
  autonomousLog.innerHTML = "";
  if (!data.entries.length) {
    autonomousLog.textContent = "(no autonomous check-ins yet — see the Autonomous mode section in the README)";
    return;
  }
  // Newest first, capped so an old, huge log doesn't blow up the sidebar.
  for (const e of data.entries.slice(-20).reverse()) {
    const item = document.createElement("div");
    item.className = "log-item";
    const when = document.createElement("div");
    when.className = "tname";
    // goal_focus()'s output is multi-line ("FOCUS: ...\nPriority: ...\n...")
    // — only the first line is worth showing in this compact list.
    const focusLine = (e.focus || "").split("\n")[0];
    when.textContent = formatLogTimestamp(e.ts) + " — " + focusLine;
    const reply = document.createElement("div");
    reply.className = "tdesc";
    reply.textContent = e.reply.length > 400 ? e.reply.slice(0, 400) + "…" : e.reply;
    item.appendChild(when);
    item.appendChild(reply);
    autonomousLog.appendChild(item);
  }
}
loadAutonomousLog();

autonomousLogRefresh.addEventListener("click", (e) => {
  e.preventDefault();
  autonomousLog.textContent = "Загрузка…";
  loadAutonomousLog();
});

// Polled independently of everything else in the sidebar (cron jobs and
// autonomous check-ins can start/finish with nobody watching, between any
// of this page's own requests), so this is the one thing here on its own
// timer rather than only refreshed on load/click.
async function loadActivity() {
  let data;
  try {
    const res = await fetch("/api/activity");
    data = await res.json();
  } catch {
    return; // transient fetch failure — just try again next tick
  }
  activityList.innerHTML = "";
  const items = [];
  if (data.cron) {
    const label = data.cron.name ? data.cron.name + " — " : "";
    items.push("Cron #" + data.cron.id + " " + label + data.cron.schedule + " is running");
  }
  if (data.autonomous) {
    const focusLine = (data.autonomous.focus || "").split("\n")[0];
    items.push("Autonomous check-in in progress" + (focusLine ? " — " + focusLine : ""));
  }
  activitySection.hidden = items.length === 0;
  for (const text of items) {
    const item = document.createElement("div");
    item.className = "log-item";
    item.textContent = text;
    activityList.appendChild(item);
  }
}
loadActivity();
setInterval(loadActivity, 3000);

async function loadCronJobs() {
  const res = await fetch("/api/cron");
  const data = await res.json();
  cronList.innerHTML = "";
  if (!data.jobs.length) {
    cronList.textContent = "(no cron jobs — ask the agent to schedule one with cron_add)";
    return;
  }
  for (const j of data.jobs) {
    const item = document.createElement("div");
    item.className = "log-item";
    const when = document.createElement("div");
    when.className = "tname";
    const label = j.name ? j.name + " — " : "";
    when.textContent = "#" + j.id + " " + label + j.schedule + (j.enabled ? "" : " (disabled)");
    const desc = document.createElement("div");
    desc.className = "tdesc";
    desc.textContent = "last run: " + (j.last_run ? formatLogTimestamp(j.last_run) : "never");
    item.appendChild(when);
    item.appendChild(desc);
    cronList.appendChild(item);
  }
}
loadCronJobs();

cronRefresh.addEventListener("click", (e) => {
  e.preventDefault();
  cronList.textContent = "Загрузка…";
  loadCronJobs();
});

const MODE_DESCRIPTIONS = {
  safe: "Код, команды и установка пакетов требуют подтверждения в чате.",
  extreme: "Код, команды и установка пакетов выполняются без подтверждения.",
  mega: "Без подтверждения выполняются и команды, и установка новых навыков, даже помеченных как рискованные.",
};

// Escalating one-time warnings — only shown going *up* a level (safe →
// extreme, extreme → mega, or a direct safe → mega jump shows both in
// sequence); dropping back down needs no confirmation.
const MODE_WARNINGS = {
  extreme: "В режиме Extreme код модели выполняется с вашими правами в ОС без подтверждения. Продолжить?",
  mega: "В режиме Mega Extreme агент сможет без подтверждения сохранять и загружать даже рискованные навыки. Они смогут выполняться с вашими правами при каждом вызове в дальнейшем. Продолжить?",
};
const MODE_ORDER = ["safe", "extreme", "mega"];

function applyMode(mode) {
  for (const btn of modeBtns) {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  }
  modeDesc.textContent = MODE_DESCRIPTIONS[mode] || "";
  document.dispatchEvent(new Event('talaria:settings'));
}

async function loadSettings() {
  const res = await fetch("/api/settings");
  const data = await res.json();
  applyMode(data.mode);
}
loadSettings();

for (const btn of modeBtns) {
  btn.addEventListener("click", async () => {
    const current = modeBtns.find((b) => b.classList.contains("active"));
    const from = current ? current.dataset.mode : "safe";
    const to = btn.dataset.mode;
    if (to === from) return;

    // Confirm every warning level strictly between `from` and `to` (in
    // order), not just the destination — a direct safe -> mega jump must
    // not skip the extreme warning on the way past it.
    for (const level of MODE_ORDER.slice(MODE_ORDER.indexOf(from) + 1, MODE_ORDER.indexOf(to) + 1)) {
      if (MODE_WARNINGS[level] && !confirm(MODE_WARNINGS[level])) {
        return;
      }
    }

    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: to }),
    });
    const data = await res.json();
    applyMode(data.mode);
  });
}

// The system-prompt description is often a full paragraph (run_shell's
// is 500+ chars) - useful for the model, too dense for a sidebar line.
// Shown truncated to roughly the first sentence; the full text is still
// one hover away via the item's title attribute.
function shortToolDesc(desc) {
  const cut = desc.indexOf(". ");
  if (cut !== -1 && cut < 100) return desc.slice(0, cut + 1);
  return desc.length > 100 ? desc.slice(0, 97) + "…" : desc;
}

async function loadTools() {
  const res = await fetch("/api/tools");
  const data = await res.json();
  toolsList.innerHTML = "";
  for (const cat of data.categories) {
    const block = document.createElement("div");
    block.className = "tool-category";

    const header = document.createElement("div");
    header.className = "tool-category-header";
    header.innerHTML =
      '<span class="tool-toggle">▸</span> ' + cat.name +
      '<span class="tool-category-count">' + cat.tools.length + "</span>";
    header.addEventListener("click", () => block.classList.toggle("expanded"));

    const body = document.createElement("div");
    body.className = "tool-category-body";
    for (const t of cat.tools) {
      const item = document.createElement("div");
      item.className = "tool-item";
      item.dataset.tool = t.name;
      item.title = t.description;

      const name = document.createElement("div");
      name.className = "tname";
      name.textContent = t.name;
      if (t.confirms) {
        const badge = document.createElement("span");
        badge.className = "confirms-badge";
        badge.textContent = "confirms";
        badge.title = "Подтверждение в окне чата при активном безопасном режиме.";
        name.appendChild(badge);
      }

      const desc = document.createElement("div");
      desc.className = "tdesc";
      desc.textContent = shortToolDesc(t.description);

      item.appendChild(name);
      item.appendChild(desc);
      body.appendChild(item);
    }

    block.appendChild(header);
    block.appendChild(body);
    toolsList.appendChild(block);
  }
}
loadTools();

roleSelect.addEventListener("change", async () => {
  roleSelect.disabled = true;
  try {
    const res = await fetch('/api/role', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({role:roleSelect.value})
    });
    if (!res.ok) throw Error();
    roleSelect.value = (await res.json()).current;
  } catch {
    addMessage('Не удалось сохранить роль.', 'error');
    roleSelect.disabled = false;
    await loadChats();
  } finally {
    roleSelect.disabled = false;
    document.dispatchEvent(new Event('talaria:settings'));
  }
});

resetBtn.addEventListener("click", async () => {
  await fetch("/api/reset", { method: "POST" });
  messagesEl.innerHTML = "";
  addMessage("(history cleared)", "pending");
});

openWorkspaceBtn.addEventListener("click", async () => {
  openWorkspaceBtn.disabled = true;
  try {
    const res = await fetch("/api/open-workspace", { method: "POST" });
    const data = await res.json();
    if (!data.ok) {
      addMessage("Could not open workspace folder: " + data.error, "error");
    }
  } catch (err) {
    addMessage("Network error: " + err, "error");
  } finally {
    openWorkspaceBtn.disabled = false;
  }
});
</script>
</body>
</html>
"""


def create_app(config: Config) -> Flask:
    app = Flask(__name__)

    provider = make_provider(config)
    usage = UsageTracker(
        max_tokens=config.max_session_tokens,
        input_price_per_m=config.token_price_input_per_m,
        output_price_per_m=config.token_price_output_per_m,
    )
    default_role = config.default_role if config.default_role in ROLES else DEFAULT_ROLE

    # Multiple independent chats (talaria/chats.py), each with its own
    # history file under WORKSPACE_DIR/chats/ — the first run migrates
    # whatever was in the old single MEMORY_FILE into one chat instead of
    # discarding it, rather than silently losing existing history.
    existing_chats = chat_store.list_chats(config.workspace_dir)
    if not existing_chats:
        legacy_history = load_history(config.memory_file)
        first_chat = chat_store.create_chat(
            config.workspace_dir, title="Imported chat" if legacy_history else "New chat",
            role=default_role,
        )
        if legacy_history:
            save_history(chat_store.history_path(config.workspace_dir, first_chat["id"]), legacy_history)
        existing_chats = [first_chat]
    active_chat = existing_chats[0]
    active_chat_id = active_chat["id"]
    active_role = active_chat.get("role")
    if active_role not in ROLES:
        active_role = default_role

    state = {
        # Each chat remembers its own role (talaria/chats.py) — this is
        # just which one is currently loaded, kept in sync by _switch_chat
        # below and by the /api/role handler writing back to the active
        # chat's own stored role, not a single global setting.
        "role": active_role,
        "chat_id": active_chat_id,
        "history": compact_history(
            load_history(chat_store.history_path(config.workspace_dir, active_chat_id)),
            config.max_history_turns,
        ),
        "cancel_event": None,
        # Safe (default, from .env): run_python/run_shell/install_package
        # ask for a y/N confirmation in the terminal. Extreme: that prompt is
        # skipped. Mega Extreme: propose_skill's own separate confirmation
        # (including its harder RISKY-verdict gate) is skipped too — that
        # one was never tied to Safe/Extreme, since permanently adding a
        # new capability is a bigger decision than one run_python call.
        # Callables (not the mode string itself) are handed to build_tools
        # / make_propose_skill_tool so flipping this via the sidebar takes
        # effect on the next tool call, with no rebuild/restart.
        "mode": "safe" if config.confirm_code_exec else "extreme",
    }
    models = {config.provider: config.claude_model if config.provider == 'claude' else config.openai_compat_model}
    if config.unsloth_api_key and config.unsloth_base_url and config.unsloth_model:
        models['unsloth'] = config.unsloth_model
    if config.claude_api_key:
        models['claude'] = config.claude_model
    if config.openai_compat_api_key:
        models['openai_compat'] = config.openai_compat_model

    def build_agent(cfg, backend):
        tools = build_tools(
            cfg, backend, usage=usage, confirm_code_exec=lambda: state["mode"] == "safe"
        )
        instance = Agent(
            backend, tools, system=build_system(state["role"], cfg.notes_file),
            tool_limit=cfg.unsloth_tool_limit if cfg.provider == 'unsloth' else 0,
            experience=(cfg.workspace_dir, cfg.provider, getattr(backend, 'model', models[cfg.provider])) if cfg.experience_log else None,
            monitor=cfg.provider == 'unsloth', context_tokens=cfg.unsloth_context_tokens,
            max_turns=cfg.max_turns, usage=usage, recall_tool_errors=cfg.recall_tool_errors,
        )
        instance.add_tools([
            make_propose_skill_tool(
                backend, cfg.skills_dir, instance, usage=usage,
                require_confirmation=lambda: state["mode"] != "mega",
            )
        ])
        return instance

    def _switch_chat_proxy(chat_id):
        _switch_chat(chat_id)

    agent = build_agent(config, provider)
    agents = {config.provider: agent}

    discovered = {}
    probe_lock = threading.Lock()

    @app.get('/api/unsloth/models')
    def studio_models():
        nonlocal discovered
        import time
        if 'unsloth' not in models:
            return jsonify(error='Unsloth not configured'), 404
        with probe_lock:
            started = time.monotonic()
            try:
                from talaria.providers.unsloth import UnslothProvider
                client = UnslothProvider(config.unsloth_base_url, config.unsloth_api_key)
                try:
                    discovered = client.discover()
                finally:
                    client.client.close()
            except Exception as exc:
                discovered = {}
                status = getattr(exc, 'status_code', None)
                return jsonify(error='Check Studio API key' if status in (401, 403)
                               else 'Check Studio URL and server'), 502
            return jsonify(models=[dict(id=k, loaded=v) for k, v in discovered.items()],
                           ms=round((time.monotonic()-started)*1000), auto=config.unsloth_model == 'default')

    @app.get('/api/learning')
    def learning():
        from talaria.experience import summary
        return jsonify(enabled=config.experience_log, **summary(config.workspace_dir))

    @app.post('/api/lessons')
    def save_lesson():
        if not config.recall_tool_errors or 'errbook_add' not in agent.tools_by_name or 'errbook_add' in studio.disabled:
            return jsonify(error='Disabled'), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and
                0 < len(data[k].strip()) <= 1000 for k in ('error', 'solution')):
            return jsonify(error='Invalid lesson'), 400
        from talaria.tools.errbook import errbook_add
        result = errbook_add(config.workspace_dir, data['error'], data['solution'])
        return jsonify(result=result), 400 if result.startswith('Error:') else 200

    def selected_agent(key, model):
        # Called under chat_lock. Delegates and skill reviews use the same backend.
        if model and model != config.unsloth_model:
            cfg = replace(config, provider='unsloth', unsloth_model=model)
            if 'override' not in agents or agents['override'].provider.model != model:
                previous = agents.get('override')
                agents['override'] = build_agent(cfg, make_provider(cfg))
                if previous is not None:
                    previous.provider.client.close()
            key = 'override'
        if key not in agents:
            cfg = replace(config, provider=key)
            agents[key] = build_agent(cfg, make_provider(cfg))
        current = agents[key]
        current.system = build_system(state['role'], config.notes_file) + WEB_MEDIA_HINT
        return current
    # Runs jobs scheduled via cron_add for as long as this process stays up
    # — see talaria/cron_scheduler.py for why that's an acceptable
    # limitation at this stage.
    start_cron_scheduler(replace(config), provider, usage)
    background_model = models[config.provider]
    chat_lock = threading.Lock()
    from talaria.studio_api import Studio

    def reset_agents():
        nonlocal discovered
        discovered = {}
        # Leave the original background provider alone. Rebuild chat agents lazily.
        for instance in agents.values():
            client = getattr(instance.provider, 'client', None)
            if instance.provider is not provider and client is not None:
                client.close()
        agents.clear()

    studio = Studio(app, config, state, agent, _switch_chat_proxy, chat_lock, models, usage, reset_agents)

    @app.route("/")
    def index():
        model_name = background_model
        alt_provider_name, alt_model_name = _alt_provider_info(config)
        return render_template_string(
            INDEX_HTML,
            models=models,
            provider_name=config.provider,
            model_name=model_name,
            alt_provider_name=alt_provider_name,
            alt_model_name=alt_model_name,
            role=state["role"],
            roles=ROLES,
            logo_src=_load_logo_data_uri(),
        )

    @app.route("/api/chat", methods=["POST"])
    def chat():
        data = request.get_json(force=True) or {}
        user_input = (data.get("message") or "").strip()
        if not user_input:
            return jsonify({"error": "empty message"}), 400

        key = data.get('provider', config.provider)
        if not isinstance(key, str) or key not in models:
            return jsonify(error='Provider not configured'), 400
        model = data.get('model', '')
        if not isinstance(model, str) or (model and (key != 'unsloth' or model not in discovered)):
            return jsonify(error='Refresh Unsloth models before selecting'), 400
        chat_id = state["chat_id"]
        history = state["history"]
        history_len_before = len(history)
        is_first_message = history_len_before == 0

        print(f"\n[web] you> {user_input}")
        print("[web] talaria> ", end="", flush=True)
        try:
            with chat_lock, studio.interactive(None, None, False):
                reply = selected_agent(key, model).run(user_input, history=history)
        except Exception as e:
            del history[history_len_before:]
            print(f"\n[web] error: {e}")
            return jsonify({"error": str(e)}), 500
        print()

        state["history"] = compact_history(history, config.max_history_turns)
        save_history(chat_store.history_path(config.workspace_dir, chat_id), state["history"])
        if is_first_message:
            chat_store.rename_chat(config.workspace_dir, chat_id, chat_store.auto_title(user_input))
        else:
            chat_store.touch_chat(config.workspace_dir, chat_id)
        return jsonify({"reply": reply})

    @app.route("/api/chat/stream", methods=["POST"])
    def chat_stream():
        data = request.get_json(force=True) or {}
        user_input = (data.get("message") or "").strip()
        if not user_input:
            return jsonify({"error": "empty message"}), 400

        key = data.get('provider', config.provider)
        if not isinstance(key, str) or key not in models:
            return jsonify(error='Provider not configured'), 400
        model = data.get('model', '')
        if not isinstance(model, str) or (model and (key != 'unsloth' or model not in discovered)):
            return jsonify(error='Refresh Unsloth models before selecting'), 400
        chat_id = state["chat_id"]
        history = state["history"]
        history_len_before = len(history)
        is_first_message = history_len_before == 0

        if state['cancel_event'] is not None:
            return jsonify(error='Остановите текущую генерацию'), 409
        browser = request.headers.get('X-Talaria') == 'studio'
        q: queue.Queue = queue.Queue()
        cancel_event = threading.Event()
        state["cancel_event"] = cancel_event

        # Runs to completion (and always saves/rolls back history) regardless
        # of whether anything is still reading `q` afterwards — the browser
        # tab can be closed or reloaded mid-stream, but the model call it
        # kicked off keeps running server-side either way, so finishing it
        # cleanly can't depend on a client still being attached to consume
        # the stream.
        def worker():
            print(f"\n[web] you> {user_input}")
            print("[web] talaria> ", end="", flush=True)
            try:
                with chat_lock, studio.interactive(q, cancel_event, browser):
                    selected_agent(key, model).run(
                        user_input,
                        history=history,
                        on_chunk=lambda t: q.put(("chunk", {"text": t})),
                        on_event=lambda etype, data: q.put((etype, data)),
                        cancel_event=cancel_event,
                    )
                print()
                state["history"] = compact_history(history, config.max_history_turns)
                save_history(chat_store.history_path(config.workspace_dir, chat_id), state["history"])
                if is_first_message:
                    chat_store.rename_chat(config.workspace_dir, chat_id, chat_store.auto_title(user_input))
                else:
                    chat_store.touch_chat(config.workspace_dir, chat_id)
                state["cancel_event"] = None
                q.put(("done", {}))
            except Exception as e:
                print(f"\n[web] error: {e}")
                del history[history_len_before:]
                state["cancel_event"] = None
                q.put(("error", {"message": str(e)}))

        threading.Thread(target=worker, daemon=True).start()

        # Block for the first event before deciding how to respond: if the
        # very first thing that happens is an error (by far the most common
        # case — bad key, connection refused, etc., all fail before any text
        # streams), we can still return a clean JSON 4xx/5xx instead of
        # starting a 200 stream. Only once something has actually started
        # (a chunk, a thinking delta, a tool call, ...) do we commit to a
        # streaming response.
        first_kind, first_payload = q.get()

        if first_kind == "error":
            return jsonify({"error": first_payload["message"]}), 500

        if first_kind == "done":
            return Response("", mimetype="application/x-ndjson")

        # Newline-delimited JSON: one {"type": ..., ...} object per line, so
        # the browser can tell a reply-text chunk apart from a thinking
        # delta, a tool call, or a tool result — the same things that were
        # previously only ever printed to this server's own terminal (see
        # talaria/agent.py's EventCallback) — instead of just concatenating
        # everything into one plain-text blob.
        def encode(kind, payload):
            return json.dumps({"type": kind, **payload}, ensure_ascii=False) + "\n"

        def generate():
            yield encode(first_kind, first_payload)
            while True:
                kind, payload = q.get()
                if kind in ("error", "done"):
                    if kind == "error":
                        yield encode("error", payload)
                    return
                yield encode(kind, payload)

        return Response(generate(), mimetype="application/x-ndjson")

    @app.route("/api/chat/stop", methods=["POST"])
    def chat_stop():
        cancel_event = state.get("cancel_event")
        if cancel_event is None:
            return jsonify({"ok": False, "error": "nothing is generating"}), 409
        cancel_event.set()
        return jsonify({"ok": True})

    @app.route("/api/generating")
    def generating_endpoint():
        # A reply kicked off from /api/chat/stream keeps running server-side
        # (in its worker thread) even if the page that started it is closed
        # or reloaded — this lets a freshly loaded page notice that and show
        # a working indicator instead of looking like nothing is happening.
        return jsonify({"generating": state.get("cancel_event") is not None})

    @app.route("/api/history")
    def history_endpoint():
        turns = []
        for entry in state["history"]:
            if entry["role"] == "user":
                turns.append({"role": "user", "text": entry["content"]})
            elif entry["role"] == "assistant" and entry.get("content"):
                turns.append({"role": "assistant", "text": entry["content"]})
        return jsonify({"turns": turns})

    @app.route("/api/reset", methods=["POST"])
    def reset():
        if state['cancel_event'] is not None:
            return jsonify(error='Остановите текущую генерацию'), 409
        # Clears the *active* chat's messages without deleting the chat
        # itself — distinct from /api/chats/delete, which removes a chat
        # from the list entirely.
        state["history"] = []
        clear_history(chat_store.history_path(config.workspace_dir, state["chat_id"]))
        return jsonify({"ok": True})

    def _switch_chat(chat_id: str) -> None:
        state["chat_id"] = chat_id
        state["history"] = compact_history(
            load_history(chat_store.history_path(config.workspace_dir, chat_id)),
            config.max_history_turns,
        )
        chat = next((c for c in chat_store.list_chats(config.workspace_dir) if c["id"] == chat_id), None)
        role = chat.get("role") if chat else None
        state["role"] = role if role in ROLES else default_role

    @app.route("/api/chats")
    def chats_endpoint():
        chats = chat_store.list_chats(config.workspace_dir)
        return jsonify({"chats": chats, "active_id": state["chat_id"]})

    @app.route("/api/chats/new", methods=["POST"])
    def chats_new():
        # Switching the active chat while a reply is still streaming would
        # race the worker thread's own state["history"]/save at the end of
        # that turn (see chat_stream's worker) — same reasoning as the
        # switch/delete guards below.
        if state.get("cancel_event") is not None:
            return jsonify({"error": "a reply is still generating"}), 409
        chat = chat_store.create_chat(config.workspace_dir, role=default_role)
        _switch_chat(chat["id"])
        return jsonify(chat)

    @app.route("/api/chats/switch", methods=["POST"])
    def chats_switch():
        if state.get("cancel_event") is not None:
            return jsonify({"error": "a reply is still generating"}), 409
        data = request.get_json(force=True) or {}
        chat_id = data.get("id")
        if not any(c["id"] == chat_id for c in chat_store.list_chats(config.workspace_dir)):
            return jsonify({"error": f"no chat {chat_id!r}"}), 404
        _switch_chat(chat_id)
        return jsonify({"ok": True, "id": chat_id})

    @app.route("/api/chats/rename", methods=["POST"])
    def chats_rename():
        data = request.get_json(force=True) or {}
        chat_id = data.get("id")
        title = (data.get("title") or "").strip()
        if not title:
            return jsonify({"error": "title must not be empty"}), 400
        if not chat_store.rename_chat(config.workspace_dir, chat_id, title):
            return jsonify({"error": f"no chat {chat_id!r}"}), 404
        return jsonify({"ok": True})

    @app.route("/api/chats/delete", methods=["POST"])
    def chats_delete():
        data = request.get_json(force=True) or {}
        chat_id = data.get("id")
        is_active = chat_id == state["chat_id"]
        if is_active and state.get("cancel_event") is not None:
            return jsonify({"error": "a reply is still generating"}), 409
        if not chat_store.delete_chat(config.workspace_dir, chat_id):
            return jsonify({"error": f"no chat {chat_id!r}"}), 404

        remaining = chat_store.list_chats(config.workspace_dir)
        if not is_active:
            return jsonify({"ok": True, "active_id": state["chat_id"]})

        # Deleted the chat we were on — land on the next most-recent one,
        # or start a brand-new chat if that was the last one left, so
        # there's always an active chat to talk in.
        if remaining:
            _switch_chat(remaining[0]["id"])
        else:
            _switch_chat(chat_store.create_chat(config.workspace_dir, role=default_role)["id"])
        return jsonify({"ok": True, "active_id": state["chat_id"]})

    @app.route("/api/autonomous-log")
    def autonomous_log():
        # Written by talaria.autonomous, a separate process — read fresh
        # from disk on every request rather than cached, since it changes
        # outside this server's own request/response cycle.
        path = os.path.join(config.workspace_dir, ".autonomous_log.json")
        entries = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    entries = data
            except Exception:
                entries = []
        return jsonify({"entries": entries})

    @app.route("/api/cron")
    def cron_endpoint():
        # Jobs are also added/edited by the agent itself (cron_add etc.,
        # talaria/tools/cron.py) from any chat turn, not just this
        # process's own scheduler thread — read fresh from disk rather
        # than caching.
        return jsonify({"jobs": load_cron_jobs(config.workspace_dir)})

    @app.route("/api/activity")
    def activity_endpoint():
        # "What's happening right now, unattended" — a cron job firing in
        # this same process (get_active_cron_job reads an in-memory flag
        # set by talaria/cron_scheduler.py), and/or an autonomous check-in
        # in progress in the separate `python -m talaria.autonomous`
        # process (which can only signal this one via a small status file
        # it writes/removes around each run — see talaria/autonomous.py).
        autonomous = None
        status_path = os.path.join(config.workspace_dir, ".autonomous_status.json")
        if os.path.isfile(status_path):
            try:
                with open(status_path, "r", encoding="utf-8") as f:
                    autonomous = json.load(f)
            except Exception:
                autonomous = None
        return jsonify({"cron": get_active_cron_job(), "autonomous": autonomous})

    @app.route("/workspace-file/<path:relpath>")
    def workspace_file(relpath):
        # Backs inline ![...](...) image/video rendering in the chat — the
        # extension allowlist (not just path-sandboxing) matters here since
        # this is a bare, unauthenticated GET: without it, a crafted
        # markdown tag could read .env-adjacent state files that also live
        # under WORKSPACE_DIR (.history.json, .goals.json, ...).
        if os.path.splitext(relpath)[1].lower() not in _MEDIA_EXTENSIONS:
            abort(403)
        try:
            full_path = resolve_path(config.workspace_dir, relpath)
        except WorkspaceError:
            abort(403)
        if not os.path.isfile(full_path):
            abort(404)
        return send_file(full_path)

    @app.route("/api/open-workspace", methods=["POST"])
    def open_workspace():
        # Opens the folder on the machine running this server, using its
        # native file manager — makes sense for the common case (server and
        # browser on the same machine, WEB_HOST=127.0.0.1) but note this is
        # NOT "open on the device viewing the page" if accessed over a LAN.
        path = os.path.abspath(config.workspace_dir)
        os.makedirs(path, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606 - local-only opener, no user input in path
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
        return jsonify({"ok": True, "path": path})

    @app.route("/api/role", methods=["GET", "POST"])
    def role_endpoint():
        if request.method == "POST":
            data = request.get_json(force=True) or {}
            name = data.get("role")
            if name not in ROLES:
                return jsonify({"error": f"unknown role {name!r}"}), 400
            state["role"] = name
            chat_store.set_chat_role(config.workspace_dir, state["chat_id"], name)
        return jsonify(
            {"current": state["role"], "roles": {k: v["description"] for k, v in ROLES.items()}}
        )

    @app.route("/api/settings", methods=["GET", "POST"])
    def settings_endpoint():
        if request.method == "POST":
            data = request.get_json(force=True) or {}
            mode = data.get("mode")
            if mode is not None:
                if mode not in ("safe", "extreme", "mega"):
                    return jsonify({"error": f"unknown mode {mode!r}"}), 400
                state["mode"] = mode
        return jsonify({"mode": state["mode"]})

    @app.route("/api/tools")
    def tools_endpoint():
        # Grouped (and pre-ordered) server-side rather than handing the
        # web UI a flat list of ~80 tools to make sense of on its own —
        # see talaria/tool_categories.py for why this lookup lives apart
        # from ToolSpec itself.
        by_category: dict[str, list[dict]] = {}
        for t in agent.tools:
            by_category.setdefault(categorize(t.name), []).append(
                {"name": t.name, "description": t.description, "confirms": t.name in CONFIRMING_TOOLS}
            )
        categories = [{"name": cat, "tools": by_category[cat]} for cat in CATEGORY_ORDER if cat in by_category]
        return jsonify({"categories": categories})

    @app.route("/api/usage")
    def usage_endpoint():
        return jsonify(usage.as_dict())

    return app


def main() -> None:
    config = load_config()

    try:
        app = create_app(config)
    except RuntimeError as e:
        print(f"Config error: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Talaria web UI ready at http://{config.web_host}:{config.web_port}  (Ctrl+C to stop)")
    print('Web chat approvals appear in the browser. Keep this single-user UI on localhost.')
    app.run(host=config.web_host, port=config.web_port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
