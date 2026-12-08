---
name: remember
description: Save a durable fact, preference, lesson or decision to the Obsidian brain (~/Desktop/PROJECTS/Brain). Use when the user says "remember this", "save this to my brain/vault", "note that…", or when a session produced a decision worth keeping.
---

# Remember

1. Pick the vault: the one the SessionStart "Brain" context routed this session to.
   If the session is unrouted, ask which vault under ~/Desktop/PROJECTS/Brain to use. Never move content between vaults, and follow each vault's AGENTS.md (some vaults are read-only for agents).
2. Search first so you update instead of duplicating: `rg -il "<key words>" ~/Desktop/PROJECTS/Brain/<Vault>/Memories ~/Desktop/PROJECTS/Brain/<Vault>/Decisions 2>/dev/null`
3. Write ONE note per fact:
   - Facts, preferences, lessons → `~/Desktop/PROJECTS/Brain/<Vault>/Memories/YYYY-MM-DD-short-slug.md`, frontmatter as in the vault's `Templates/Memory.md` (replace Templater `<% %>` tags with real values; set `source: claude-code`).
   - Decisions → `~/Desktop/PROJECTS/Brain/<Vault>/Decisions/YYYY-MM-DD-short-slug.md` per `Templates/Decision.md`, if the vault has one.
   - Include **Why:** and **How to apply:** lines.
4. Never store passwords, tokens, card, account or ID numbers.
5. Tell the user the file path you wrote.
