---
name: recall
description: Look something up in the Obsidian brain (~/Brain: memories, decisions, customers, past sessions). Use when the user asks "what do we know about…", "what did we decide…", "did we talk about… before", or before starting work that past context would change.
---

# Recall

1. Vault: the routed one from the SessionStart "Brain" context. If unrouted, ask, or search only the vault the user names. Respect each vault's AGENTS.md.
2. If the vault's AGENTS.md / `00-About.md` names a knowledge repo, search it first: it's the main source of truth.
   Then search the vault's notes, then past sessions:
   - `rg -i -n "<terms>" ~/Brain/<Vault>/Memories ~/Brain/<Vault>/Decisions ~/Brain/<Vault>/Customers 2>/dev/null`
   - Past conversations: `rg -i -l "<terms>" ~/Brain/<Vault>/Sessions ~/Brain/Sessions 2>/dev/null` (session notes have frontmatter with title, date, cwd, tools).
3. Read the best matches and answer with the facts plus the note paths. Say clearly when nothing was found rather than guessing.
