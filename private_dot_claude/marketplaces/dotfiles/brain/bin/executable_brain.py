#!/usr/bin/env -S uv run --script
# /// script
# requires-python = "==3.14.*"
# dependencies = []
# ///
"""brain: Obsidian vault memory hooks for Claude Code.

  brain.py context    SessionStart: print routing rules and the routed vault's 00-About.md
  brain.py export     Stop/SessionEnd: write the conversation to <vault>/Sessions/
  brain.py route DIR  print the vault DIR routes to
  brain.py backfill [--write]
                      export every transcript in ~/.claude/projects (dry run unless --write)
  brain.py import-t3 [--write] [--include-claude]
                      turn T3 Code threads into notes, read-only from ~/.t3/userdata/statev2.sqlite;
                      Claude threads are skipped by default (the hooks already save them)
  brain.py import-export FILE [--vault VAULT] [--write]
                      turn a claude.ai data export (folder of its zips, one .zip, or conversations.json) into notes
                      in ~/Brain/Sessions/Chats/, or VAULT/Sessions/Chats/ with --vault
                      (dry run unless --write; re-running updates changed chats)

Hook input is JSON on stdin (session_id, transcript_path, cwd, ...).
A vault is any folder directly under ~/Brain; without ~/Brain the hooks do nothing.
Routes: ~/.config/brain/routes, one "glob<TAB>Vault" per line, first match wins.
Preferences: notes with "type: preference" in <vault>/Memories/ are loaded into every session,
from the vaults listed in ~/.config/brain/preference-vaults (one per line; default: Life).
On a work machine put "Life" and "Work" there.
"""

import json
import os
import re
import sqlite3
import sys
import zipfile
from collections import Counter
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path

BRAIN = Path.home() / "Brain"
SHOWN = "~/Brain"  # how the path is written in messages and notes
INBOX = BRAIN / "Sessions"
ROUTES = Path.home() / ".config/brain/routes"
PREF_VAULTS = Path.home() / ".config/brain/preference-vaults"
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
SYS_TAG = re.compile(
    r"<(system-reminder|task-notification|command-[a-z-]+|local-command-[a-z-]+|ide_[a-z_]+)>.*?</\1>", re.S
)
PROJECTS = Path.home() / ".claude/projects"
T3_DB = Path.home() / ".t3/userdata/statev2.sqlite"
# transcript "entrypoint" -> note "source" (CLI, desktop Code tab and VS Code stay plain claude-code)
CLIENT_SOURCE = {"t3-code": "claude-code-t3"}
# T3 Code provider -> note "source"
T3_SOURCE = {"claudeAgent": "claude-code-t3", "codex": "codex-t3"}


def vaults() -> list[str]:
    if not BRAIN.is_dir():
        return []
    return sorted(p.name for p in BRAIN.iterdir() if p.is_dir() and p != INBOX and not p.name.startswith("."))


def route(cwd: str) -> str | None:
    if not ROUTES.exists():
        return None
    path, known = cwd.lower().rstrip("/"), set(vaults())
    for line in ROUTES.read_text().splitlines():
        if line.startswith("#") or "\t" not in line:
            continue
        pattern, vault = (s.strip() for s in line.split("\t", 1))
        pattern = os.path.expanduser(pattern).lower()
        if vault in known and (fnmatch(path, pattern) or fnmatch(path + "/", pattern)):
            return vault
    return None


def preference_vaults() -> list[str]:
    names = ["Life"]
    if PREF_VAULTS.exists():
        names = [l.strip() for l in PREF_VAULTS.read_text().splitlines() if l.strip() and not l.startswith("#")]
    known = set(vaults())
    return [n for n in names if n in known]


def preferences() -> str:
    """Bodies of every "type: preference" note in the preference vaults' Memories/, one section per vault."""
    out = []
    for vault in preference_vaults():
        notes = []
        for note in sorted((BRAIN / vault / "Memories").glob("*.md")):
            m = FRONTMATTER.match(note.read_text())
            if m and re.search(r"^type:\s*preference\s*$", m.group(1), re.M):
                notes.append(f"- ({note.name}) " + m.group(2).strip().replace("\n", "\n  "))
        if notes:
            out.append(f"### {vault}\n\n" + "\n".join(notes))
    if not out:
        return ""
    return (
        "\n\n## Standing preferences (always apply, whatever the routing)\n\n"
        "These come from my preference notes; follow them in every session.\n\n" + "\n\n".join(out)
    )


def context(hook: dict) -> str:
    return _context(hook) + preferences()


def _context(hook: dict) -> str:
    vault = route(hook.get("cwd") or os.getcwd())
    if not vault:
        listed = ", ".join(f"{SHOWN}/{v}" for v in vaults())
        return (
            "# Brain (Obsidian memory)\n\n"
            f"This session's folder is not routed to a vault (vaults: {listed}).\n"
            "Don't read or write any vault unless I name one. "
            f"The conversation is archived to {SHOWN}/Sessions/ automatically."
        )
    path = BRAIN / vault
    about = path / "00-About.md"
    text = (
        "# Brain (Obsidian memory)\n\n"
        f"This session is routed to the **{vault}** vault: {path}\n"
        f"Follow {path}/AGENTS.md. Search Memories/ (and Decisions/, Customers/ where they exist) with rg "
        "before work; save durable facts as one file each in Memories/ after work.\n"
        f"Never read or write the other vaults under {SHOWN} from this session unless I ask."
    )
    if about.exists():
        text += f"\n\n## {vault}/00-About.md\n\n{about.read_text().strip()}"
    return text


def demote(text: str) -> str:
    """Push headings down two levels so turn headings stay on top; leave code fences alone."""
    lines, fence = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and re.match(r"#{1,4} ", line):
            line = "##" + line
        lines.append(line)
    return "\n".join(lines)


def tool_label(name: str) -> str:
    """mcp__plugin_personal-kb_vikunja__tasks_update -> vikunja.tasks_update"""
    if not name.startswith("mcp__"):
        return name
    parts = name.split("__")
    return f"{parts[1].split('_')[-1]}.{parts[-1]}" if len(parts) > 2 else parts[-1]


def parse(content) -> tuple[str, list[str], bool]:
    """Return (text, tool names, is only tool results) for one message's content."""
    if isinstance(content, str):
        return content, [], False
    content = content or []
    text = [b.get("text", "") if b.get("type") == "text" else "_[image]_" for b in content
            if b.get("type") in ("text", "image")]
    tools = [b.get("name", "?") for b in content if b.get("type") == "tool_use"]
    only_results = bool(content) and all(b.get("type") == "tool_result" for b in content)
    return "\n\n".join(text), tools, only_results


def export(hook: dict, dry_run: bool = False) -> Path | None:
    """Write (or with dry_run only locate) the session note. Returns its path, or None if nothing to save."""
    transcript = Path(hook.get("transcript_path") or "")
    if not transcript.is_file():
        return None
    sid, title, last_cwd, entrypoint = hook.get("session_id") or "", None, None, None
    turns: list[dict] = []  # {"role", "texts", "tools"}, consecutive same-role records merged
    stamps: list[str] = []

    for raw in transcript.read_text(errors="replace").splitlines():
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue
        entrypoint = entrypoint or rec.get("entrypoint")
        match rec.get("type"):
            case "custom-title":
                title = rec.get("customTitle") or title
                continue
            case "user" | "assistant" if not (rec.get("isSidechain") or rec.get("isMeta")):
                pass
            case _:
                continue
        last_cwd = rec.get("cwd") or last_cwd
        if ts := rec.get("timestamp"):
            stamps.append(ts)
        text, tools, only_results = parse((rec.get("message") or {}).get("content"))
        if only_results:
            continue
        text = demote(re.sub(r"\n{3,}", "\n\n", SYS_TAG.sub("", text)).strip())
        if turns and turns[-1]["role"] == rec["type"]:
            turns[-1]["texts"] += [text] if text else []
            turns[-1]["tools"] += tools
        elif text or tools:
            turns.append({"role": rec["type"], "texts": [text] if text else [], "tools": tools})

    asked = [t for t in turns if t["role"] == "user" and t["texts"]]
    if not asked:
        return None
    # Where the session is now: the hook's cwd, else the last folder the transcript recorded (sessions can move)
    cwd = hook.get("cwd") or last_cwd
    title = title or asked[0]["texts"][0].splitlines()[0][:80]

    vault = route(cwd or "")
    meta = {
        "type": "session",
        "source": CLIENT_SOURCE.get(entrypoint, "claude-code"),
        "vault": vault.lower() if vault else "unrouted",
        "session_id": sid,
        "started": stamps[0] if stamps else "",
        "updated": stamps[-1] if stamps else "",
        "cwd": cwd or "",
        "transcript": str(transcript),
    }
    folder = BRAIN / vault / "Sessions" if vault else INBOX
    return write_note(folder, sid, title, meta, turns, dry_run)


def local_time(ts: str | None) -> str:
    """UTC ISO timestamp (as transcripts and exports store them) -> this machine's local time, e.g. 2026-12-08T11:22:42+01:00."""
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")
    except ValueError:
        return ts


def find_note(short: str) -> Path | None:
    """A session's existing note, in any Sessions folder (vaults, the inbox, and their Chats/ subfolders)."""
    found = [*BRAIN.glob(f"*/Sessions/*-{short}.md"), *BRAIN.glob(f"*/Sessions/*/*-{short}.md"),
             *INBOX.glob(f"*-{short}.md"), *INBOX.glob(f"*/*-{short}.md")]
    return found[0] if found else None


# Clear-cut secrets are replaced before anything is written (notes sync to iCloud and backups).
SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("anthropic/openai key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}")),
    ("github token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("aws key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("1password service account token", re.compile(r"\bops_[A-Za-z0-9_-]{40,}")),
    ("bearer token", re.compile(r"(?<=Bearer )[A-Za-z0-9._~+/-]{20,}=*")),
    ("url password", re.compile(r"(?<=://)[^\s:/@]+:[^\s/@]{3,}(?=@)")),
]
# Looser password-like assignments are only flagged (check_secrets: true): they're often examples or placeholders.
FLAG = re.compile(r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"']?(?![<$*{\[]|x{3})[^\s\"'<>]{6,}")
SECRETS: Counter = Counter()
FLAGGED: list[str] = []


def redact(text: str) -> tuple[str, int]:
    """Replace clear-cut secrets with [redacted: kind]; returns the text and how many were replaced."""
    total = 0
    for kind, pattern in SECRET_PATTERNS:
        text, n = pattern.subn(f"[redacted: {kind}]", text)
        total += n
    return text, total


def secrets_report() -> str:
    if not (SECRETS["redacted"] or FLAGGED):
        return ""
    lines = [f"\nsecrets: {SECRETS['redacted']} redacted in {SECRETS['notes redacted']} notes; "
             f"{SECRETS['notes to check']} notes have password-like lines to check (check_secrets: true)"]
    lines += [f"  check: {name}" for name in FLAGGED]
    return "\n".join(lines)


def write_note(folder: Path, sid: str, title: str, meta: dict, turns: list[dict], dry_run: bool) -> Path:
    """Render turns as a Markdown note in folder. The note is found again by the first 8 characters of sid,
    so re-running updates it, and a route change moves it instead of duplicating it."""
    short = sid[:8] or "nosid"
    meta = {**meta, "started": local_time(meta.get("started")), "updated": local_time(meta.get("updated"))}
    day = (meta["started"] or local_time(datetime.now(UTC).isoformat()))[:10]
    slug = re.sub(r"[\s_-]+", "-", re.sub(r"[^\w\s-]", "", title).strip().lower())[:50].rstrip("-") or "session"
    existing = find_note(short)
    note = folder / (existing.name if existing else f"{day}-{slug}-{short}.md")

    blocks = []
    for turn in turns:
        heading = "## 🧑 Me" if turn["role"] == "user" else "## 🤖 Claude"
        block = "\n\n".join([heading, *turn["texts"]])
        if turn["tools"]:
            counts = Counter(tool_label(t) for t in turn["tools"])
            block += "\n\n> Tools: " + ", ".join(f"{k}×{n}" if n > 1 else k for k, n in counts.items())
        blocks.append(block)
    body, redacted = redact("\n\n".join(blocks))
    title, n_title = redact(title)
    redacted += n_title
    for k, v in meta.items():
        if isinstance(v, str):
            meta[k], n = redact(v)
            redacted += n

    all_tools = sorted({tool_label(t) for turn in turns for t in turn["tools"]})
    quoted = {"title", "cwd", "transcript", "project", "summary"}
    fields = {"title": title, **meta, "turns": sum(1 for t in turns if t["role"] == "user" and t["texts"]),
              "tools": f"[{', '.join(all_tools)}]"}
    if redacted:
        fields["redacted"] = redacted
    if FLAG.search(body):
        fields["check_secrets"] = "true"
    header = "\n".join([
        "---",
        *(f"{k}: {json.dumps(v, ensure_ascii=False) if k in quoted else v}" for k, v in fields.items()),
        "---",
        "",
        f"# {title}",
    ])
    SECRETS["redacted"] += redacted
    if redacted:
        SECRETS["notes redacted"] += 1
    if "check_secrets" in fields:
        SECRETS["notes to check"] += 1
        FLAGGED.append(note.name)
    if dry_run:
        return note
    folder.mkdir(parents=True, exist_ok=True)
    if existing and existing != note:
        existing.unlink()
    tmp = note.with_suffix(".tmp")
    tmp.write_text(f"{header}\n\n{body}\n")
    tmp.replace(note)
    return note


def load_export(path: Path) -> tuple[list[dict], dict[str, str]]:
    """Read conversations (and project names) from a claude.ai export. Accepts a folder (with the export's zips,
    e.g. the split conversations-000.zip + projects-000.zip, or unzipped JSON), a single .zip, or a JSON file.
    Any conversations*.json / projects*.json (or .jsonl) found is used; split parts are concatenated."""
    if path.is_dir():
        sources = sorted([*path.rglob("*.zip"), *path.rglob("*.json"), *path.rglob("*.jsonl")])
    else:
        sources = [path]

    def records(name: str, data: bytes) -> list[dict]:
        if name.endswith(".jsonl"):
            return [json.loads(line) for line in data.decode().splitlines() if line.strip()]
        loaded = json.loads(data)
        return loaded if isinstance(loaded, list) else [loaded]

    found: dict[str, list[dict]] = {"conversations": [], "projects": []}

    def take(name: str, data: bytes, forced: str | None = None) -> None:
        base = name.rsplit("/", 1)[-1].lower()
        folder = name.rsplit("/", 2)[-2].lower() if "/" in name else ""
        kind = forced or next((k for k in found if base.startswith(k) or folder == k), None)
        if kind and base.endswith((".json", ".jsonl")):
            found[kind] += [r for r in records(base, data) if isinstance(r, dict)]

    for src in sources:
        if src.suffix == ".zip":
            with zipfile.ZipFile(src) as z:
                for member in z.namelist():
                    take(member, z.read(member))
        elif src.is_file():
            # a single JSON file given directly is treated as conversations whatever its name
            take(src.name, src.read_bytes(), forced="conversations" if src == path else None)
    projects = {p.get("uuid"): p.get("name", "") for p in found["projects"]}
    return found["conversations"], projects


def hidden_instructions(block: dict) -> str:
    """claude.ai's injected_prompt_block (memory, date, available tools/agents, ...) as a folded Obsidian callout."""
    prompt = block.get("prompt")
    prompt = (prompt if isinstance(prompt, str) else json.dumps(prompt, ensure_ascii=False, indent=2)).strip()
    if not prompt:
        return ""
    # A code block inside the callout keeps tags like <system-reminder> from being read as HTML and hidden
    fence = "````" if "```" in prompt else "```"
    body = "\n".join(f"> {line}" if line else ">" for line in [f"{fence}text", *prompt.splitlines(), fence])
    return f"> [!info]- Hidden instructions: {block.get('injection_source') or 'unknown'}\n{body}"


def chat_message(msg: dict) -> tuple[str, list[str]]:
    """Text and tool names of one claude.ai message, in block order. Instructions claude.ai injected into the turn
    become folded callouts; thinking and tool results are left out, like for sessions."""
    blocks = msg.get("content") or []
    if blocks:
        marker = {"image": "_[image]_", "document": "_[document]_"}
        parts = []
        for b in blocks:
            match b.get("type"):
                case "text":
                    parts.append(demote(re.sub(r"\n{3,}", "\n\n", b.get("text", "")).strip()))
                case "image" | "document":
                    parts.append(marker[b["type"]])
                case "injected_prompt_block":
                    parts.append(hidden_instructions(b))
        tools = [b.get("name", "?") for b in blocks if b.get("type") == "tool_use"]
    else:
        parts, tools = [demote(re.sub(r"\n{3,}", "\n\n", msg.get("text") or "").strip())], []
    files = [f.get("file_name") for f in [*(msg.get("attachments") or []), *(msg.get("files") or [])] if f.get("file_name")]
    if files:
        parts.append(" ".join(f"_[attached: {name}]_" for name in files))
    return "\n\n".join(p for p in parts if p), tools


def current_branch(messages: list[dict]) -> list[dict]:
    """claude.ai keeps every branch of an edited conversation. Follow parent_message_uuid back from the newest
    message to get the branch you last used; fall back to all messages if the chain doesn't line up."""
    by_id = {m.get("uuid"): m for m in messages}
    if not messages or len(by_id) != len(messages):
        return messages
    chain, msg = [], max(messages, key=lambda m: m.get("created_at") or "")
    while msg is not None and len(chain) <= len(messages):
        chain.append(msg)
        msg = by_id.get(msg.get("parent_message_uuid"))
    return chain[::-1] if chain[-1].get("parent_message_uuid") not in by_id else messages


def import_export(path: Path, dry_run: bool, vault: str | None = None) -> None:
    """Turn a claude.ai data export (Settings → Privacy → Export data) into notes in ~/Brain/Sessions/Chats/,
    or <vault>/Sessions/Chats/ with vault (e.g. a company account's chats into Work). Chats have no folder to route by."""
    conversations, projects = load_export(path)
    folder, counts = (BRAIN / vault / "Sessions" if vault else INBOX) / "Chats", Counter()
    for conv in sorted(conversations, key=lambda c: c.get("created_at") or ""):
        turns: list[dict] = []
        for msg in current_branch(conv.get("chat_messages") or []):
            role = "user" if msg.get("sender") == "human" else "assistant"
            text, tools = chat_message(msg)
            if turns and turns[-1]["role"] == role:
                turns[-1]["texts"] += [text] if text else []
                turns[-1]["tools"] += tools
            elif text or tools:
                turns.append({"role": role, "texts": [text] if text else [], "tools": tools})
        asked = [t for t in turns if t["role"] == "user" and t["texts"]]
        if not asked or not conv.get("uuid"):
            counts["empty, skipped"] += 1
            continue
        title = (conv.get("name") or "").strip() or asked[0]["texts"][0].splitlines()[0][:80]
        project = (conv.get("project") or {}).get("name") or projects.get(conv.get("project_uuid"), "")
        meta = {"type": "chat", "source": "claude.ai", "vault": vault.lower() if vault else "unrouted", "session_id": conv["uuid"],
                "started": conv.get("created_at") or "", "updated": conv.get("updated_at") or ""}
        if project:
            meta["project"] = project
        if summary := (conv.get("summary") or "").strip():
            meta["summary"] = re.sub(r"\s+", " ", summary)
        existing = find_note(conv["uuid"][:8])
        state = ("new" if not existing else "moved" if existing.parent != folder else
                 "unchanged" if f"updated: {local_time(meta['updated'])}\n" in existing.read_text() else "updated")
        counts[state] += 1
        if state == "unchanged":
            continue
        note = write_note(folder, conv["uuid"], title, meta, turns, dry_run)
        print(f"{'would write' if dry_run else 'wrote'} ({state})  {note.name}")
    print(f"\n{len(conversations)} conversations in the export: "
          + ", ".join(f"{n} {k}" for k, n in counts.most_common())
          + ("  (dry run, add --write to save)" if dry_run else ""))
    if report := secrets_report():
        print(report)


def import_t3(dry_run: bool, include_claude: bool) -> None:
    """Turn T3 Code threads (~/.t3/userdata/statev2.sqlite, opened read-only) into session notes.
    Claude threads are skipped unless include_claude: the brain hooks already save those, with tool details,
    from Claude Code's own transcript (source: claude-code-t3)."""
    if not T3_DB.is_file():
        print(f"brain: no T3 Code database at {T3_DB}", file=sys.stderr)
        return
    db = sqlite3.connect(f"file:{T3_DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    threads = db.execute("""
        select t.thread_id, t.title, t.default_provider, t.created_at, t.updated_at, t.archived_at, t.payload_json,
               p.title as project, p.workspace_root
        from orchestration_v2_projection_threads t
        left join projection_projects p on p.project_id = t.project_id
        where t.deleted_at is null
        order by t.created_at""").fetchall()
    counts = Counter()
    for th in threads:
        provider = th["default_provider"] or "unknown"
        if provider == "claudeAgent" and not include_claude:
            counts["Claude, already saved by the hooks"] += 1
            continue
        turns: list[dict] = []
        for m in db.execute("""select role, payload_json from orchestration_v2_projection_messages
                               where thread_id = ? order by created_at""", (th["thread_id"],)):
            payload = json.loads(m["payload_json"] or "{}")
            role = "user" if m["role"] == "user" else "assistant"
            text = demote(re.sub(r"\n{3,}", "\n\n", payload.get("text") or "").strip())
            names = [a.get("name") or a.get("fileName") or a.get("file_name") for a in payload.get("attachments") or []
                     if isinstance(a, dict)]
            if names := [n for n in names if n]:
                text = (text + "\n\n" + " ".join(f"_[attached: {n}]_" for n in names)).strip()
            if turns and turns[-1]["role"] == role:
                turns[-1]["texts"] += [text] if text else []
            elif text:
                turns.append({"role": role, "texts": [text], "tools": []})
        if not any(t["role"] == "user" for t in turns):
            counts["empty, skipped"] += 1
            continue
        extra = json.loads(th["payload_json"] or "{}")
        cwd = extra.get("worktreePath") or th["workspace_root"] or ""
        vault = route(cwd)
        meta = {"type": "session", "source": T3_SOURCE.get(provider, f"{provider}-t3"),
                "vault": vault.lower() if vault else "unrouted", "session_id": th["thread_id"],
                "started": th["created_at"] or "", "updated": th["updated_at"] or "", "cwd": cwd}
        if th["project"] and th["project"] != "No project":
            meta["project"] = th["project"]
        if th["archived_at"]:
            meta["archived"] = "true"
        title = (th["title"] or "").strip() or turns[0]["texts"][0].splitlines()[0][:80]
        existing = find_note(th["thread_id"][:8])
        state = "new" if not existing else (
            "unchanged" if f"updated: {local_time(meta['updated'])}\n" in existing.read_text() else "updated")
        counts[state] += 1
        if state == "unchanged":
            continue
        folder = BRAIN / vault / "Sessions" if vault else INBOX
        note = write_note(folder, th["thread_id"], title, meta, turns, dry_run)
        print(f"{'would write' if dry_run else 'wrote'} ({state}, {provider})  {note.name}")
    db.close()
    print(f"\n{len(threads)} T3 Code threads: " + ", ".join(f"{n} {k}" for k, n in counts.most_common())
          + ("  (dry run, add --write to save)" if dry_run else ""))
    if report := secrets_report():
        print(report)


def backfill(dry_run: bool) -> None:
    """Export every saved transcript. A session that moved folders has one transcript per project folder;
    the newest one is a superset of the others, so only that one is used."""
    newest: dict[str, Path] = {}
    for t in PROJECTS.glob("*/*.jsonl"):
        if t.stem not in newest or t.stat().st_mtime > newest[t.stem].stat().st_mtime:
            newest[t.stem] = t
    where: dict[str, int] = {}
    for sid, t in sorted(newest.items(), key=lambda kv: kv[1].stat().st_mtime):
        note = export({"transcript_path": str(t), "session_id": sid}, dry_run=dry_run)
        if note:
            dest = str(note.parent).replace(str(Path.home()), "~")
            where[dest] = where.get(dest, 0) + 1
            print(f"{'would write' if dry_run else 'wrote'}  {dest}/{note.name}")
    print(f"\n{sum(where.values())} sessions ({len(newest)} transcripts found):")
    for dest, n in sorted(where.items()):
        print(f"  {n:4}  {dest}")
    if report := secrets_report():
        print(report)


def main() -> None:
    cmd, *args = sys.argv[1:] or [""]
    if cmd == "route":
        print(route(args[0] if args else os.getcwd()) or "unrouted")
        return
    if cmd not in ("context", "export", "backfill", "import-export", "import-t3"):
        print(__doc__)
        return
    if not BRAIN.is_dir():  # this machine doesn't use the brain
        if cmd in ("backfill", "import-export", "import-t3"):
            print(f"brain: {SHOWN} doesn't exist on this machine", file=sys.stderr)
        return
    if cmd == "backfill":
        backfill(dry_run="--write" not in args)
        return
    if cmd == "import-t3":
        import_t3(dry_run="--write" not in args, include_claude="--include-claude" in args)
        return
    if cmd == "import-export":
        vault, files, rest = None, [], list(args)
        while rest:
            arg = rest.pop(0)
            if arg == "--vault" and rest:
                vault = rest.pop(0)
            elif arg.startswith("--vault="):
                vault = arg.split("=", 1)[1]
            elif not arg.startswith("--"):
                files.append(arg)
        usage = "usage: brain.py import-export <folder | export .zip | conversations.json> [--vault VAULT] [--write]"
        if not files or not Path(files[0]).expanduser().exists():
            print(usage, file=sys.stderr)
            sys.exit(2)
        if vault is not None and vault not in vaults():
            print(f"brain: no vault {vault!r} in {SHOWN} (vaults: {', '.join(vaults())})", file=sys.stderr)
            sys.exit(2)
        import_export(Path(files[0]).expanduser(), dry_run="--write" not in args, vault=vault)
        return
    try:
        hook = json.loads(sys.stdin.read() or "{}")
        if cmd == "context":
            print(context(hook))
        else:
            export(hook)
    except Exception as e:  # never break a session over memory
        print(f"brain: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
