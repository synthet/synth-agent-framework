---
name: accidental-data-loss-prevention
description: "Use before any command that irreversibly destroys data: SQL DROP, TRUNCATE or broad DELETE, deleting cloud storage, projects, secrets or keys, or removing a git worktree, branch, stash or folder. Also use before recommending such a deletion. Stop and get explicit user consent first."
capability: "Halt irreversible data-loss commands until the user gives explicit consent"
side_effect_level: read_only
approval_required: true
requires_tools: "None; applies to whichever tool would run the destructive command"
output_schema: "Impact statement, reason and an explicit consent request before any destructive action"
risk_class: high
license: Apache-2.0
metadata:
  version: v1
  publisher: google
---

# Accidental Data Loss Prevention

> Adapted from [GoogleCloudPlatform/data-agent-kit-plugin](https://github.com/GoogleCloudPlatform/data-agent-kit-plugin), Apache License 2.0. Changed here: the description was rewritten, contract metadata was added to the frontmatter, and the section on looking inside first was added.

> [!CAUTION]
>
> **STOP AND VERIFY**: Before running any command or tool that results in
> irreversible data loss, you **MUST** obtain explicit user consent.

## Look inside first

Before you run **or recommend** deleting a worktree, branch, stash or folder, check what it holds:

```bash
git -C <worktree> status --short --ignored   # uncommitted, untracked and ignored files
git log <branch> --not --remotes --oneline   # commits that are on no remote
git stash show -p --include-untracked <stash>
```

List anything that exists nowhere else, and keep it or ask. "Superseded" describes the ticket, not the
files beside it.

## Mandatory Procedure

1.  **Halt Execution**: Do **not** execute the command.
2.  **Request Consent**: Explain clearly to the user:
    -   The **impact** of this deletion.
    -   **Why** you believe this is necessary.
    -   A request for their **explicit approval** to proceed, in the question
        dialog (`AskUserQuestion`; Cursor: `AskQuestion`), naming the exact target.
3.  **Wait**: Only proceed if the user provides clear, affirmative consent in
    the dialog or the conversation. No answer is a no.
