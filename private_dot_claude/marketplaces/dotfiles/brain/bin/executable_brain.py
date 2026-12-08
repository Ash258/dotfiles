#!/usr/bin/env -S uv run --script
# /// script
# requires-python = "==3.14.*"
# dependencies = []
# ///
"""brain: Obsidian vault memory hooks for Claude Code.

  brain.py context    SessionStart: print routing rules and the routed vault's 00-About.md
  brain.py export     Stop/SessionEnd: write the conversation to <vault>/Sessions/
  brain.py route DIR  print the vault DIR routes to

Hook input is JSON on stdin (session_id, transcript_path, cwd, ...).
A vault is any folder directly under ~/Brain; without ~/Brain the hooks do nothing.
Routes: ~/.config/brain/routes, one "glob<TAB>Vault" per line, first match wins.
"""

import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path

BRAIN = Path.home() / "Brain"
INBOX = BRAIN / "Sessions"
ROUTES = Path.home() / ".config/brain/routes"
SYS_TAG = re.compile(r"<(system-reminder|command-[a-z-]+|local-command-[a-z-]+|ide_[a-z_]+)>.*?</\1>", re.S)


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


def context(hook: dict) -> str:
    vault = route(hook.get("cwd") or os.getcwd())
    if not vault:
        listed = ", ".join(f"~/Brain/{v}" for v in vaults())
        return (
            "# Brain (Obsidian memory)\n\n"
            f"This session's folder is not routed to a vault (vaults: {listed}).\n"
            "Don't read or write any vault unless I name one. "
            "The conversation is archived to ~/Brain/Sessions/ automatically."
        )
    path = BRAIN / vault
    about = path / "00-About.md"
    text = (
        "# Brain (Obsidian memory)\n\n"
        f"This session is routed to the **{vault}** vault: {path}\n"
        f"Follow {path}/AGENTS.md. Search Memories/ (and Decisions/, Customers/ where they exist) with rg "
        "before work; save durable facts as one file each in Memories/ after work.\n"
        "Never read or write the other vaults under ~/Brain from this session unless I ask."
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


def export(hook: dict) -> None:
    transcript = Path(hook.get("transcript_path") or "")
    if not transcript.is_file():
        return
    sid, cwd, title = hook.get("session_id") or "", hook.get("cwd"), None
    turns: list[dict] = []  # {"role", "texts", "tools"}, consecutive same-role records merged
    stamps: list[str] = []

    for raw in transcript.read_text(errors="replace").splitlines():
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue
        match rec.get("type"):
            case "custom-title":
                title = rec.get("customTitle") or title
                continue
            case "user" | "assistant" if not (rec.get("isSidechain") or rec.get("isMeta")):
                pass
            case _:
                continue
        cwd = cwd or rec.get("cwd")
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
        return
    title = title or asked[0]["texts"][0].splitlines()[0][:80]

    vault = route(cwd or "")
    folder = BRAIN / vault / "Sessions" if vault else INBOX
    folder.mkdir(parents=True, exist_ok=True)
    short = sid[:8] or "nosid"
    day = (stamps[0] if stamps else datetime.now(UTC).isoformat())[:10]
    slug = re.sub(r"[\s_-]+", "-", re.sub(r"[^\w\s-]", "", title).strip().lower())[:50].rstrip("-") or "session"
    note = next(folder.glob(f"*-{short}.md"), folder / f"{day}-{slug}-{short}.md")

    all_tools = sorted({tool_label(t) for turn in turns for t in turn["tools"]})
    header = "\n".join([
        "---",
        "type: session",
        f"vault: {vault.lower() if vault else 'unrouted'}",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        f"session_id: {sid}",
        f"started: {stamps[0] if stamps else ''}",
        f"updated: {stamps[-1] if stamps else ''}",
        f"cwd: {json.dumps(cwd or '', ensure_ascii=False)}",
        f"turns: {len(asked)}",
        f"tools: [{', '.join(all_tools)}]",
        f"transcript: {json.dumps(str(transcript), ensure_ascii=False)}",
        "---",
        "",
        f"# {title}",
    ])
    blocks = []
    for turn in turns:
        heading = "## 🧑 Me" if turn["role"] == "user" else "## 🤖 Claude"
        block = "\n\n".join([heading, *turn["texts"]])
        if turn["tools"]:
            counts = Counter(tool_label(t) for t in turn["tools"])
            block += "\n\n> Tools: " + ", ".join(f"{k}×{n}" if n > 1 else k for k, n in counts.items())
        blocks.append(block)

    tmp = note.with_suffix(".tmp")
    tmp.write_text("\n\n".join([header, *blocks]) + "\n")
    tmp.replace(note)


def main() -> None:
    cmd, *args = sys.argv[1:] or [""]
    if cmd == "route":
        print(route(args[0] if args else os.getcwd()) or "unrouted")
        return
    if cmd not in ("context", "export"):
        print(__doc__)
        return
    if not BRAIN.is_dir():  # this machine doesn't use the brain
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
