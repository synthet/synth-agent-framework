# Tasks: update every safe checkout on every paired PC with one command

Spec: [spec.md](spec.md)

| ID | Task | Owner role | Files | Depends on | ACs | Verification |
|---|---|---|---|---|---|---|
| T-1 | repo-inventory: skip unreadable links and run the snapshot on a peer that lacks the skill. Send the script over ssh stdin, with a per-peer interpreter in the config. Pattern: `ssh_commands` config and `fetch_ssh` in the same file. | agent | .claude/skills/repo-inventory/ |  | AC-1, AC-2 | python -I -m unittest discover -s .claude/skills/repo-inventory/scripts -p "test_*.py" |
| T-2 | fast-forward: add a `tracker-ff` row for a checkout whose only tracked change is the agent-flow snapshot. Import origin's tickets first, fast-forward, export, then prove no ticket was lost. Pattern: the `archive-ff` row (backup, verify, then ff). | agent | .claude/skills/fast-forward/, tests/test_fast_forward.py |  | AC-3, AC-4, AC-5, AC-12 | pytest tests/test_fast_forward.py |
| T-3 | New cross-pc skill update-checkouts, read-only part: fetch and plan on this PC and each configured peer, and print one table with reasons, live sessions and unreachable PCs. Pattern: find_peer_session.py in the cross-pc handoff skill. | agent | .claude/skills/cross-pc-update-checkouts/, .agent/setup/library.json | T-1, T-2 | AC-6, AC-7, AC-8 | unittest of the new script with fake peers; sync --check |
| T-4 | update-checkouts apply: run the approved rows through fast_forward.py on each PC, refuse stale rows, then check again and report. Update the fast-forward rule that limits peers to inventory and plan. Pattern: `apply_plan` in fast_forward.py. | agent | .claude/skills/cross-pc-update-checkouts/, .agent/setup/library.json, .claude/skills/fast-forward/references/details.md | T-3 | AC-8, AC-9, AC-10, AC-11 | unittest with temporary repositories; one real run approved by the owner |
