# The settings file

`private/docs/share-layout.json` in the share. Every PC reads the same file. All paths are relative to the share, with `/`.

```json
{
  "version": 1,
  "keeper": "desk",
  "root": ["AGENTS.md", "README.md", "private"],
  "folders": {
    "private/docs": {"files": "any"},
    "private/research": {"files": "dated", "allow": ["README.md"]},
    "private/session-logs": {"files": "none"}
  },
  "hidden": ["private/auth"],
  "fixed": ["private/session-logs"],
  "max_file_mb": 25,
  "large_ok": ["private/backups/*"],
  "review_after_days": {"private/scans/*": 60},
  "report_dir": "private/reports/share-housekeeping",
  "archive": {"auto": false, "older_than_days": 14}
}
```

| Field | Meaning |
|---|---|
| `version` | Must be 1 |
| `keeper` | The host that reports on everything outside the message folders, so three PCs don't report the same thing. Without it, every PC does |
| `root` | Names allowed at the top, besides the `<from>-to-<to>` folders and the sync program's own folders |
| `folders` | The folder map. A folder beside a listed one that isn't listed itself is reported. `files` says what may lie directly in it: `any`; `dated` (`<topic>-YYYY-MM-DD.<type>`); `none` (only folders); `listed` (only what `allow` or the map names). `allow` takes names or patterns |
| `hidden` | Folders with keys or accounts. Never listed, never moved. A snapshot holds only hashes of their paths |
| `fixed` | Paths that other skills or programs have built in. `check` reports a missing one, `tidy` refuses to move it |
| `max_file_mb`, `large_ok` | Size limit, and patterns that may be larger. `*` also matches `/` |
| `review_after_days` | Pattern and days. An entry whose newest file is older is reported as a question |
| `report_dir` | Where `weekly` writes `<host>.md` |
| `archive` | `auto`: may `weekly` archive this PC's own threads? `older_than_days`: how long a thread is quiet first. Threads marked done don't wait |

Paths have no `/` at the end. The file is checked in full first: a missing file, a wrong type or an unknown `keeper` stops every command except `undo`, `compare` and `schedule`.
