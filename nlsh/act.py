"""Text -> (action id, params) with one short model call.

The reply is constrained by a JSON schema sent as OpenAI-style structured output
(response_format json_schema; Ollama and llama-server compile it into a sampling
grammar, so the model can only produce a registered action id or "none" with
parameters of the right type). The result is validated against the registry
again afterwards regardless (nlsh/actions.py).

The system prompt and the examples do not change between requests, so the
server's prompt cache covers them and only the request itself is processed.
The installed-application list sits at the end of the system prompt; it only
changes when applications are installed or removed.
"""

import json
import re

from .actions import MAX_CHAIN, NONE_ID, Bool, Choice, Dynamic, Extension, Int, Text, Url, words
from .client import parse_json_reply

ACT_SYSTEM = """\
You are the action selector of a desktop assistant on {platform}. The user writes in Turkish.
Pick the ONE action below that does exactly what the user asks, and fill in its parameters.
Return JSON only: {"action": "<action id>", "params": {...}}
Rules:
- If no listed action does exactly what is asked, return {"action": "none", "params": {}}. That includes questions, chat, shell commands, passwords or other secrets, deleting or changing all files, installing or removing software, and settings that are not listed.
- Use only the listed parameter names and values. Leave out a parameter that has a default when the user gave no amount.
- Use exactly the folders and file types the user named; never guess or widen them.
- app_open: "app" must be one of the installed applications listed below. If the application is not listed, return none.
- Turkish: "aç" = open / turn on, "kapat" = close / turn off, "kıs" / "azalt" = lower, "artır" / "yükselt" = raise.

Actions (id: what it does | parameters):
{actions}

Folders: {folders}
File type groups for "ext": images, videos, audio, documents, archives (or a single extension such as pdf).
Installed applications: {apps}"""

# Few-shot turns. Deliberately different wording from eval/actions.toml.
EXAMPLES = [
    ("kablosuzu kapatır mısın", {"action": "wifi_set", "params": {"on": False}}),
    ("sesi %25'e indir", {"action": "volume_set", "params": {"level": 25}}),
    ("ekranı biraz aydınlat", {"action": "brightness_up", "params": {}}),
    ("belgelerdeki docx dosyalarını masaüstüne kopyala",
     {"action": "files_copy", "params": {"source": "documents", "dest": "desktop", "ext": "docx"}}),
    ("terminalde ls -la çalıştır", {"action": "none", "params": {}}),
    ("bana bir şiir yaz", {"action": "none", "params": {}}),
]

MAX_PROMPT_APPS = 80

# Where the request comes from. "default": the window and `ai do` (the prompt above,
# unchanged). "terminal": `ai <sentence>` typed in a shell, which falls through to a
# shell command when no action fits. The terminal note is appended to the END of the
# system prompt, so the two share the cached prefix up to the application list, and
# the same few-shot turns stay last. (0.5.0. Measured alternatives - the note as a
# system message after the few-shot turns, extra terminal few-shot turns, the note in
# the user message, a "[terminal]" tag with a rule - each lost 2-14 cases of the
# action sets or kept 'go to the downloads folder' as folder_open; eval: category
# "shell-intent" in eval/actions.toml.)
DEFAULT, TERMINAL = "default", "terminal"
CONTEXTS = (DEFAULT, TERMINAL)
# How the terminal context is applied. "rules" (0.5.0): the window's prompt, unchanged,
# then each picked action's terminal_rule (deterministic English/Turkish word lists,
# nlsh/actions.py SHELL_WORDS, named files, "this folder") can turn the pick into "no
# action", so the sentence falls through to a shell command. "note": TERMINAL_NOTE at
# the end of the system prompt instead - right on the 0.4.0 action list, but once the
# list grew it cost 1-3 action cases per run; a follow-up "was this shell work?" turn
# was tried too and rejected most real requests. Kept for eval comparisons (README).
TERMINAL_MODE = "rules"

TERMINAL_NOTE = """

The requests are typed in a terminal (bash). Shell work is NOT an action: going into a folder (cd, "go to", "git", "gir", "geç"), listing, finding, counting or measuring files, showing what a folder contains, creating files or folders, editing a file, stopping a process, and anything about one named file (such as report.txt). Other requests get their action as usual."""

# Chains (0.5.0): "switch to dark mode and set the volume to 30" -> up to MAX_CHAIN
# actions, previewed together. Used only for a sentence that looks compound
# (is_compound); the note goes at the end of the system prompt like the terminal
# one, and the few-shot turns are the same ones in list form plus two compound ones.
CHAIN_NOTE = """

This request may ask for more than one thing. Return {"actions": [{"action": "<action id>", "params": {...}}, ...]}: one entry for each thing asked, in the order asked, at most 3. If nothing fits, return {"actions": [{"action": "none", "params": {}}]}."""

CHAIN_EXAMPLES = [
    ("gece ışığını aç ve ekranı kilitle",
     {"actions": [{"action": "night_light_set", "params": {"on": True}}, {"action": "screen_lock", "params": {}}]}),
    ("turn the volume down a bit and then enable do not disturb",
     {"actions": [{"action": "volume_down", "params": {}}, {"action": "dnd_set", "params": {"on": True}}]}),
]

_COMPOUND_RE = re.compile(r"\b(and|then|also|plus|ve|sonra|ardından|ardindan|ayrıca|ayrica|bir de|hem)\b|[,;]")


def is_compound(text):
    """Might the sentence ask for more than one thing? (Only decides which prompt is used.)"""
    return bool(_COMPOUND_RE.search(str(text).lower()))


def _param_hint(p, ctx):
    # Kept short: every token here is processed again whenever the server's prompt
    # cache misses (~60 tokens/s on a 4-thread CPU). Valid values are enforced by
    # the schema grammar anyway; folder keys are listed once under "Folders".
    # Only the model-facing texts (prompt_text, prompt_choices) are used: the prompt
    # never depends on the user-interface language.
    if isinstance(p, Bool):
        text = f"{p.name} ({p.prompt_text})"
    elif isinstance(p, Int):
        text = f"{p.name}: integer {p.lo}-{p.hi}"
    elif isinstance(p, Choice):
        if p.is_folder:
            text = f"{p.name}: folder" + ("" if "home" in p.values else " (not home/trash)")
        else:
            text = f"{p.name}: " + " | ".join(f'"{v}" ({lb})' for v, lb in p.prompt_choices)
    elif isinstance(p, Extension):
        text = f"{p.name}: file extension or group"
    elif isinstance(p, Dynamic):
        text = f"{p.name}: installed application name"
    elif isinstance(p, Url):
        text = f"{p.name}: web address"
    elif isinstance(p, Text):
        text = f"{p.name}: text ({p.prompt_text}), at most {p.max_len} characters"
    else:
        text = f"{p.name}: {p.prompt_text}"
    if p.default is not None:
        text += f", default {p.default}"
    return text


def _app_label(opt):
    """Turkish name (Option.label, not the name shown to people), plus the English
    one when it says something else ("Uçbirim (Terminal)"): users and models use both."""
    english = (opt.data or {}).get("name") or ""
    if english and not set(words(english)) <= set(words(opt.label)):
        return f"{opt.label} ({english})"
    return opt.label


FOLDERS = (("desktop", "Masaüstü"), ("documents", "Belgeler"), ("downloads", "İndirilenler"),
           ("music", "Müzik"), ("pictures", "Resimler"), ("videos", "Videolar"),
           ("templates", "Şablonlar"), ("public", "Genel"), ("home", "Ev klasörü"),
           ("trash", "Çöp kutusu"))


def system_prompt(registry, ctx):
    lines = []
    for action in registry:
        params = "; ".join(_param_hint(p, ctx) for p in action.params) or "no parameters"
        lines.append(f"{action.id}: {action.prompt_text} | {params}")
    dirs = ctx.user_dirs()
    folders = []
    # A backend may bring its own folder keys (registry.folders: Windows has no Templates/Public) and
    # choose which applications fit the prompt (ctx.prompt_apps(): Windows lists 200+ Start entries).
    for key, label in getattr(registry, "folders", None) or FOLDERS:
        actual = ctx.folder_label(key) if key in dirs else ""
        folders.append(f"{key}={label}" + (f" ({actual})" if actual and actual != label else ""))
    if hasattr(ctx, "prompt_apps"):
        apps = [_app_label(o) for o in ctx.prompt_apps()]
    else:
        apps = [_app_label(o) for o in ctx.apps()][:MAX_PROMPT_APPS]
    return (ACT_SYSTEM.replace("{platform}", getattr(registry, "platform", "Ubuntu (GNOME)"))
            .replace("{actions}", "\n".join(lines))
            .replace("{folders}", ", ".join(folders))
            .replace("{apps}", ", ".join(apps) if apps else "(none found)"))


def _turns(examples):
    msgs = []
    for request, reply in examples:
        msgs.append({"role": "user", "content": request})
        msgs.append({"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)})
    return msgs


def _known(examples, registry):
    """The few-shot turns whose actions this registry has (all of them for GNOME; a
    backend with fewer actions, e.g. Windows, must not be shown ids it lacks)."""
    out = []
    for text, reply in examples:
        steps = reply["actions"] if "actions" in reply else [reply]
        if all(s["action"] == NONE_ID or registry.get(s["action"]) is not None for s in steps):
            out.append((text, reply))
    return out


def prefix_messages(registry, ctx, context=DEFAULT, chain=False):
    """What every action request of a context shares: the system prompt (+ the
    terminal / chain notes at its end) and the few-shot turns."""
    system = system_prompt(registry, ctx) + (TERMINAL_NOTE if context == TERMINAL and TERMINAL_MODE == "note" else "")
    if not chain:
        return [{"role": "system", "content": system}] + _turns(_known(EXAMPLES, registry))
    # registry.chain_examples: a backend's own compound turns (Windows lacks the ids of the GNOME ones).
    examples = [(text, {"actions": [reply]}) for text, reply in EXAMPLES] + CHAIN_EXAMPLES \
        + list(getattr(registry, "chain_examples", None) or [])
    return [{"role": "system", "content": system + CHAIN_NOTE}] + _turns(_known(examples, registry))


def messages(text, registry, ctx, context=DEFAULT, chain=False):
    return prefix_messages(registry, ctx, context, chain) + [{"role": "user", "content": text}]


def fingerprint(registry, ctx, model, context=DEFAULT):
    """Changes exactly when the cacheable prefix of an action request changes
    (new model, installed applications, user folders)."""
    import hashlib
    data = json.dumps([model, prefix_messages(registry, ctx, context)], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]


SINGLE, CHAIN = "single", "chain"


def mode_for(text, setting="auto"):
    """chain_actions setting: "auto" (a list only for compound-looking sentences),
    "always", or "off"."""
    if setting == "always" or (setting == "auto" and is_compound(text)):
        return CHAIN
    return SINGLE


def select(text, cfg, client, registry, ctx, max_tokens=100, context=DEFAULT):
    """One model call. Returns (parsed reply dict or None, ChatResult, mode). Raises ModelError."""
    mode = mode_for(text, getattr(cfg, "chain_actions", "auto"))
    if mode == CHAIN:
        reply = client.chat(messages(text, registry, ctx, context, chain=True), max_tokens=60 + 80 * MAX_CHAIN,
                            temperature=0.0, schema=registry.chain_schema(ctx), model=cfg.action_model or None)
    else:
        reply = client.chat(messages(text, registry, ctx, context), max_tokens=max_tokens, temperature=0.0,
                            schema=registry.schema(ctx), model=cfg.action_model or None)
    return parse_json_reply(reply.text), reply, mode


def picks(data):
    """[(action id, params)] from a single or a list reply, without the "none" entries."""
    if isinstance(data.get("actions"), list):
        items = [a for a in data["actions"] if isinstance(a, dict)]
    else:
        items = [data]
    out = [(a.get("action"), a.get("params")) for a in items if a.get("action") not in (None, "", NONE_ID)]
    return out[:MAX_CHAIN]
