"""Telegram bot logic — the user-facing front door (signup + hunt management).

handle_message() is the pure-ish core: given the db, the in-memory wizard state,
and an incoming (chat_id, username, text), it mutates the db / state and returns the
reply string. No network here — bot.py does the getUpdates/sendMessage I/O — so the
whole command surface, including the multi-step /newhunt wizard, unit-tests offline.

Reply text is sent with Telegram's HTML parse mode, so any user-derived content
(hunt names, queries) is html.escaped before it goes back out.
"""

from __future__ import annotations

import html

from .models import Hunt
from .synonyms import expand_queries

HELP = (
    "🎯 <b>Snagd</b> — I ping you the moment a match lists on eBay, Vinted or Depop.\n\n"
    "<b>Commands</b>\n"
    "/newhunt — add something to hunt for\n"
    "/myhunts — list your hunts\n"
    "/delete &lt;id&gt; — remove a hunt\n"
    "/pause — mute all alerts\n"
    "/resume — unmute\n"
    "/cancel — stop adding a hunt\n"
    "/help — this message"
)

# The /newhunt wizard, one prompt per step. (field, prompt, required).
WIZARD_STEPS = [
    ("name", "What should I call this hunt? (e.g. <i>Patagonia navy gilet — M</i>)", True),
    ("query", "Search text? (e.g. <i>patagonia gilet</i>)", True),
    ("sizes", "Sizes to match, comma-separated (e.g. <i>M, Medium</i>). Send <b>-</b> to skip.", False),
    ("colors", "Colours to flag (e.g. <i>navy, blue</i>). <b>-</b> to skip.", False),
    ("exclude", "Words to reject if in the title (e.g. <i>kids, dog</i>). <b>-</b> to skip.", False),
    ("max_price", "Max price? <b>-</b> to skip.", False),
    ("min_price", "Min price (filters obvious fakes)? <b>-</b> to skip.", False),
    ("sources", "Sources: <i>ebay, vinted, depop</i> (comma-separated). <b>-</b> for all three.", False),
]

_SKIP = {"", "-", "skip", "none", "na", "n/a"}


def _is_skip(text: str) -> bool:
    return text.strip().lower() in _SKIP


def _csv(text: str) -> list:
    return [x.strip() for x in text.split(",") if x.strip()]


def _opt_price(text: str) -> str | None:
    if _is_skip(text):
        return None
    try:
        return str(float(text.strip()))
    except ValueError:
        return "INVALID"


def handle_message(db, states: dict, chat_id: int, username: str, text: str | None) -> str:
    """Process one inbound message; return the reply to send back."""
    if text is None:
        return "I only understand text. Send /help to see what I can do."
    text = text.strip()

    # A command always wins — including cancelling an in-progress wizard.
    if text.startswith("/"):
        return _handle_command(db, states, chat_id, username, text)

    # Otherwise it's either an answer to the wizard or stray chatter.
    if chat_id in states:
        return _handle_wizard_step(db, states, chat_id, text)
    return "Send /newhunt to start a hunt, or /help for everything I do."


def _handle_command(db, states: dict, chat_id: int, username: str, text: str) -> str:
    parts = text.split()
    cmd = parts[0].lower().lstrip("/")
    # Strip the @botname suffix Telegram adds in groups (e.g. /help@SnagdBot).
    cmd = cmd.split("@", 1)[0]
    args = parts[1:]

    # Any command abandons a half-built /newhunt wizard.
    had_wizard = states.pop(chat_id, None) is not None

    if cmd == "start":
        db.upsert_user(chat_id, username)
        return "👋 Welcome to Snagd!\n\n" + HELP

    if cmd == "help":
        return HELP

    if cmd == "cancel":
        return ("Cancelled — no hunt added. Send /newhunt to try again."
                if had_wizard else "Nothing to cancel.")

    if cmd == "newhunt":
        db.upsert_user(chat_id, username)
        states[chat_id] = {"step": 0, "data": {}}
        return "Let's add a hunt. " + WIZARD_STEPS[0][1] + "\n\n(Send /cancel any time.)"

    if cmd == "myhunts":
        return _format_hunts(db, chat_id)

    if cmd == "delete":
        if not args or not args[0].isdigit():
            return "Usage: <code>/delete &lt;id&gt;</code> — see ids with /myhunts."
        ok = db.delete_hunt(chat_id, int(args[0]))
        return "🗑️ Deleted." if ok else "No hunt with that id under your account."

    if cmd == "pause":
        db.upsert_user(chat_id, username)
        db.set_paused(chat_id, True)
        return "⏸️ Paused — you won't get alerts until you /resume. Hunts are kept."

    if cmd == "resume":
        db.upsert_user(chat_id, username)
        db.set_paused(chat_id, False)
        return "▶️ Resumed — alerts back on."

    return f"Unknown command. {HELP}"


def _handle_wizard_step(db, states: dict, chat_id: int, text: str) -> str:
    state = states[chat_id]
    field, _prompt, required = WIZARD_STEPS[state["step"]]

    if field in ("name", "query"):
        if required and _is_skip(text):
            return f"That one's required. {WIZARD_STEPS[state['step']][1]}"
        state["data"][field] = text.strip()
    elif field in ("sizes", "colors", "exclude"):
        state["data"][field] = [] if _is_skip(text) else _csv(text)
    elif field == "sources":
        state["data"][field] = (
            ["ebay", "vinted", "depop"] if _is_skip(text)
            else [s.lower() for s in _csv(text)]
        )
    elif field in ("max_price", "min_price"):
        val = _opt_price(text)
        if val == "INVALID":
            return f"That's not a number. {WIZARD_STEPS[state['step']][1]}"
        state["data"][field] = val

    state["step"] += 1
    if state["step"] < len(WIZARD_STEPS):
        return WIZARD_STEPS[state["step"]][1]

    # Done — build, persist, confirm.
    data = state["data"]
    states.pop(chat_id, None)
    hunt = Hunt.from_dict(data)
    hid = db.add_hunt(chat_id, hunt)
    return _confirm(hid, hunt)


def _confirm(hid: int, hunt: Hunt) -> str:
    terms = expand_queries([hunt.query])
    lines = [f"✅ Hunt <b>#{hid}</b> added: <b>{html.escape(hunt.name)}</b>",
             f"Searching: {html.escape(', '.join(terms))}"]
    bits = []
    if hunt.sizes:
        bits.append("sizes " + html.escape(", ".join(hunt.sizes)))
    if hunt.colors:
        bits.append("flag " + html.escape(", ".join(hunt.colors)))
    if hunt.exclude:
        bits.append("exclude " + html.escape(", ".join(hunt.exclude)))
    if hunt.max_price is not None:
        bits.append(f"≤ {hunt.max_price:g}")
    if hunt.min_price is not None:
        bits.append(f"≥ {hunt.min_price:g}")
    if bits:
        lines.append(" · ".join(bits))
    lines.append("on " + html.escape(", ".join(hunt.sources)))
    return "\n".join(lines)


def _format_hunts(db, chat_id: int) -> str:
    hunts = db.list_hunts(chat_id)
    if not hunts:
        return "No hunts yet. Send /newhunt to add one."
    lines = ["<b>Your hunts</b>"]
    for h in hunts:
        extra = []
        if h.sizes:
            extra.append("sizes " + html.escape(", ".join(h.sizes)))
        if h.max_price is not None:
            extra.append(f"≤ {h.max_price:g}")
        suffix = (" · " + " · ".join(extra)) if extra else ""
        lines.append(f"<b>#{h.id}</b> {html.escape(h.name)} — "
                     f"<i>{html.escape(h.query)}</i>{suffix}")
    lines.append("\nRemove one with <code>/delete &lt;id&gt;</code>.")
    return "\n".join(lines)
