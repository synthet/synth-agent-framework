#!/usr/bin/env python3
"""Join collected tickets, pull requests, branches, sessions and work logs into tracks (for /flow-tracks).

A track is one line of implementation. Items are joined only on evidence, strongest first:

  epic     tickets with the same epic
  spec     tickets with the same spec_ref
  linked   tickets that name each other as a dependency or as the source of the discovery
  sweep    pull requests with the same title in several repositories
  topic    leftovers of one repository with the same title prefix or commit scope (weak: a reader may split it)

A pull request or a branch belongs to the ticket it names. Sessions are attached to tracks and never join two of
them: a session that coordinated ten pieces of work would otherwise make one track of everything.

Pure functions on plain dicts: nothing here runs a command or reads a file. collect.py does that.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Callable, Iterable

CLOSED = ("done", "cancelled")
IN_FLIGHT = ("claimed", "in_progress", "review", "blocked")
ID = re.compile(r"(?<![a-z0-9])(?=([a-z][a-z0-9]*-[a-z0-9]{4,6})(?![a-z0-9]))")
REFS = re.compile(r"\b(?:refs?|closes|fixes|resolves|implements)\b[^\n]{0,200}", re.I)
CONVENTIONAL = re.compile(r"(?:feat|fix|docs|chore|refactor|perf|test|tests|ci|build|style|revert)(?:\(([^)]+)\))?!?:\s*", re.I)
PREFIX = re.compile(r"([\w./ -]{3,40}?)(?: skill)?:\s")
BOOKKEEPING = re.compile(r"chore\((?:tracker|backlog)\)", re.I)
NEEDS_USER = re.compile(r"needs-(?:human|owner|user|decision)")
COORDINATOR = 5  # a session on more tracks than this is named once, not on each of them
STATES = ("planned", "ready", "blocked", "stalled", "building", "review", "landed")


def ids_in(value: str | None) -> list[str]:
    return list(dict.fromkeys(ID.findall((value or "").lower())))


def topic(title: str) -> str:
    """The subject a title starts with: "crop: keep the ratio" or "fix(crop): keep the ratio"; "" without one."""
    found = CONVENTIONAL.match(title)
    if found:
        return (found[1] or "").strip().lower()
    found = PREFIX.match(title)
    return found[1].strip().lower() if found else ""


def needs_user(ticket: dict) -> bool:
    return any(NEEDS_USER.match(label) for label in ticket.get("labels") or [])


def source_of(ticket: dict) -> str | None:
    return next((d["id"] for d in ticket.get("deps") or [] if d.get("kind") == "discovered-from"), None)


def blockers(ticket: dict) -> list[str]:
    named = [d["id"] for d in ticket.get("deps") or [] if d.get("kind") == "blocks"]
    return list(dict.fromkeys([*(b for b in ticket.get("blocked_by") or [] if isinstance(b, str)), *named]))


class Tickets:
    """Tickets of every repository. The same id can exist in two trackers, so a ticket is known by both."""

    def __init__(self, repos: list[dict]):
        self.all = {(r["name"], id_): t for r in repos for id_, t in r["tickets"].items()}
        self.repos: dict[str, list[str]] = {}
        for repo, id_ in self.all:
            self.repos.setdefault(id_, []).append(repo)

    def find(self, repo: str, id_: str | None) -> tuple[str, str] | None:
        """The ticket in this repository, or in the only other one that has the id."""
        if id_ is None:
            return None
        if (repo, id_) in self.all:
            return repo, id_
        others = self.repos.get(id_, [])
        return (others[0], id_) if len(others) == 1 else None

    def named(self, repo: str, value: str | None) -> list[tuple[str, str]]:
        return [key for id_ in ids_in(value) if (key := self.find(repo, id_))]

    def epic(self, key: tuple[str, str]) -> tuple[str, str] | None:
        seen = set()
        while key not in seen:
            seen.add(key)
            parent = self.find(key[0], self.all[key].get("parent"))
            if not parent:
                return None
            if self.all[parent].get("type") == "epic":
                return parent
            key = parent
        return None


def ticket_of(pr: dict, repo: str, tickets: Tickets) -> tuple[str, str] | None:
    """The ticket a pull request is for: named by its branch, else its title, else the first "Refs" in its text."""
    for keys in (tickets.named(repo, pr.get("headRefName")), tickets.named(repo, pr.get("title")),
                 [k for line in REFS.findall(pr.get("body") or "") for k in tickets.named(repo, line)]):
        keys = [k for k in keys if tickets.all[k].get("type") != "epic"] or keys
        if keys:
            return keys[0]
    return None


def step_state(ticket: dict | None, prs: list[dict], branch: dict | None, landed_pr: int | None) -> str:
    """How far one piece of work is. Work that is still open wins over a merge or a closed ticket: collect.py leaves out the
    branches that were merged, so a branch given here holds commits or files that are nowhere else."""
    if ticket and ticket.get("type") == "epic":
        ticket = None  # An epic's status is about all of it, not about the one pull request that names it
    opened = [p for p in prs if p["state"] == "open"]
    status = ticket["status"] if ticket else None
    if opened and not all(p.get("isDraft") for p in opened):
        return "review"
    if opened:
        return "blocked" if status == "blocked" else "building"
    if status == "blocked":
        return "blocked"
    if branch:
        return "review" if status == "review" and not landed_pr else "building"
    if ticket is None or status == "done" or landed_pr:
        return "landed"
    if status in ("claimed", "in_progress"):
        return "stalled" if ticket.get("lease_expired") or not ticket.get("recent") else "building"
    if status == "review":
        return "review" if ticket.get("recent") else "stalled"
    return "landed" if prs else "ready" if status == "ready" else "planned"


class Join:
    """Union-find."""

    def __init__(self) -> None:
        self.up: dict = {}

    def root(self, item):
        while self.up.get(item, item) != item:
            item = self.up[item]
        return item

    def join(self, a, b) -> None:
        self.up[self.root(a)] = self.root(b)


def make_steps(repos: list[dict], tickets: Tickets) -> tuple[list[dict], list[dict]]:
    """One step per piece of work: a ticket with its pull requests and branch, or either of those without a ticket."""
    steps: dict[tuple, dict] = {}
    bookkeeping = []

    def step(key: tuple) -> dict:
        return steps.setdefault(key, {"key": key, "repo": key[1], "ticket": None, "prs": [], "branches": [], "commits": []})

    for repo in repos:
        name = repo["name"]
        for id_, t in repo["tickets"].items():
            if t.get("type") != "epic" and t.get("touched"):
                step(("ticket", name, id_))
        heads = {}
        for pr in repo["prs"]:
            pr = {**pr, "repo": name}
            if BOOKKEEPING.match(pr["title"]):
                bookkeeping.append(pr)
                continue
            owner = ticket_of(pr, name, tickets)
            key = ("ticket", *owner) if owner else ("pr", name, pr["number"])
            step(key)["prs"].append(pr)
            heads.setdefault(pr.get("headRefName"), key)
        for branch in repo["branches"]:
            branch = {**branch, "repo": name}
            owners = tickets.named(name, branch["name"])
            key = heads.get(branch["name"]) or (("ticket", *owners[0]) if owners else ("branch", name, branch["name"]))
            step(key)["branches"].append(branch)
        if repo["commits"]:
            step(("commits", name, repo["base"]))["commits"] = repo["commits"]

    for key, s in steps.items():
        ticket = tickets.all[key[1:]] if key[0] == "ticket" else None
        landed = ticket.get("merged_pr") if ticket else None
        s["ticket"] = ticket
        s["state"] = "landed" if s["commits"] else step_state(ticket, s["prs"], next(iter(s["branches"]), None), landed)
        s["title"] = (ticket["title"] if ticket else s["prs"][0]["title"] if s["prs"]
                      else f"{len(s['commits'])} commits straight to {key[2]}" if s["commits"]
                      else s["branches"][0].get("subject") or key[2])
        s["at"] = max([p.get("mergedAt") or p.get("updatedAt") or p.get("createdAt") or "" for p in s["prs"]]
                      + [b["at"] for b in s["branches"]] + [c["at"] for c in s["commits"]]
                      + ([(ticket.get("closed_at") if ticket["status"] == "done" else ticket.get("updated_at")) or ""]
                         if ticket and (ticket.get("touched") or not s["prs"]) else []))
    return list(steps.values()), bookkeeping


def group_steps(steps: list[dict], tickets: Tickets) -> dict[tuple, list[dict]]:
    """Steps by track. A step that joins nothing is a group of its own, with the kind "single"."""
    specs = Counter(spec_key(s) for s in steps if spec_key(s))
    strong: dict[tuple, tuple] = {}
    for s in steps:
        if s["key"][0] != "ticket":
            continue
        epic = s["key"][1:] if s["ticket"].get("type") == "epic" else tickets.epic(s["key"][1:])
        if epic:
            strong[s["key"]] = ("epic", *epic)
        elif specs[spec_key(s)] > 1:
            strong[s["key"]] = spec_key(s)

    present = {s["key"] for s in steps}
    links = Join()
    joined: dict[tuple, tuple] = dict(strong)
    for s in steps:
        if s["key"][0] != "ticket" or s["key"] in strong:
            continue
        origin = tickets.find(s["repo"], source_of(s["ticket"]))
        if origin:
            source = ("ticket", *origin)
            epic = tickets.epic(origin)
            if source in strong or epic:
                joined[s["key"]] = strong.get(source) or ("epic", *epic)
                s["found_during"] = origin[1]
            elif source in present:
                links.join(s["key"], source)
        for blocker in blockers(s["ticket"]):
            found = tickets.find(s["repo"], blocker)
            if found and ("ticket", *found) in present and ("ticket", *found) not in strong:
                links.join(s["key"], ("ticket", *found))

    # Work found while working on a member of an epic follows that member, also through several finds.
    homes = {links.root(key): home for key, home in joined.items() if key not in strong}
    groups: dict[tuple, list[dict]] = {}
    loose = []
    linked = Counter(links.root(s["key"]) for s in steps)
    for s in steps:
        root = links.root(s["key"])
        home = joined.get(s["key"]) or homes.get(root) or (("linked", *root[1:]) if linked[root] > 1 else None)
        groups.setdefault(home, []).append(s) if home else loose.append(s)

    titles: dict[str, set[str]] = {}
    for s in loose:
        for pr in s["prs"]:
            titles.setdefault(pr["title"].strip().lower(), set()).add(s["repo"])
    rest = []
    for s in loose:
        same = next((t for pr in s["prs"] if len(titles[t := pr["title"].strip().lower()]) > 1), None)
        groups.setdefault(("sweep", "", same), []).append(s) if same else rest.append(s)
    topics = Counter((s["repo"], topic(s["title"])) for s in rest if topic(s["title"]))
    for s in rest:
        subject = topic(s["title"])
        key = ("topic", s["repo"], subject) if topics[(s["repo"], subject)] > 1 else ("single", *s["key"])
        groups.setdefault(key, []).append(s)
    return groups


def spec_key(step: dict) -> tuple | None:
    spec = ((step["ticket"] or {}).get("spec_ref") or "").split("#")[0].strip()
    return ("spec", "" if "://" in spec else step["repo"], spec) if spec else None


def stage(states: Iterable[str], remaining: int, unclosed: int) -> str:
    states = set(states)
    for state, name in (("building", "building"), ("review", "in review"), ("blocked", "blocked"), ("stalled", "stalled")):
        if state in states:
            return name
    if remaining:
        return "between steps"
    return "landed, ticket still open" if unclosed else "finished"


def epic_plan(epic: tuple[str, str], tickets: Tickets, steps: list[dict]) -> tuple[Counter, list[dict]]:
    """How many of the epic's tickets are in each state, and the ones that can be started next."""
    known = {s["key"][1:]: s["state"] for s in steps if s["key"][0] == "ticket"}
    counts: Counter = Counter()
    after = []
    for key, t in tickets.all.items():
        if t.get("type") == "epic" or t["status"] == "cancelled" or tickets.epic(key) != epic:
            continue
        state = known.get(key) or step_state(t, [], None, t.get("merged_pr"))
        counts[state] += 1
        if state in ("ready", "planned"):
            waits = [b for b in blockers(t) if (found := tickets.find(key[0], b))
                     and tickets.all[found]["status"] not in CLOSED and not tickets.all[found].get("merged_pr")]
            after.append({"id": key[1], "title": t["title"], "status": t["status"], "priority": t.get("priority"),
                          "waits_for": waits, "needs_user": needs_user(t)})
    after.sort(key=lambda n: (bool(n["waits_for"]), n["status"] != "ready", n["priority"] or "p9", n["id"]))
    return counts, after


def make_track(key: tuple, steps: list[dict], tickets: Tickets) -> dict:
    kind = key[0]
    steps = sorted(steps, key=lambda s: s["at"])
    counts, after = Counter(s["state"] for s in steps), []
    title, ref = steps[0]["title"], None
    if kind == "epic":
        title, ref = tickets.all[key[1:]]["title"], key[2]
        counts, after = epic_plan(key[1:], tickets, steps)
    elif kind == "spec":
        title, ref = key[2].rstrip("/").rsplit("/", 1)[-1], key[2]
    elif kind == "linked":
        title, ref = tickets.all[key[1:]]["title"], key[2]
    elif kind == "topic":
        title = key[2]
    unclosed = sum(bool(s["ticket"]) and s["state"] == "landed" and s["ticket"]["status"] not in CLOSED for s in steps)
    remaining = sum(n for state, n in counts.items() if state != "landed")
    return {
        "kind": kind, "title": title, "ref": ref, "repositories": list(dict.fromkeys(s["repo"] for s in steps)),
        "stage": stage([s["state"] for s in steps], remaining, unclosed),
        "counts": {state: counts[state] for state in STATES if counts[state]}, "total": sum(counts.values()),
        "last_activity": max(s["at"] for s in steps), "steps": steps, "next": after, "sessions": [],
    }


def attach_sessions(tracks: list[dict], sessions: list[dict]) -> tuple[list[dict], list[dict]]:
    """Put each session on the tracks it worked on. Returns the coordinators and the sessions with no track."""
    by_pr, by_branch, by_owner, by_ticket = {}, {}, {}, {}
    for number, track in enumerate(tracks):
        for s in track["steps"]:
            for pr in s["prs"]:
                by_pr[(pr["repo"], pr["number"])] = number
                by_branch[(pr["repo"], pr.get("headRefName"))] = number
            for b in s["branches"]:
                by_branch[(b["repo"], b["name"])] = number
            if s["ticket"]:
                by_owner.setdefault((s["ticket"].get("owner") or "").lower(), set()).add(number)
                by_ticket[s["key"][2]] = number
                by_branch[(s["repo"], s["ticket"].get("branch"))] = number
    coordinators, unplaced = [], []
    for session in sessions:
        found = {by_pr[key] for key in session["prs"] if key in by_pr}
        found |= {by_branch[key] for key in session["branches"] if key[1] and key in by_branch}
        found |= by_owner.get(f"{session['harness'].split('-')[0]}:{session['id'][:8]}".lower(), set())
        log = session.get("log")
        if log:
            found |= {by_ticket[id_] for id_ in ids_in(log["goal"]) if id_ in by_ticket}
            if not found:  # the log's own account of what it touched, used only when nothing else tells
                found |= {by_ticket[id_] for id_ in ids_in(log["files"]) if id_ in by_ticket}
            if not found:
                found |= {number for (_, name), number in by_branch.items() if name and "/" in name and name in log["files"]}
        session["tracks"] = len(found)
        if not found:
            unplaced.append(session)
        elif len(found) > COORDINATOR:
            coordinators.append(session)
        else:
            for number in found:
                tracks[number]["sessions"].append(session)
            home = [n for n in sorted(found) if set(tracks[n]["repositories"]) & set(session["repositories"])]
            session["log_on"] = (home or sorted(found))[0]
    for number, track in enumerate(tracks):
        track["number"] = number
        track["sessions"].sort(key=lambda s: s["at"], reverse=True)
    return coordinators, unplaced


def build(repos: list[dict], sessions: list[dict], report: Callable[[str], None] = lambda _: None) -> dict:
    """Tracks, newest activity first, and an account of where every collected item went."""
    tickets = Tickets(repos)
    steps, bookkeeping = make_steps(repos, tickets)
    tracks = [make_track(key, group, tickets) for key, group in group_steps(steps, tickets).items()]
    tracks.sort(key=lambda t: t["last_activity"], reverse=True)
    coordinators, unplaced = attach_sessions(tracks, sessions)
    nameless = [s for s in unplaced if s.get("untitled")]  # neither a name nor a track: nothing to tell but how many
    unplaced = [s for s in unplaced if not s.get("untitled")]
    known = len(sessions) - len(nameless)

    def tally(name: str, collected: int, place: Callable[[dict], int], booked: int = 0) -> dict:
        joined = sum(place(s) for t in tracks if t["kind"] != "single" for s in t["steps"])
        single = sum(place(s) for t in tracks if t["kind"] == "single" for s in t["steps"])
        if joined + single + booked != collected:
            report(f"{collected - joined - single - booked} of {collected} {name} are missing from the tracks")
        return {"collected": collected, "in_tracks": joined, "single": single, "bookkeeping": booked}

    account = {}
    for state in ("merged", "open"):
        account[f"{state} PRs"] = tally(
            f"{state} PRs", sum(p["state"] == state for r in repos for p in r["prs"]),
            lambda s, state=state: sum(p["state"] == state for p in s["prs"]), sum(p["state"] == state for p in bookkeeping))
    account["tickets"] = tally(
        "tickets", sum(bool(t.get("touched")) and t.get("type") != "epic" for t in tickets.all.values()),
        lambda s: int(bool(s["ticket"] and s["ticket"].get("touched") and s["ticket"].get("type") != "epic")))
    account["branches"] = tally("branches", sum(len(r["branches"]) for r in repos), lambda s: len(s["branches"]))
    account["direct commits"] = tally("direct commits", sum(len(r["commits"]) for r in repos), lambda s: len(s["commits"]))
    account["sessions"] = {"collected": known, "in_tracks": known - len(unplaced), "unplaced": len(unplaced)}
    return {"tracks": tracks, "coordinators": coordinators, "unplaced_sessions": unplaced,
            "untitled_sessions": len(nameless), "account": account}
