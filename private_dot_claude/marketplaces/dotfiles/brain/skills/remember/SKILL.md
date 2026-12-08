---
name: remember
description: Save a durable fact, preference, lesson or decision to the Obsidian brain (~/Brain). Use when the user says "remember this", "save this to my brain/vault", "note that…", or when a session produced a decision worth keeping.
---

# Remember

1. Pick the vault: the one the SessionStart "Brain" context routed this session to.
   If the session is unrouted, ask which vault under ~/Brain to use. Never move content between vaults, and follow each vault's AGENTS.md (some vaults are read-only for agents).
2. Check the vault's AGENTS.md for where things go. A vault may name a separate knowledge repo (its path is in the
   vault's `00-About.md`) for formal facts, runbooks and decisions: write those there, in that repo's format and
   conventions, and keep only personal notes in the vault. Never write the same fact to both.
3. Search first so you update instead of duplicating (in the vault, and in the knowledge repo if it has one): `rg -il "<key words>" ~/Brain/<Vault>/Memories ~/Brain/<Vault>/Decisions 2>/dev/null`
4. Write ONE note per fact:
   - Facts, preferences, lessons → `~/Brain/<Vault>/Memories/YYYY-MM-DD-short-slug.md`, frontmatter as in the vault's `Templates/Memory.md` (replace Templater `<% %>` tags with real values; set `source: claude-code`).
   - Decisions → `~/Brain/<Vault>/Decisions/YYYY-MM-DD-short-slug.md` per `Templates/Decision.md`, if the vault has one.
   - Include **Why:** and **How to apply:** lines.
5. Never store passwords, tokens, card, account or ID numbers.
6. Tell the user the file path you wrote, and whether it went to the vault or the knowledge repo.
