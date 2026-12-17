# Synth Term: links, fallback and traps

Seen on Windows with build v0.2.0+7de6f119 in December 2026, on several PCs. Items marked *source* were read in the
code, not tried.

## Links

| Link | Does |
|---|---|
| `warposs://launch/<layout name>` | Opens a saved layout, always in a new window. The name is the `name` field in the file, not the file name, and case doesn't matter |
| `warposs://action/new_window?path=<folder>` | Opens a window in that folder |
| `warposs://action/new_tab?path=<folder>` | Opens a tab in that folder, in the window that was last in front |

Forward slashes work in `path`. A layout link with no matching layout only writes a log line (*source*). Layouts are
YAML files in `launch_configurations` under the app's data folder, on Windows
`%APPDATA%\github\synthet.Warp\data`. `fanout.py` creates that folder when it is missing.

## Fallback: type into a tab

Use this only when the layout link fails, and only with the user's agreement. The user may be typing in the same app.

1. Open the folder with the `new_tab` link. Never type into a tab that already holds a session: keys can answer its question.
2. Focus the window and confirm that it is in front. A fresh tab's window title is its folder.
3. Type `claude -n <name> (Get-Content -Raw -LiteralPath '<prompt file>')` without submitting it. Some win-gui-mcp
   builds have no window parameter on `type_text`, so the text goes to whatever is in front.
4. Take a screenshot. Press Enter only when the command is in the new tab. Grey text after it is a suggestion and doesn't
   run. The window title alone isn't proof: the active tab can change after you read it.
5. If the text landed elsewhere, don't submit it. Clear it, and stop if it happens again.

## Traps

- **One process holds every window.** If the app crashes, every session in it ends. The crashes seen here came from
  Windows running out of commit (RAM plus pagefile), so check free memory before starting many sessions or a large build.
- **Finding the new window:** `launch_app` can return the old window, because the process is the same. Find the new one in
  `list_windows` by the title of its first tab.
- **Screenshots** from some win-gui-mcp builds are base64 text inside the result. Save them to a PNG and open that.
  Never print the raw result.
- **Trust:** a renamed or new folder asks for trust again, with "No, exit" selected. `fanout.py check` warns about it.
- **Renaming a tab** changes only its label. The session's own name comes from `claude -n`.
- **Prompt text:** with PowerShell 7, line breaks, quotes, `$`, `%` and non-English letters arrived unchanged. The prompt is
  a command-line argument, so for a long brief let it name a file to read.
- **The app's own test suite** can close every shell in the running app. Run only small subsets while sessions are open.
