---
name: session-names
description: "Use when naming or renaming Synth Mux or Herdr spaces, tabs and agent sessions on this PC, or coloring its spaces: 'rename my spaces and sessions', 'give the tabs meaningful names', 'which tab is which', 'clean up the tab names', 'the tabs are just 1 and 2', 'tidy up Synth Mux', 'name this session', 'same color for a space on every PC', or when another skill has to name a new space, tab or session. Holds the naming rules (a space is the repository, a tab and its session share one name made of the project and the topic, a space's color is computed from its name) and renames existing ones by id, with the old names saved. Not for starting sessions (session-fanout), moving a tab to another space (session-fanout, references/herdr.md), seeing which session waits (session-watch), or renaming a repository, folder or branch."
capability: "Lists this PC's Synth Mux or Herdr spaces and tabs with the repository each works in and the names that break the rules (names.py list), renames the chosen ones by id after saving an undo plan and reads the result back (names.py apply), gives each space in the window the color computed from its name (names.py colors), and gives the steps for /rename in an idle session when the user asked for session names too."
side_effect_level: local_write
approval_required: false
requires_tools: "herdr-core (hc) with Synth Mux (synth-mux) or Herdr (herdr-app), Python 3.9+ (scripts/names.py), git. Optional: gh, to get a repository's current name; session-watch, to match sessions to tabs."
output_schema: "One table: space, tab, old name, new name; which spaces got a new color; then which sessions were renamed, which were left and why, and the undo file."
risk_class: low
---

# Name spaces, tabs and sessions

A name should tell the user what a tab is for without opening it, and mean the same on every PC.

## The rules

| What | Name | Example | Not |
|---|---|---|---|
| Space | The repository's current name on GitHub. One space per repository | `photo-gallery` | a theme (`Photo`), or an old folder name |
| Tab | `<project>-<topic>`: two to four lowercase words joined by hyphens, at most 40 characters | `gallery-crop-fix` | `1`, `claude`, `crop-fix`, `af-12xyz` |
| Session | The same name as its tab, from the start | `claude -n gallery-crop-fix` | a second name for the same work |
| Space color | Computed from the space's name by `names.py` | the same for `photo-gallery` on every PC | the color the app picks, or one picked by hand |

- **Space:** a folder or a git remote can still carry a name from before a rename, and it can differ between PCs. The
  GitHub name doesn't. A repository without a remote uses its folder name.
- **Project:** one word from the repository's name, or its usual short name. Take the word that tells it apart from the user's
  other repositories: `gallery` for `photo-gallery` when there is also a `photo-engine`. Lists of sessions don't show the space,
  so the name has to say the project itself. Use the same word in every tab of that repository.
- **Topic:** the result or the subject, not the tool or the step. A ticket id says nothing to a reader, so put it in the
  prompt.
- **Unique on this PC:** other sessions address a session by its name, and `agent-ops:session-fanout` refuses a tab name that exists.
- **Color:** it follows from the name alone, so a repository looks the same on every PC, and nobody chooses or stores it. Two names can
  get similar colors. Don't change the formula to avoid that: it would recolor every space on every PC.
- **Keep a good name.** Rename when the name is a number or a theme, lacks its project or is wrong for the work, not because
  a better word exists.
- Names show up in screenshots and shared lists. Leave out private names, people and customers.

## Rename existing ones

The script works with the Synth Mux window where Synth Mux is installed, also when a Herdr window is open too, and with Herdr
elsewhere. Both show the same spaces, but each keeps its own colors.

Only when the user asks, and only on this PC. The window also lists the spaces of connected PCs; a session there may be
renaming them at the same time.

1. `python <skill-dir>/scripts/names.py list` shows each space and tab with its repository and a `problem` when the name
   breaks a rule. The script can't know a project's usual short name: leave a tab whose first word is one.
   `"checked": false` means that GitHub didn't confirm the name in the remote: find it out before you use it.
2. Find out what each tab is for: its screen (`agent-ops:session-watch`'s `watch.py read`, or `hc read <t>`), and the first messages when
   the screen isn't enough. A session title can be old, and the work may have moved on.
3. Write the plan, with only the names that change, and run it:

   ```json
   {"spaces": [{"id": "sp1", "old": "Photo", "new": "photo-gallery"}],
    "tabs": [{"id": "tb1", "old": "2", "new": "gallery-crop-fix"}]}
   ```

   ```bash
   python <skill-dir>/scripts/names.py apply plan.json --backup undo.json
   ```

   Keep both files in a folder that git ignores. The script refuses the whole plan when a name changed since the list, and
   reads everything back at the end. `apply undo.json --backup other.json` puts the old names back,
   and leaves out what someone else has renamed since.
4. Leave the name of a space with several repositories: any one repository's name would be wrong for the other tabs. Rename
   its tabs, say which repositories it holds, and offer to move tabs out: `references/herdr.md` of `agent-ops:session-fanout`, "Move a
   tab to another space". The space gets its name when one repository is left.
5. Leave a tab that has no repository, such as a shell in the home folder, even when the list shows a `problem` for its
   name: there is no project to name it after. The same goes for a space without any repository. Report both as left.

## Color the spaces

```bash
python <skill-dir>/scripts/names.py colors
```

- `apply` does this itself for the spaces it renamed, and `agent-ops:session-fanout` for the spaces it makes. Run it when the user asks for the
  colors, or after another way of making spaces. `colors <id> ...` colors only those spaces.
- It needs an open window. Without ids it colors every space that window shows, also those of connected PCs, because each PC keeps
  its own list of colors. So it has to run once on every PC, after that PC has this version of the skill.
- Synth Mux builds since PR #7 of synthet/herdr-app give new and renamed spaces this color themselves, and keep a color picked by
  hand. With an older build or Herdr, only this command does it.
- There is no command for a color, so the script copies a small mod to `mods/space-colors` in the app's settings folder and opens it.
  The mod closes itself. Never write `shared.json` yourself: the open app overwrites it.
- It replaces colors that were picked by hand, and prints each old one. Tell the user before the first run.
- `not colored` means that the window didn't take it. Look at `synth-mux status` (or `herdr-app status`) for an error of the mod.

## Rename the sessions too

A tab name and a session name are separate, and only `/rename <name>` inside the session changes the second. When the
user's request covers sessions, that request allows typing this one command, with the steps in `references/herdr.md` of
`agent-ops:session-fanout`, "Run a UI command in open sessions". Do it only when all of this holds:

- the session is `idle` and its input line is empty. Text there can be the user's draft or a suggestion, and you can't tell;
- no other session is working with it by name. Messages between sessions on its screen, a shared queue or an agreed order
  mean that a new name would lose the next message. Leave it, and say when it can be renamed;
- it isn't your own session: give the user that line to type.

Check that the session list shows the new name before you go on to the next one.

## Report

Show the old and new names in one table, and say which spaces got a new color. Then list the sessions you left and why, the `/rename` lines that are the user's to
type, and where the undo file is.
