"""Group what collect.py read into development tracks. Nothing here reads a file or runs a command.

A track is an epic, or loose work that shares a subject. Tickets, pull requests and branches are placed by hard links:
the epic, a ticket id in a branch, title or "Refs" line. Sessions are attached to the tracks they worked on, but never
join two tracks: one session often works on several. Whatever fits nowhere is listed, so the counts always add up.
"""
from __future__ import annotations

import itertools
import re
from datetime import datetime

OPEN = ("claimed", "in_progress", "review", "blocked")
STATUS = {"review": "waiting for its review", "in_progress": "in progress"}
USER_LABELS = ("needs-human", "needs-owner-decision", "needs-user")
TYPES = {"feat", "fix", "docs", "doc", "chore", "test", "tests", "refactor", "ci", "build", "perf", "style", "revert"}
UPKEEP = re.compile(r"chore\((?:tracker|agent-flow|backlog|tickets?)\)!?:", re.I)
DEFAULTS = {"", "HEAD", "main", "master", "detached HEAD"}
# How much one digest shows, from most to least: blocks, items per list, characters per item. The largest unfinished
# tracks always keep their blocks: they are what a recap is about.
LEVELS = ((10, 3, 95), (8, 3, 80), (8, 2, 70), (8, 1, 60), (8, 1, 40), (8, 1, 25))
KINDS = ("tickets", "pull requests", "branches", "sessions")
# What a ticket id looks like: a prefix and five characters, with a digit where only the text could tell.
BRANCH_ID = re.compile(r"^af/([a-z][a-z0-9]*-[a-z0-9]{5})(?![a-z0-9])", re.I)
TEXT_ID = re.compile(r"(?<![\w/-])([a-z][a-z0-9]*-(?=[a-z]*[0-9])[a-z0-9]{5})(?![\w-])", re.I)
REFS = re.compile(r"\b(?:refs?|closes?|fix(?:es)?|resolves?)\b[:\s]+(?=(.{0,400}))", re.I | re.S)
# What can stand between a "Refs" and its ids, one piece at a time. Anything else ends the list, so prose names no ticket.
FILLER = re.compile(r"[,;]\s*|[ \t&+`*#\[\]/]+|(?:and|the|agent-flow|tickets?|epics?|issues?|tasks?)\b|\d+\b|"
                    r"[a-z][a-z0-9]*-[a-z0-9]{5}(?![\w-])", re.I)
NOTE = re.compile(r"\]?\([^()\n]*\)")  # "(a note)" or the address of a link
BULLET = re.compile(r"[-*\u2022][ \t]+")


def clip(value: object, limit: int | None) -> str:
    line = " ".join(str(value or "").split())
    return line if limit is None or len(line) <= limit else line[: limit - 3].rstrip() + "..."


class Ids:
    """Finds the known ticket ids in a text. "af-" also starts every branch name, so only known ids count."""

    def __init__(self, known: dict[str, dict]) -> None:
        self.known = known
        prefixes = sorted({i.rpartition("-")[0].lower() for i in known if "-" in i}, key=len, reverse=True)
        self.pattern = re.compile(
            rf"(?<![a-z0-9])(?=((?:{'|'.join(map(re.escape, prefixes))})-[a-z0-9]+)(?![a-z0-9]))", re.I) if prefixes else None

    def find(self, value: str) -> list[str]:
        if not self.pattern or not value:
            return []
        return list(dict.fromkeys(i for m in self.pattern.finditer(value) if (i := m[1].lower()) in self.known))

    def listed(self, text: str) -> list[str]:
        """The ids of the list a text starts with: "a (note), b and c. Follow-up: d" names three."""
        if not self.pattern:
            return []
        if BULLET.match(text):
            lines = itertools.takewhile(BULLET.match, text.splitlines())
            return [i for line in lines for i in self.listed(line[2:].lstrip())[:1]]
        found, at = [], 0
        while at < len(text):
            id_ = self.pattern.match(text, at)
            if id_ and id_[1].lower() in self.known:
                found.append(id_[1].lower())
                at = id_.end(1)
            elif part := (found and NOTE.match(text, at)) or FILLER.match(text, at) or (not found and re.compile(r"\(").match(text, at)):
                at = part.end()
            else:
                break
        return found

    def all_of(self, pr: dict) -> list[str]:
        """The tickets a pull request is for: its branch says it best, then its title, then its "Refs" lines. One that
        only publishes the ticket file names tickets it did not work on."""
        if UPKEEP.match(pr.get("title") or ""):
            return []
        refs = [i for m in REFS.finditer(pr.get("body") or "") for i in self.listed(m[1])]
        return list(dict.fromkeys(self.find(pr.get("headRefName") or "")[:1] + self.find(pr.get("title") or "") + refs))

    def of_pr(self, pr: dict) -> str | None:
        return next(iter(self.all_of(pr)), None)

    def merged(self, prs: list[dict]) -> dict[str, int]:
        """The tickets whose pull request is merged, whatever their status says, with its number."""
        found: dict[str, int] = {}
        for pr in prs:
            for id_ in self.all_of(pr):
                found.setdefault(id_, pr["number"])
        return found

    def unknown(self, pr: dict) -> str | None:
        """The ticket a pull request names when no tracker here holds it: nobody here can tell whether it was reviewed."""
        if named := BRANCH_ID.match(pr.get("headRefName") or ""):
            known = named[1].lower() in self.known or named[1].partition("-")[0].lower() in TYPES  # af/fix-login-page
            return None if known else named[1].lower()
        if self.of_pr(pr):
            return None
        text = " ".join(m[1].partition("\n")[0] for m in REFS.finditer(pr.get("body") or ""))
        return next((i for m in TEXT_ID.finditer(text) if (i := m[1].lower()) not in self.known), None)


def area(title: str) -> str:
    """The subject a title names: the scope in "fix(scope): ..." or the words before the colon in "scope: ..."."""
    scoped = re.match(r"\w+\(([^)]+)\)!?:", title)
    plain = None if scoped else re.match(r"([^:]{2,40}):\s", title)
    if not scoped and (not plain or len(plain[1].split()) > 4):
        return ""
    name = re.split(r"[,/ ]", (scoped or plain)[1].strip().lower().lstrip("/"))[0] if scoped else \
        "-".join(plain[1].strip().lower().lstrip("/").split())
    return "" if name.rstrip("!") in TYPES else name


def plain_title(title: str) -> str:
    """A title without the number or ticket id at its end, to compare titles of several repositories."""
    return re.sub(r"\s*\([^()]*\)$", "", title).strip().lower()


def named_in(branch: str, words: str) -> bool:
    """Whether a text names a branch, or the ticket id in the branch's name (the tracker here may not know it)."""
    if branch in DEFAULTS:
        return False
    ids = re.findall(r"(?<![a-z0-9])[a-z][a-z0-9]*-(?=[a-z]*\d)[a-z0-9]{5}(?![a-z0-9])", branch.lower())
    return branch.lower() in words or any(i in words for i in ids)


def owned_by(owner: str | None, session: str) -> bool:
    """A ticket's owner is "<harness>:<start of the session id>"."""
    start = (owner or "").rpartition(":")[2]
    return len(start) >= 8 and session.startswith(start)


class Builder:
    def __init__(self, repos: list[dict], sessions: list[dict], since: datetime, now: datetime) -> None:
        self.repos, self.sessions = repos, sessions
        self.since, self.now = since.isoformat(), now.isoformat()
        self.tickets: dict[str, dict] = {}
        for repo in repos:
            for t in repo["tickets"].values():
                known = self.tickets.get(t["id"].lower())
                if not known or (t.get("updated_at") or "") > (known.get("updated_at") or ""):
                    self.tickets[t["id"].lower()] = {**t, "repo": repo["name"]}
        self.ids = Ids(self.tickets)
        self.children: dict[str, list[dict]] = {}
        for t in self.tickets.values():
            if t.get("parent"):
                self.children.setdefault(t["parent"].lower(), []).append(t)
        self.tracks: dict[tuple, dict] = {}
        self.loose: list[dict] = []
        self.unplaced: dict[str, list] = {"branches": [], "sessions": []}
        self.totals = dict.fromkeys(KINDS, 0)
        self.of_ticket: dict[str, tuple] = {}
        self.of_pr: dict[tuple, tuple] = {}
        self.of_branch: dict[tuple, tuple] = {}
        self.merged_pr: dict[str, str] = {}

    # -------------------------------------------------------------- placing

    def epic(self, ticket: dict) -> dict | None:
        seen = set()
        while ticket and ticket["id"] not in seen:
            seen.add(ticket["id"])
            if ticket.get("type") == "epic":
                return ticket
            ticket = self.tickets.get((ticket.get("parent") or "").lower())
        return None

    def track(self, key: tuple, title: str, epic: dict | None = None) -> dict:
        return self.tracks.setdefault(key, {
            "title": title, "epic": epic, "repos": [], "tickets": [], "prs": [], "branches": [], "sessions": [], "commits": 0})

    def put(self, unit: dict, key: tuple, title: str, epic: dict | None = None) -> None:
        """A unit is a ticket with its pull requests and branches, or one of those without a ticket."""
        track = self.track(key, title, epic)
        if unit["repo"] not in track["repos"]:
            track["repos"].append(unit["repo"])
        if unit["ticket"]:
            track["tickets"].append(unit["ticket"])
            self.of_ticket[unit["ticket"]["id"].lower()] = key
        for pr in unit["prs"]:
            track["prs"].append(pr)
            self.of_pr[(pr["repo"], pr["number"])] = key
            if pr["repo"] not in track["repos"]:
                track["repos"].append(pr["repo"])
        for branch in unit["branches"]:
            track["branches"].append(branch)
            self.of_branch[(branch["repo"], branch["name"])] = key
        track["commits"] += unit.get("commits", 0)

    def units(self) -> list[dict]:
        by_ticket: dict[str, dict] = {}
        rest: list[dict] = []

        def unit(repo: str, ticket: dict | None = None, **parts: object) -> dict:
            return {"repo": repo, "ticket": ticket, "prs": [], "branches": [], **parts}

        def for_ticket(id_: str) -> dict:
            t = self.tickets[id_]
            return by_ticket.setdefault(id_, unit(t["repo"], None if t.get("type") == "epic" else t, about=t))

        for id_, t in self.tickets.items():
            if t.get("type") != "epic" and (t["status"] in OPEN or (
                    t["status"] == "done" and (t.get("closed_at") or "") >= self.since[:19])):
                for_ticket(id_)
        named_branch = {(t["repo"], t["branch"]): i for i, t in self.tickets.items() if t.get("branch")}
        heads: dict[tuple, dict] = {}
        for repo in self.repos:
            for pr in repo["prs"]:
                pr = {**pr, "repo": repo["name"]}
                named = self.ids.all_of(pr)
                if not named and not UPKEEP.match(pr["title"]):
                    named = [i for i in [named_branch.get((repo["name"], pr.get("headRefName")))] if i]
                id_ = next(iter(named), None)
                for i in named if pr.get("mergedAt") else ():
                    elsewhere = repo["name"] if repo["name"] != self.tickets[i]["repo"] else ""
                    self.merged_pr.setdefault(i, f"{elsewhere}#{pr['number']}")
                pr["ticket"], pr["unknown_ticket"] = id_, self.ids.unknown(pr)
                pr.pop("body", None)
                home = for_ticket(id_) if id_ else unit(repo["name"])
                home["prs"].append(pr)
                if not id_:
                    rest.append(home)
                heads[(repo["name"], pr.get("headRefName"))] = home
            for branch in repo["branches"]:
                branch = {**branch, "repo": repo["name"]}
                key = (repo["name"], branch["name"])
                id_ = named_branch.get(key) or next(iter(self.ids.find(branch["name"])), None)
                home = heads.get(key) or (for_ticket(id_) if id_ else None)
                if home:
                    t = home.get("about") or {}
                    branch["ticket"] = (t.get("id") or "").lower()
                    if t.get("status") in ("done", "cancelled"):
                        closed = (t.get("closed_at") or t.get("updated_at") or "")[:19]
                        why = ("leftover, its ticket is " + t["status"] if branch["last"][:19] <= closed
                               else "leftover, but changed after its ticket was closed")
                        branch["note"] = "; ".join(filter(None, (why, branch.get("note"))))
                    home["branches"].append(branch)
                else:
                    self.unplaced["branches"].append(branch)
            # A branch that was only cut from a leftover one holds nothing of its own.
            here = [b for u in (*by_ticket.values(), *rest) for b in u["branches"] if b["repo"] == repo["name"]]
            old = {b["tip"]: b["name"] for b in here if b.get("tip") and b.get("note", "").startswith("leftover")}
            for b in here + [b for b in self.unplaced["branches"] if b["repo"] == repo["name"]]:
                if b.get("tip") in old and not b.get("note") and not b["uncommitted"]:
                    b["note"] = f"leftover, same commits as {old[b['tip']]}"
            for subject in repo["direct"]:
                found = self.ids.find(subject)
                if found:
                    home = for_ticket(found[0])
                    home["commits"] = home.get("commits", 0) + 1
                else:
                    rest.append(unit(repo["name"], subject=subject, commits=1))
        units = list(by_ticket.values()) + rest
        self.totals["tickets"] = sum(bool(u["ticket"]) for u in units)
        self.totals["pull requests"] = sum(len(u["prs"]) for u in units)
        self.totals["branches"] = sum(len(u["branches"]) for u in units) + len(self.unplaced["branches"])
        return units

    @staticmethod
    def upkeep(unit: dict) -> bool:
        titles = [pr["title"] for pr in unit["prs"]] or [(unit.get("about") or {}).get("title") or unit.get("subject") or ""]
        return all(UPKEEP.match(title) for title in titles)

    @staticmethod
    def subject(unit: dict) -> str:
        titles = [pr["title"] for pr in unit["prs"]] + [(unit.get("about") or {}).get("title") or "", unit.get("subject") or ""]
        return next((name for title in titles if title and (name := area(title))), "")

    def place(self) -> None:
        subjects: dict[tuple, list[dict]] = {}
        single: list[dict] = []
        units = self.units()
        same: dict[str, set[str]] = {}  # one change made in several repositories
        for unit in units:
            for pr in unit["prs"]:
                same.setdefault(plain_title(pr["title"]), set()).add(pr["repo"])
        for unit in units:
            epic = self.epic(unit["about"]) if unit.get("about") else None
            if epic:
                self.put(unit, ("epic", epic["id"]), epic["title"], epic)
            elif self.upkeep(unit):
                self.put(unit, ("upkeep", unit["repo"]), "ticket file upkeep")  # publishing tickets is no line of work
            elif title := next((pr["title"] for pr in unit["prs"] if len(same[plain_title(pr["title"])]) > 1), ""):
                self.put(unit, ("sweep", plain_title(title)), title)
            elif name := self.subject(unit):
                subjects.setdefault((unit["repo"], name), []).append(unit)
            else:
                single.append(unit)
        for (repo, name), units in subjects.items():
            if len(units) > 1:
                for unit in units:
                    self.put(unit, ("subject", repo, name), name)
            else:
                single += units
        # What one session did in one repository, when nothing else says what belongs together.
        by_session: dict[tuple, list[dict]] = {}
        for unit in single:
            owner = next((s for s in self.sessions if unit["ticket"] and s["title"]
                          and owned_by(unit["ticket"].get("owner"), s["id"])), None)
            by_session.setdefault((unit["repo"], owner["id"] if owner else ""), []).append(unit)
        titles = {s["id"]: s["title"] for s in self.sessions}
        for (repo, session), units in by_session.items():
            for unit in units:
                if session and len(units) > 1:
                    self.put(unit, ("session", repo, session), titles[session])
                else:
                    self.put(unit, ("small", repo), "smaller work")

    def attach(self) -> None:
        names = {key: repo["name"] for repo in self.repos for key in repo["keys"]}
        for s in self.sessions:
            keys: dict[tuple, int] = {}
            owned = [t for t in self.tickets.values() if owned_by(t.get("owner"), s["id"])]
            for t in owned:
                key = self.of_ticket.get(t["id"].lower())
                epic = self.epic(t)
                if not key and epic and ("epic", epic["id"]) in self.tracks:
                    key = ("epic", epic["id"])
                if key:
                    keys[key] = keys.get(key, 0) + 1
            links = [self.of_pr.get((names.get(f"github.com/{name}"), number)) for name, number in s.get("prs", ())]
            links += [self.of_branch.get((s.get("repo"), b)) for b in s.get("branches", ()) if b not in DEFAULTS]
            log = s.get("log")
            if log and not keys and not any(links):
                links += [self.of_ticket.get(i) for i in self.ids.find(" ".join(log["goal"] + log["done"] + log["open"]))]
            for key in filter(None, links):
                keys[key] = keys.get(key, 0) + 1
            real = {k: n for k, n in keys.items() if k[0] not in ("small", "upkeep")} or keys
            if not (real or s.get("repo") or s.get("outside")):
                continue  # another project's session: outside this recap
            self.totals["sessions"] += 1
            row = {"id": s["id"], "title": s["title"] or f"untitled session {s['id'][:8]}", "at": s["at"],
                   "host": s.get("host") or "this PC", "repo": s.get("repo") or s.get("outside")}
            if not real and log and (log["open"] or log["waiting"]):
                # Work that only its session's log tells about, often on another PC. A branch the log names belongs to it.
                words = " ".join(log["goal"] + log["done"] + log["open"]).lower()
                key = ("session", row["repo"], s["id"])
                track = self.track(key, row["title"])
                track["repos"].append(row["repo"])
                for b in [b for b in self.unplaced["branches"] if b["repo"] == row["repo"] and named_in(b["name"], words)]:
                    self.unplaced["branches"].remove(b)
                    track["branches"].append(b)
                real = {key: 1}
            if not real:
                self.unplaced["sessions"].append({**row, "log": log} if log else row)
                continue
            # Its open items are listed once, on the track where it did most of its work.
            main = max(real, key=lambda k: real[k])
            for key in real:
                self.tracks[key]["sessions"].append({**row, "log": log} if log and key == main else row)

    # -------------------------------------------------------------- describing

    def merged(self, ticket: dict) -> str:
        return self.merged_pr.get(ticket["id"].lower()) or (f"#{ticket['merged_pr']}" if ticket.get("merged_pr") else "")

    def below(self, epic: dict, seen: set[str] | None = None) -> tuple[list[dict], list[dict]]:
        """An epic's tickets at any depth, and the epics in it with open work. The tickets of those are tracks of their own."""
        seen = set() if seen is None else seen
        kids, open_epics, todo = [], [], [epic["id"].lower()]
        seen.add(todo[0])
        while todo:
            for k in self.children.get(todo.pop(), []):
                if k["id"].lower() in seen:
                    continue
                seen.add(k["id"].lower())
                if k.get("type") == "epic":
                    inner, deeper = self.below(k, seen)
                    if k["status"] not in ("done", "cancelled") or deeper or any(t["status"] != "done" for t in inner):
                        open_epics.append(k)
                    continue
                kids += [k] * (k["status"] != "cancelled")
                todo.append(k["id"].lower())
        return kids, open_epics

    def describe(self, key: tuple, track: dict) -> dict:
        epic = track["epic"]
        kids, open_epics = self.below(epic) if epic else (track["tickets"], [])
        landed_prs = [pr for pr in track["prs"] if pr.get("mergedAt")]
        open_prs = [pr for pr in track["prs"] if not pr.get("mergedAt")]
        # One merged pull request doesn't finish a ticket that has more open work.
        more = {pr.get("ticket") for pr in open_prs} | {
            b.get("ticket") for b in track["branches"] if not b.get("note", "").startswith("leftover")}
        to_close, flight = [], []
        for t in track["tickets"]:
            if t["status"] in OPEN:
                number = self.merged(t)
                (to_close if number and t["status"] != "blocked" and t["id"].lower() not in more else flight).append({**t, "merged_pr": number})
        ready_merged = [{**k, "merged_pr": self.merged(k)} for k in kids if k["status"] == "ready" and self.merged(k)]
        to_close += [k for k in ready_merged if k["id"].lower() not in more]
        partly = [k for k in ready_merged if k["id"].lower() in more]
        merged_ids = {k["id"] for k in ready_merged}
        waiting = [k for k in kids if k["status"] in ("ready", "backlog") and k["id"] not in merged_ids]
        done_now = [t for t in track["tickets"] if t["status"] == "done"]
        live = [t for t in flight if t["status"] in ("claimed", "in_progress") and (t.get("lease_until") or "") > self.now]
        idle = [t for t in flight if t["status"] in ("claimed", "in_progress") and t not in live]
        review = [t for t in flight if t["status"] == "review"]
        blocked = [t for t in flight if t["status"] == "blocked"]
        def held(part: dict) -> bool:  # work on a blocked ticket doesn't make a track move
            return self.tickets.get(part.get("ticket") or "", {}).get("status") == "blocked"

        fresh_prs = [pr for pr in open_prs if not pr.get("stale") and not held(pr)]
        code = [b for b in track["branches"] if not b.get("note", "").startswith("leftover") and not held(b)]
        moved = bool(done_now or landed_prs or track["commits"])
        complete = bool(epic and kids and not (open_prs or code or flight or open_epics) and all(k["status"] == "done" for k in kids))
        # An old draft or an expired claim is a next step of a track that landed work, not a sign that the track stands still.
        if complete:
            stage = "finished"
        elif review or any(not pr.get("isDraft") for pr in fresh_prs):
            stage = "in review"
        elif live or fresh_prs or code:
            stage = "building"
        elif blocked and not idle and not any(k["status"] == "ready" and not k.get("blocked_by") for k in waiting):
            stage = "blocked"
        elif (idle or open_prs) and not moved:
            stage = "stalled"
        elif waiting or ready_merged or to_close or flight or open_prs or open_epics:
            stage = "landed, more to do" if moved else "planned"
        elif any((s.get("log") or {}).get("open") for s in track["sessions"]) and not (done_now or landed_prs):
            stage = "open in a session"
        else:
            stage = "finished"
        counts = {"planned": len(waiting), "building": len(live) + len(idle) + len(partly), "in review": len(review), "blocked": len(blocked),
                  "merged, to close": len(to_close), "done": sum(k["status"] == "done" for k in kids)}
        dates = [t.get("updated_at") or "" for t in track["tickets"]] + [s["at"] for s in track["sessions"]]
        dates += [pr.get("mergedAt") or pr.get("updatedAt") or "" for pr in track["prs"]]
        dates += [b["last"] for b in track["branches"]]
        name = {"epic": key[-1], "sweep": key[-1], "subject": ":".join(key[1:]), "session": key[-1][:8]}.get(key[0], f"{key[0]}:{key[1]}")
        return {
            "key": name, "kind": key[0], "title": clip(track["title"], 160), "stage": stage, "repositories": track["repos"],
            "tickets_total": len(kids), "tickets_by_stage": {k: n for k, n in counts.items() if n},
            "landed_tickets": [{"id": t["id"], "title": t["title"]} for t in done_now], "landed_prs": landed_prs,
            "open_prs": open_prs, "branches": track["branches"], "direct_commits": track["commits"],
            "now": self.now_steps(open_prs, blocked, idle, live, review),
            "next": self.next_steps(to_close, partly, waiting, open_epics, epic if complete else None),
            "planned": [{"id": t["id"], "title": t["title"], "status": t["status"], "waits_for": t.get("blocked_by") or []}
                        for t in waiting],
            "ticket_ids": sorted({t["id"].lower() for t in [*kids, *track["tickets"]]}),
            "sessions": sorted(track["sessions"], key=lambda s: s["at"], reverse=True),
            "last_activity": max(dates, default="")[:16],
            "size": len(done_now) + len(landed_prs) + 2 * len(flight) + 2 * len(open_prs) + 2 * len(track["branches"])
            + len(track["sessions"]) + min(track["commits"], 5),
        }

    def now_steps(self, open_prs, blocked, idle, live, review) -> list[str]:
        steps = []
        for pr in open_prs:
            missing = pr.get("unknown_ticket")
            named = missing or pr.get("ticket")
            name = f"{pr['repo']}#{pr['number']}" + (f" ({named})" if named else "")
            if pr.get("mergeable") == "CONFLICTING":
                steps.append(f"{name}: resolve its conflicts")
            elif pr.get("checks") == "failing":
                steps.append(f"{name}: fix its failing checks")
            elif pr.get("isDraft"):
                steps.append(f"{name}: finish the draft")
            elif pr.get("reviewDecision") == "CHANGES_REQUESTED":
                steps.append(f"{name}: make the changes its reviewer asked for")
            elif pr.get("checks") == "passing" and pr.get("mergeable") == "MERGEABLE":
                t = self.tickets.get(pr.get("ticket") or "", {})
                if t.get("status") in OPEN:
                    steps.append(f"{name}: its ticket is {STATUS.get(t['status'], t['status'])} (checks pass, no conflicts)")
                elif missing:
                    steps.append(f"{name}: review unknown, its ticket isn't in a tracker here (checks pass, no conflicts)")
                else:
                    steps.append(f"{name}: ready to merge (checks pass, no conflicts)")
            else:
                steps.append(f"{name}: open, checks {pr.get('checks', 'unknown')}")
            if pr.get("stale"):
                steps[-1] += f" (no change since {(pr.get('updatedAt') or 'before the period')[:10]})"
        with_pr = " ".join(pr.get("headRefName") or "" for pr in open_prs)
        steps += [f"{t['id']}: in review{', needs a person' if 'needs-human' in (t.get('labels') or []) else ''}: {clip(t['title'], 80)}"
                  for t in review if t["id"] not in with_pr]
        steps += [f"{t['id']}: being worked on by {t.get('owner')}: {clip(t['title'], 80)}" for t in live]
        steps += [f"{t['id']}: blocked until {clip(t.get('unblock_condition') or t.get('blocked_reason') or 'not said', 160)}"
                  for t in blocked]
        steps += [f"{t['id']}: claimed by {t.get('owner')}, lease expired: {clip(t['title'], 80)}" for t in idle]
        return steps

    @staticmethod
    def next_steps(to_close, partly, waiting, open_epics, complete) -> list[str]:
        steps = []
        if to_close:
            steps.append("close if complete, its PR is merged: " + ", ".join(f"{t['id']} ({t['merged_pr']})" for t in to_close))
        steps += [f"finish what is left of {t['id']}: its PR {t['merged_pr']} is merged, but there is more unfinished work" for t in partly]
        ready = sorted((k for k in waiting if k["status"] == "ready" and not k.get("blocked_by")),
                       key=lambda k: (k.get("priority") or "p9", k["id"]))
        if ready:
            steps.append(f"start {ready[0]['id']} ({ready[0].get('priority')}): {clip(ready[0]['title'], 110)}"
                         + (f"; {len(ready) - 1} more ready" if len(ready) > 1 else ""))
        elif waiting:
            steps.append(f"{len(waiting)} planned, none ready to start: {waiting[0]['id']} {clip(waiting[0]['title'], 80)}"
                         + (f"; +{len(waiting) - 1} more" if len(waiting) > 1 else ""))
        steps += [f"epic {e['id']} in it still has open work: {clip(e['title'], 80)}" for e in open_epics]
        if complete and complete["status"] != "done":
            steps.append(f"close the epic {complete['id']}: every ticket is done")
        return steps

    def build(self) -> dict:
        self.place()
        self.attach()
        rows = [self.describe(key, track) for key, track in self.tracks.items()]
        rows.sort(key=lambda t: (t["kind"] in ("small", "upkeep"), -t["size"], t["last_activity"]))
        small = [t for t in rows if t["kind"] in ("small", "upkeep")]
        in_small = {"tickets": sum(len(self.tracks[k]["tickets"]) for k in self.tracks if k[0] in ("small", "upkeep")),
                    "pull requests": sum(len(self.tracks[k]["prs"]) for k in self.tracks if k[0] in ("small", "upkeep")),
                    "branches": sum(len(self.tracks[k]["branches"]) for k in self.tracks if k[0] in ("small", "upkeep"))}
        grouped = {s["id"] for t in rows if t not in small for s in t["sessions"]}
        in_small["sessions"] = len({s["id"] for t in small for s in t["sessions"]} - grouped)
        coverage = {}
        for kind in KINDS:
            out = len(self.unplaced.get(kind, []))
            coverage[kind] = {"total": self.totals[kind], "in_tracks": self.totals[kind] - in_small[kind] - out,
                              "smaller_work": in_small[kind], "unplaced": out}
        statuses = {i: t["status"] for i, t in self.tickets.items()}
        for row in rows:
            for s in row["sessions"]:
                self.annotate(s, statuses)
        for s in self.unplaced["sessions"]:
            self.annotate(s, statuses)
        others: dict[str, str] = {}
        for s in self.sessions:
            if s.get("host"):
                others[s["host"]] = max(others.get(s["host"], ""), s["at"])
        for_user = [{"id": t["id"], "title": t["title"], "status": t["status"], "label": label, "at": t.get("updated_at") or ""}
                    for t in self.tickets.values() if t["status"] not in ("done", "cancelled")
                    for label in [next((x for x in t.get("labels") or [] if x in USER_LABELS), "")] if label]
        return {"tracks": [t for t in rows if t not in small], "smaller_work": small, "unplaced": self.unplaced,
                "coverage": coverage, "other_pcs": dict(sorted(others.items())),
                "for_user": sorted(for_user, key=lambda t: t["at"], reverse=True)}

    def annotate(self, session: dict, statuses: dict[str, str]) -> None:
        """A log is a dated claim: next to each ticket it names, say what the tracker says now."""
        if not session.get("log"):
            return
        log = dict(session["log"])
        for part in ("open", "waiting"):
            log[part] = [item + (f" [now {', '.join(f'{i} {statuses[i]}' for i in found)}]"
                                 if (found := self.ids.find(item)) else "") for item in log[part]]
        log.pop("done", None)
        session["log"] = log


# ------------------------------------------------------------------ text

def some(items: list[str], limit: int | None, mark: str = "; ") -> str:
    shown = items if limit is None else items[:limit]
    return mark.join(shown) + (f"{mark}+{len(items) - len(shown)} more" if len(items) > len(shown) else "")


def branch_line(b: dict) -> str:
    facts = [f"{b['ahead']} commits not merged"] * bool(b.get("ahead"))
    facts += [f"{b['unpushed']} not pushed"] * bool(b.get("unpushed"))
    facts += [f"{b['uncommitted']} uncommitted files"] * bool(b.get("uncommitted"))
    facts += ["only on the remote"] * bool(b.get("remote")) + [b.get("note")] * bool(b.get("note"))
    return f"{branch_name(b)} ({', '.join(facts)}; {b['last'][:10]})"


def branch_name(b: dict) -> str:
    clone = re.split(r"[\\/]", b.get("clone") or "")[-1]
    return f"{b['repo']} {b['name']}" + (f" in {clone}" if clone else "")


def code_line(t: dict, few: int | None) -> str:
    """Every branch and working tree with unfinished code: the first ones with their facts, the rest by name."""
    rows = sorted(t["branches"], key=lambda b: b.get("note", "").startswith("leftover"))
    shown = rows if few is None else rows[:few]
    return "unfinished code: " + "; ".join([branch_line(b) for b in shown] + [branch_name(b) for b in rows[len(shown):]]) if rows else ""


def steps(items: list[str], shown: int | None, chars: int) -> str:
    """The first steps in words and the rest by id, so that nothing open gets lost when a list is shortened."""
    if shown is None:
        return "; ".join(items)
    text = [x if x.startswith("close if") else clip(x, chars + 25) for x in items[:shown]]
    text += [x if x.startswith("close if") else x.partition(": ")[0] for x in items[shown:]]
    return "; ".join(text)


def landed_line(t: dict, few: int | None, chars: int) -> str:
    # What was built says more than its docs and chores.
    order = sorted(t["landed_prs"], key=lambda pr: not re.match(r"(feat|fix|perf|refactor)\b", pr["title"]))
    merged = [f"{pr['repo']}#{pr['number']} {clip(pr['title'], chars)}" for pr in order]
    numbers = f"{len(t['landed_tickets'])} tickets, {len(merged)} PRs" + (
        f", {t['direct_commits']} direct commits" if t["direct_commits"] else "")
    listed = merged or [f"{x['id']} {clip(x['title'], chars)}" for x in t["landed_tickets"]]
    return f"landed ({numbers}): {some(listed, few)}" if listed or t["direct_commits"] else ""


def track_lines(t: dict, full: bool = False, few: int | None = 3, chars: int = 95) -> list[str]:
    if full:
        few, chars = None, 600
    counts = ", ".join(f"{n} {k}" for k, n in t["tickets_by_stage"].items())
    facts = f"{t['tickets_total']} tickets: {counts}" if t["tickets_total"] else "no tickets"
    out = [f"### {clip(t['title'], None if full else 110)} [{t['stage']}]",
           f"{t['key']} | {some(t['repositories'], few and few + 3, ', ')} | {facts} | last {t['last_activity'][:10]}"]
    if t["kind"] == "session" and (goal := goal_of(t)):
        out.append(f"goal: {clip(goal, None if full else 2 * chars)}")
    if line := landed_line(t, few, chars):
        out.append(line)
    if full and t["landed_prs"] and t["landed_tickets"]:
        out.append("tickets done: " + "; ".join(f"{x['id']} {x['title']}" for x in t["landed_tickets"]))
    if t["now"]:
        out.append(f"now: {steps(t['now'], few and few + 1, chars)}")
    if t["branches"]:
        out.append(code_line(t, few))
    if t["next"]:
        out.append(f"next: {steps(t['next'], few and few + 1, chars)}")
    if full and t["planned"]:
        out.append("planned: " + "; ".join(
            f"{x['id']} [{x['status']}{', waits for ' + ', '.join(x['waits_for']) if x['waits_for'] else ''}] {x['title']}"
            for x in t["planned"]))
    if t["sessions"]:
        out.append("sessions: " + some([f"{clip(s['title'], 60)} ({s['host']}, {s['at'][:10]})" for s in t["sessions"]], few))
    logged = [s for s in t["sessions"] if s.get("log")]
    for s in logged if full else logged[:few]:
        out += log_lines(s, few, chars)
    return out


def goal_of(t: dict) -> str:
    return next((g for s in t["sessions"] if (g := " ".join((s.get("log") or {}).get("goal", [])))), "")


def matching(data: dict, text: str) -> list[dict]:
    """The tracks a text names: by key, else by ticket id, else by repository or words from the title."""
    text, rows = text.lower(), data["tracks"] + data["smaller_work"]
    return [t for t in rows if t["key"].lower() == text] or [t for t in rows if text in t["ticket_ids"]] or \
        [t for t in data["tracks"] if text in t["title"].lower() or text in map(str.lower, t["repositories"])]


def log_lines(s: dict, few: int | None, chars: int) -> list[str]:
    log = s.get("log") or {}
    out = []
    for part, label in (("open", "open"), ("waiting", "waiting on the user")):
        if log.get(part):
            out.append(f"{label}, by {clip(s['title'], 40)} on {s['host']} at {log['at'][:10]}: "
                       + some([clip(x, chars + 25 * bool(few)) for x in log[part]], few and min(few, 2)))
    return out


def one_line(t: dict, few: int, chars: int) -> str:
    """What is open comes first: a line is shortened in its title, repositories and finished work."""
    head = f"{clip(t['title'], chars)} [{t['stage']}] {t['key']}"
    open_ = t["now"] + t["next"]
    if open_:
        head += f": {steps(open_, few, chars)}"
    elif t["stage"] != "finished":
        pending = [item for s in t["sessions"] for item in (s.get("log") or {}).get("open", [])]
        head += f": {some([clip(x, chars + 25) for x in pending], few)}" if pending else ""
    head += f" | {code_line(t, few)}" if t["branches"] else ""
    landed = len(t["landed_prs"]) or len(t["landed_tickets"]) or t["direct_commits"]
    return f"{head} | {some(t['repositories'], few, ', ')}" + (f" | {landed} landed" if landed else "")


def render(data: dict, elsewhere: list[dict], level: tuple[int, int, int] = LEVELS[0]) -> list[str]:
    """Every track appears: the largest unfinished ones as blocks, the rest on one line each."""
    blocks, few, chars = level
    out = ["", "coverage: " + "; ".join(
        f"{c['total']} {kind}: {c['in_tracks']} in tracks, {c['smaller_work']} smaller work, {c['unplaced']} unplaced"
        for kind, c in data["coverage"].items())]
    if data["other_pcs"]:
        out.append("last session record of other PCs: " + ", ".join(f"{host} {at[:10]}" for host, at in data["other_pcs"].items()))
    out += ["", f"# Tracks ({len(data['tracks'])})"]
    logged = [t for t in data["tracks"] if t["stage"] == "open in a session"]
    done = [t for t in data["tracks"] if t["stage"] == "finished"]
    active = [t for t in data["tracks"] if t not in logged and t not in done]
    for t in active[:blocks]:
        out += ["", *track_lines(t, few=few, chars=chars)]
    if active[blocks:]:
        out += ["", "## Other active tracks", *(f"- {one_line(t, few, chars)}" for t in active[blocks:])]
    if logged:
        out += ["", "## Open in a session, without a ticket"]
        for t in logged:
            s = next(s for s in t["sessions"] if s.get("log"))
            out.append(f"- {clip(t['title'], chars)} [{t['key']}] {', '.join(t['repositories'])}: {clip(goal_of(t), 2 * chars)}")
            out += ["  " + line for line in (*log_lines(s, few, chars), code_line(t, few)) if line]
    if done:
        large = [t for t in done if t["size"] >= 8 or t["now"] or t["next"] or t["branches"]]
        out += ["", "## Finished"]
        for t in large:
            steps_ = f" | {steps(t['now'] + t['next'], few, chars)}" if t["now"] or t["next"] else ""
            out.append(" | ".join(filter(None, (f"- {clip(t['title'], chars)} {t['key']}{steps_}", code_line(t, few), landed_line(t, few, chars)))))
        if len(done) > len(large):
            out.append("- smaller: " + "; ".join(f"{clip(t['title'], min(chars, 50))} ({some(t['repositories'], 1, ', ')})"
                                                 for t in done if t not in large))
    small = [t for t in data["smaller_work"] if t["kind"] == "small"]
    if small:
        out += ["", "## Smaller work"]
        for t in small:
            what = [f"#{pr['number']} {clip(pr['title'], 50)}" for pr in t["landed_prs"]] or \
                [f"{x['id']} {clip(x['title'], 50)}" for x in t["landed_tickets"]]
            line = f"- {', '.join(t['repositories'])}"
            line += f": {steps(t['now'] + t['next'], few, chars)}" if t["now"] or t["next"] else ""
            line += f" | {len(t['landed_prs'])} PRs, {len(t['landed_tickets'])} tickets landed"
            line += f", {t['direct_commits']} direct commits" if t["direct_commits"] else ""
            out.append(line + (f": {some(what, few - 1)}" if what and few > 1 else ""))
            out += [f"  - unfinished code: {branch_line(b)}" for b in t["branches"]]
    upkeep = [t for t in data["smaller_work"] if t["kind"] == "upkeep"]
    if upkeep:
        out += ["", "ticket file upkeep: " + ", ".join(
            f"{t['repositories'][0]} {len(t['landed_prs'])} PRs" + (f" ({steps(t['now'] + t['next'], few, chars)})" if t["now"] or t["next"] else "")
            for t in upkeep)]
        out += [f"  - unfinished code: {branch_line(b)}" for t in upkeep for b in t["branches"]]
    if data["for_user"]:
        out += ["", "## Tickets labelled for the user"]
        out += [f"- {t['id']} [{t['status']}, {t['label']}] {clip(t['title'], chars)}" for t in data["for_user"][:3 * few]]
        if len(data["for_user"]) > 3 * few:
            out.append("- also: " + ", ".join(t["id"] for t in data["for_user"][3 * few:]))
    lost = data["unplaced"]
    if lost["branches"]:
        out += ["", "## Unfinished code without a ticket or pull request"]
        out += [f"- {branch_line(b)}" for b in lost["branches"]]
    if lost["sessions"]:
        out += ["", "## Sessions without a ticket, pull request or branch"]
        same: dict[tuple, int] = {}
        for s in sorted(lost["sessions"], key=lambda s: s["at"], reverse=True):
            line = (f"{clip(s['title'], 80)} ({s['host']}, {s['repo']}, {s['at'][:10]})")
            same[line] = same.get(line, 0) + 1
        out += [f"- {line}" + (f" x{n}" if n > 1 else "") for line, n in same.items()]
    if elsewhere:
        out += ["", "## Projects with chats in the share that this recap did not read"]
        out += [f"- {e['project']}: {len(e['chats'])} exported chats ({some([clip(c, 70) for c in e['chats']], 2)})" for e in elsewhere]
    return out
