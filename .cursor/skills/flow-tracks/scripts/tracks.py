"""Group what collect.py read into development tracks, and print them (for /flow-tracks).

A unit is one piece of work: a ticket with its pull requests, commits and branches, or a pull request, branch or commit
without a ticket. A track is a group of units, found from evidence only, in this order:

1. the epic of the ticket, also when the pull request is in another repository;
2. one ticket, or one pull request title, that reached three or more repositories;
3. an area that at least two units name in a pull request, commit or ticket title: "fix(export): ..." or "export: ...".
   A broad area such as "docs" or "skills" counts only when no narrower one fits;
4. the session that owned the tickets, when it owned two or more;
5. the repository.

Sessions are attached to tracks and never join two of them, because one session often works on unrelated things.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Iterable, Sequence

ID = re.compile(r"(?<![a-z0-9-])([a-z][a-z0-9]{0,11})-([a-z0-9]{5})(?![a-z0-9])", re.I)
SCOPE = re.compile(r"[a-z]+\(([^)]+)\)!?:", re.I)
PREFIX = re.compile(r"([\w./-]+(?: \w+)?):\s")
KINDS = {"feat", "fix", "docs", "chore", "test", "tests", "ci", "build", "refactor", "perf", "style", "revert", "lessons", "release"}
BROAD = {"skills", "skill", "docs", "doc", "core", "deps", "repo", "agents", "ci", "tests", "misc", "log", "scripts", "readme"}
NAMED = re.compile(r"(?:^|/)af/$|\b(?:refs?|closes|fixes)\b:?\s*$", re.I)
UPKEEP = re.compile(r"chore\((?:tracker|agent-flow|backlog|tickets)\)|chore: (?:merge|sync) ", re.I)
OPEN = ("claimed", "in_progress", "review", "blocked")
SPREAD = 3
FRESH = timedelta(days=2)
BLOCKS, LANDED, LINES, SESSIONS, POINTS = 14, 4, 4, 5, 2
SIZE = 27_000  # characters; an agent sees about 30,000 of one result


def when(value: str | None) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def day(value: str) -> str:
    at = when(value)
    return at.astimezone().strftime("%m-%d") if at.year > 1 else "?"


def short(value: object, limit: int = 90) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def scope_of(title: str) -> str:
    """The area a title names, or "" when it names only a kind of change or a sentence."""
    found = SCOPE.match(title)
    if found:
        return found[1].split(",")[0].strip().lower()
    found = PREFIX.match(title)
    area = found[1].strip().lower() if found else ""
    return "" if area in KINDS or len(area) < 3 else area


class Work:
    """All units of all repositories."""

    def __init__(self, repos: Sequence[dict], since: datetime, now: datetime):
        self.since, self.now = since, now
        self.name = {r["_work"]["key"]: r["name"] for r in repos}
        self.tickets: dict[str, dict[str, dict]] = {r["_work"]["key"]: r["_work"]["tickets"] for r in repos}
        self.prefixes: dict[str, Counter] = {}
        for repo, tickets in self.tickets.items():
            for id_ in tickets:
                self.prefixes.setdefault(id_.rsplit("-", 1)[0], Counter())[repo] += 1
        self.units: dict[tuple[str, str], dict] = {}
        self.pr_unit: dict[tuple[str, int], tuple[str, str]] = {}
        self.scopes: dict[tuple[str, str], str] = {}
        self.upkeep = 0
        for r in repos:
            self.read(r["_work"])

    # ---------------------------------------------------------------- which ticket

    def resolve(self, text: str, repo: str) -> tuple[str, str] | None:
        """The first ticket a text names: known here, known in one other repository, or with a known prefix."""
        unknown = None
        for found in ID.finditer(text or ""):
            id_ = found[0].lower()
            if id_ in self.tickets.get(repo, {}):
                return repo, id_
            others = [key for key, tickets in self.tickets.items() if id_ in tickets]
            if len(others) == 1:
                return others[0], id_
            homes = self.prefixes.get(found[1].lower())
            # "session-store" is a word, not a ticket, unless it stands where only a ticket does.
            if homes and not others and (re.search(r"\d", found[2]) or NAMED.search(text[:found.start()])):
                home = repo if repo in homes else homes.most_common(1)[0][0] if len(homes) == 1 else None
                unknown = unknown or ((home, id_) if home else None)
        return unknown

    def unit(self, key: tuple[str, str], title: str = "") -> dict:
        repo, id_ = key
        ticket = self.tickets.get(repo, {}).get(id_)
        return self.units.setdefault(key, {
            "key": key, "repo": repo, "id": id_ if ID.fullmatch(id_) else None, "ticket": ticket,
            "title": (ticket or {}).get("title") or title, "merged": [], "open": [], "branches": [], "commits": 0, "last": ""})

    def touch(self, unit: dict, at: str | None) -> None:
        if when(at) > when(unit["last"]):
            unit["last"] = when(at).isoformat()

    # ---------------------------------------------------------------- reading

    def read(self, work: dict) -> None:
        repo = work["key"]
        for pr in work["all_merged"]:  # older ones still tell the area of a ticket that closed now
            key = self.resolve(pr["headRefName"], repo)
            if key and scope_of(pr["title"]) and not UPKEEP.match(pr["title"]):
                self.scopes.setdefault(key, scope_of(pr["title"]))
        for state in ("merged", "open"):
            for pr in work[state]:
                if UPKEEP.match(pr["title"]) or re.match(r"chore/tracker", pr["headRefName"]):
                    self.upkeep += 1
                    continue
                key = (self.resolve(pr["headRefName"], repo) or self.resolve(pr.get("refs", ""), repo)
                       or self.resolve(pr["title"], repo) or (repo, f"#{pr['number']}"))
                unit = self.unit(key, pr["title"])
                unit[state].append({"repo": repo, **pr})
                self.pr_unit[repo, pr["number"]] = key
                self.touch(unit, pr.get("mergedAt") or pr.get("updatedAt") or pr.get("createdAt"))
        for c in work["commits"]:
            if UPKEEP.match(c["subject"]):
                continue
            refs = " ".join(re.findall(r"^\W*(?:refs?|closes|fixes)\b.*$", c["body"], re.I | re.M))
            key = self.resolve(refs, repo) or self.resolve(c["subject"], repo)
            if key or c["direct"]:
                unit = self.unit(key or (repo, "commits " + (scope_of(c["subject"]) or "other")), c["subject"])
                unit["commits"] += 1
                self.touch(unit, c["at"])
        heads = {pr["headRefName"] for pr in work["open"]}
        for b in work["branches"]:
            if b["name"] not in heads and not re.match(r"chore/tracker", b["name"]):
                unit = self.unit(self.resolve(b["name"], repo) or (repo, "branch " + b["name"]), b["name"])
                unit["branches"].append({**b, "repo": repo})
                self.touch(unit, b["last_commit"])
        for id_, t in work["tickets"].items():
            closed = t["status"] == "done" and when(t.get("closed_at")) >= self.since
            if t.get("type") != "epic" and (closed or (t["status"] in OPEN and when(t.get("updated_at")) >= self.since)):
                self.touch(self.unit((repo, id_)), t.get("closed_at") if closed else t.get("updated_at"))

    # ---------------------------------------------------------------- state of one unit

    def state(self, unit: dict) -> str:
        t = unit["ticket"] or {}
        status = t.get("status")
        built = unit["merged"] or unit["commits"]
        if status == "done":
            return "open" if unit["open"] else "landed" if built else "closed"
        if t.get("type") == "epic":  # a spec or plan that landed; its tickets tell how far the epic is
            return "open" if unit["open"] or unit["branches"] else "landed"
        if status == "blocked" and not unit["merged"]:
            return "blocked"
        if status == "cancelled":
            return "open" if unit["open"] else "dropped"
        if unit["open"]:
            return "open"
        if unit["merged"]:
            return "to close" if status else "landed"
        if status == "review":
            return "in review"
        if status in ("claimed", "in_progress"):
            return "open" if when(t.get("lease_until")) >= self.now else "stalled"
        if unit["branches"]:
            return "open"
        return "worked on" if status else "landed"

    def epic(self, repo: str, id_: str) -> str | None:
        seen, top = set(), None
        tickets = self.tickets.get(repo, {})
        while id_ in tickets and id_ not in seen:
            seen.add(id_)
            top = id_ if tickets[id_].get("type") == "epic" else top
            id_ = tickets[id_].get("parent") or ""
        return top

    def repos_of(self, unit: dict) -> set[str]:
        return {unit["repo"]} | {pr["repo"] for pr in unit["merged"] + unit["open"]}


def group(work: Work, names: dict[str, str]) -> dict[tuple, list[dict]]:
    """The units of each track. names: session id -> title."""
    spread: dict[str, set[str]] = {}
    for unit in work.units.values():
        if not unit["ticket"]:
            for pr in unit["merged"] + unit["open"]:
                spread.setdefault(pr["title"].lower(), set()).add(pr["repo"])
    areas = {unit["key"]: areas_of(unit, work) for unit in work.units.values()}
    owners = {unit["key"]: owner_session(unit, names) for unit in work.units.values()}
    sure: dict[tuple[str, str], tuple] = {}
    for unit in work.units.values():
        repo, id_ = unit["key"]
        titles = [pr["title"] for pr in unit["merged"] + unit["open"]] + [unit["title"]]
        epic = work.epic(repo, id_)
        same = next((t for t in titles if len(spread.get(t.lower(), ())) >= SPREAD), None)
        if epic:
            sure[unit["key"]] = ("epic", repo, epic)
        elif same:
            sure[unit["key"]] = ("title", same)
        elif unit["id"] and len({pr["repo"] for pr in unit["merged"] + unit["open"]}) >= SPREAD:
            sure[unit["key"]] = ("ticket", repo, id_)
    rest = [unit for unit in work.units.values() if unit["key"] not in sure]
    named = Counter((unit["repo"], area) for unit in rest for area in areas[unit["key"]])
    owned = Counter((unit["repo"], owners[unit["key"]]) for unit in rest
                    if not any(named[unit["repo"], area] > 1 for area in areas[unit["key"]]))
    found: dict[tuple, list[dict]] = {}
    for unit in work.units.values():
        repo, key = unit["repo"], unit["key"]
        area = next((a for a in areas[key] if named[repo, a] > 1), None)
        owner = owners[key]
        found.setdefault(sure.get(key) or (("area", repo, area) if area else ("session", repo, owner)
                                           if owner and owned[repo, owner] > 1 else ("repo", repo)), []).append(unit)
    return found


def areas_of(unit: dict, work: Work) -> list[str]:
    """The areas its titles name, narrow ones first."""
    titles = [pr["title"] for pr in unit["merged"] + unit["open"]] + [unit["title"]]
    areas = list(dict.fromkeys(filter(None, [*map(scope_of, titles), work.scopes.get(unit["key"], "")])))
    return [a for a in areas if a not in BROAD] + [a for a in areas if a in BROAD]


def owner_session(unit: dict, ids: Iterable[str]) -> str | None:
    """The listed session whose id starts like the ticket's owner ("claude:1a2b3c4d")."""
    start = str((unit["ticket"] or {}).get("owner") or "").partition(":")[2]
    return next((id_ for id_ in ids if id_.startswith(start)), None) if len(start) >= 8 else None


def build(repos: Sequence[dict], shared: dict, since: datetime, now: datetime) -> dict:
    work = Work(repos, since, now)
    sessions: dict[str, dict] = {}
    for r in repos:
        for s in r["_work"]["sessions"]:
            row = sessions.setdefault(s["id"], {**s, "repos": [], "tracks": Counter(), "log": shared["logs"].get(s["id"])})
            row["repos"].append(r["name"])
            row["last_active"] = max(row["last_active"], s["last_active"], key=when)
            for number in s["prs"]:
                row.setdefault("pr_keys", set()).add((r["_work"]["key"], number))
            if s.get("branch"):
                row.setdefault("branches", set()).add((r["_work"]["key"], s["branch"]))
    grouped = group(work, {id_: s["title"] for id_, s in sessions.items()})
    track_of = {unit["key"]: key for key, units in grouped.items() for unit in units}

    for id_, s in sessions.items():
        keys = {work.pr_unit.get(k) for k in s.pop("pr_keys", ())}
        keys |= {unit["key"] for unit in work.units.values() if owner_session(unit, [id_])}
        keys |= {work.resolve(branch, repo) or (repo, "branch " + branch) for repo, branch in s.pop("branches", ())}
        if s["log"]:
            home = next((r["_work"]["key"] for r in repos if r["name"] == s["repos"][0]), "")
            keys |= {work.resolve(found[0], home) for found in ID.finditer(s["log"]["refs"])}
        s["tracks"].update(track_of[k] for k in keys if k in track_of)

    tracks = [describe(key, units, work, sessions) for key, units in grouped.items()]
    for t in tracks:
        t["weight"] = sum(r["state"] not in ("closed", "dropped") for r in t["units"])
    # Leftovers of a repository aren't a track, so they come last. Open work counts more than finished work.
    tracks.sort(key=lambda t: (t["kind"] != "repo", bool(t["weight"]), (t["weight"] + 3 * min(len(t["open"]), 4)) / (2 if t["broad"] else 1),
                               when(t["last"])), reverse=True)
    for number, t in enumerate(tracks, 1):
        t["number"] = number
    loose = sorted((s for s in sessions.values() if not s["tracks"]), key=lambda s: when(s["last_active"]), reverse=True)
    merged = sum(len(r["_work"]["merged"]) for r in repos)
    opened = sum(len(r["_work"]["open"]) for r in repos)
    placed = sum(len(u["merged"]) + len(u["open"]) for u in work.units.values())
    hosts: dict[str, str] = {}
    for s in shared["sessions"]:
        hosts[s["host"]] = max(hosts.get(s["host"], ""), s["at"])
    uncommitted = sorted(({"repo": r["name"], **u} for r in repos for u in r["_work"]["uncommitted"]),
                         key=lambda u: when(u["at"]), reverse=True)
    return {
        "tracks": tracks, "uncommitted": uncommitted,
        "loose_sessions": [plain(s) for s in loose], "other_hosts": {h: at for h, at in hosts.items() if h != shared["host"]},
        "exports": shared["exports"],
        "found": {"merged_prs": merged, "open_prs": opened, "prs_in_tracks": placed, "prs_tracker_upkeep": work.upkeep,
                  "tickets": sum(bool(u["id"]) for u in work.units.values()), "sessions": len(sessions),
                  "sessions_in_tracks": len(sessions) - len(loose)},
    }


def plain(s: dict) -> dict:
    log = {k: v for k, v in s["log"].items() if k != "refs"} if s["log"] else None
    return {**{k: s[k] for k in ("id", "title", "last_active", "harness", "repos")}, "host": s.get("host"),
            "pieces": sum(s["tracks"].values()), "log": log}


def describe(key: tuple, units: list[dict], work: Work, sessions: dict[str, dict]) -> dict:
    units = sorted(units, key=lambda u: when(u["last"]), reverse=True)
    states = {u["key"]: work.state(u) for u in units}
    repos = Counter(repo for u in units for repo in ({pr["repo"] for pr in u["merged"] + u["open"]} or {u["repo"]}))
    epic = work.tickets[key[1]][key[2]] if key[0] == "epic" else None
    kids = [t for t in work.tickets[key[1]].values() if work.epic(key[1], t["id"]) == key[2] and t.get("type") != "epic"
            and t["status"] != "cancelled"] if epic else []
    title = {"epic": lambda: (epic or {})["title"], "title": lambda: key[1], "ticket": lambda: units[0]["title"],
             "area": lambda: f"{work.name[key[1]]}: {key[2]}",
             "session": lambda: f"{work.name[key[1]]}: {sessions[key[2]]['title']}",
             "repo": lambda: f"{work.name[key[1]]}: other work"}[key[0]]()
    rows = [row(u, states[u["key"]], work.name) for u in units]
    having = [r for r in rows if r["state"] not in ("landed", "closed", "dropped", "to close")]
    human = any("the user has to act" in r["facts"] for r in rows)
    left = [t for t in kids if t["status"] in ("ready", "backlog") and states.get((key[1], t["id"])) != "to close"]
    kinds = {r["state"] for r in having}
    state = ("in progress" if "open" in kinds else "waiting on you" if human else "in review" if "in review" in kinds
             else "blocked" if "blocked" in kinds else "stalled" if "stalled" in kinds else "worked on" if kinds
             else f"landed so far, {len(left)} tickets not started" if left
             else "landed" if any(r["state"] in ("landed", "to close") for r in rows) else "only tickets closed")
    attached = sorted((s for s in sessions.values() if key in s["tracks"]), key=lambda s: when(s["last_active"]), reverse=True)
    return {
        "title": title, "kind": key[0], "broad": key[0] == "area" and key[2] in BROAD, "id": key[2] if key[0] in ("epic", "ticket") else None, "state": state,
        "repos": [work.name[r] for r, _ in repos.most_common()], "units": rows,
        "open": having, "landed": [r for r in rows if r["state"] == "landed"],
        "closed": [r for r in rows if r["state"] == "closed"],
        "to_close": [r for r in rows if r["state"] == "to close"],
        "epic": {"done": sum(t["status"] == "done" for t in kids), "total": len(kids), "not_started": len(left)} if epic else None,
        "merged_prs": sum(len(u["merged"]) for u in units), "commits": sum(u["commits"] for u in units),
        "first": min((u["last"] for u in units), key=when), "last": units[0]["last"],
        "sessions": [{**plain(s), "here": s["tracks"][key], "main": len(s["tracks"]) <= 2 and s["tracks"].most_common(1)[0][0] == key} for s in attached],
    }


def row(u: dict, state: str, names: dict[str, str]) -> dict:
    t = u["ticket"] or {}
    facts = []
    if t.get("status") and state != "landed":
        facts.append(f"ticket {t['status']}" + (f", {t.get('ac_verified') or 0} of {t.get('ac_total') or 0} criteria checked"
                                              if t["status"] in OPEN else ""))
    if t.get("status") == "blocked" and state != "to close":
        facts.append(f"blocked: {short(t.get('blocked_reason') or 'no reason given', 120)}")
    if "needs-human" in (t.get("labels") or []) and state not in ("landed", "closed", "dropped", "to close"):
        facts.append("the user has to act")
    if state == "stalled":
        facts.append("nobody is known to be on it")
    facts += [(names.get(pr["repo"], "") + " " if pr["repo"] != u["repo"] else "")
              + f"PR #{pr['number']} open, checks {pr.get('checks', 'unknown')}" + (", draft" if pr.get("isDraft") else "")
              for pr in u["open"][:3]]
    facts += [f"{len(u['open']) - 3} more open PRs"] if len(u["open"]) > 3 else []
    facts += [f"branch {b['name']} without a pull request" + ("" if b["pushed"] else ", only on this PC")
              for b in u["branches"] if state != "landed"]
    if not t and u["id"]:
        facts.append("its ticket is not in a tracker here")
    title = u["title"]
    if not t and u["merged"]:
        title = u["merged"][0]["title"]
    return {"id": u["id"], "title": title, "state": state, "facts": facts, "last": u["last"], "commits": u["commits"],
            "prs": [{"repo": pr["repo"], "number": pr["number"]} for pr in u["merged"]]}


# ------------------------------------------------------------------ text

def refs(r: dict) -> str:
    prs = r["prs"]
    named = ", ".join(f"#{p['number']}" for p in prs[:3]) + (f" and {len(prs) - 3} more PRs" if len(prs) > 3 else "")
    return ", ".join(filter(None, [r["id"] or "", named])) or (f"{r['commits']} commits" if r["commits"] else "")


def item(r: dict, limit: int = 90) -> str:
    known = refs(r)
    return short(r["title"], limit) + (f" ({known})" if known else "")


def session_name(s: dict) -> str:
    return f"{short(s['title'], 60)} ({', '.join(filter(None, [s['host'], day(s['last_active'])]))})"


def points(s: dict, limit: int = POINTS, width: int = 110) -> list[str]:
    log = s["log"] or {}
    out = []
    for kind, name in (("waiting", "waits for the user"), ("open", "open")):
        if log.get(kind):
            more = len(log[kind]) - limit
            out.append(f"{name}: " + " | ".join(short(p, width) for p in log[kind][:limit]) + (f" | {more} more" if more > 0 else ""))
    return out


def block(t: dict, full: bool = False) -> list[str]:
    def cut(rows: list, limit: int) -> list:
        return rows if full else rows[:limit]

    epic = t["epic"]
    out = ["", f"{t['number']}. [{t['state']}] {short(t['title'], 130)}",
           "   " + "; ".join(filter(None, [
               ", ".join(t["repos"][:4]) + (f" and {len(t['repos']) - 4} more repositories" if len(t["repos"]) > 4 else ""),
               f"epic {t['id']}, {epic['done']} of {epic['total']} tickets done, {epic['not_started']} not started" if epic
               else f"ticket {t['id']}" if t["id"] else "",
               f"{t['merged_prs']} PRs merged" if t["merged_prs"] else f"{t['commits']} commits" if t["commits"] else "",
               f"last activity {day(t['last'])}"]))]
    for name, rows, limit in (("open", t["open"], LINES), ("landed", t["landed"], LANDED)):
        out += [f"   {name}: {item(r)}" + (f" - {'; '.join(r['facts'])}" if r["facts"] else "") for r in cut(rows, limit)]
        if not full and len(rows) > limit:
            out.append(f"   {name}: {len(rows) - limit} more")
    if t["to_close"]:
        ids = [r["id"] or refs(r) for r in t["to_close"]]
        out.append(f"   merged, but the ticket is still open: {', '.join(cut(ids, 8))}" + (f" and {len(ids) - 8} more" if len(ids) > 8 and not full else ""))
    if t["closed"]:
        ids = [r["id"] or "" for r in t["closed"]]
        out.append(f"   tickets closed without a PR or commit in this period: {', '.join(cut(ids, 6))}"
                   + (f" and {len(ids) - 6} more" if len(ids) > 6 and not full else ""))
    if t["sessions"]:
        shown = cut(t["sessions"], SESSIONS)
        out.append("   sessions: " + ", ".join(map(session_name, shown))
                   + (f" and {len(t['sessions']) - len(shown)} more" if len(t["sessions"]) > len(shown) else ""))
    for s in t["sessions"]:
        if s["log"] and (s["main"] or full):
            out += [f"   work log of {short(s['title'], 40)}, {day(s['log']['at'])}, {p}" for p in (points(s, 9, 220) if full else points(s))]
    return out


def digest(data: dict, wanted: str | None = None) -> list[str]:
    found, tracks = data["found"], data["tracks"]
    if wanted:
        text = wanted.lower()
        picked = [t for t in tracks if text in " ".join([t["title"], t["id"] or "", *t["repos"], *(s["title"] for s in t["sessions"]),
                                                         *(f"{r['title']} {r['id']}" for r in t["units"])]).lower()]
        return [line for t in picked for line in block(t, full=True)] or [f"no track matches {wanted!r}"]
    real, other = [t for t in tracks if t["kind"] != "repo"], [t for t in tracks if t["kind"] == "repo"]
    out = [f"{len(real)} tracks, and other work in {len(other)} repositories. Pull requests: {found['merged_prs']} merged and "
           f"{found['open_prs']} open, of which {found['prs_in_tracks']} are listed as work and {found['prs_tracker_upkeep']} only "
           f"updated the ticket file. Tickets with work: {found['tickets']}. Sessions: {found['sessions']}, "
           f"{found['sessions_in_tracks']} of them matched to work."]
    if data["other_hosts"]:
        out.append("other PCs, by their last session record: " + ", ".join(f"{h} {day(at)}" for h, at in sorted(data["other_hosts"].items())))
    big = [t for t in real if t["weight"] > 1 or t["open"]][:BLOCKS]
    for t in big:
        out += block(t)
    # Open work is always listed in full; only finished work is shortened to fit.
    waiting = [(t, r) for t in tracks if t not in big for r in t["open"]]
    if waiting:
        out += ["", "Open in the smaller tracks and other work:"]
        out += [f"- {short(t['title'], 45)}: {item(r, 70)} - {'; '.join(r['facts'][:3]) or r['state']}" for t, r in waiting]
    tail = leftovers(data)
    out += ["", "Other work, by repository: " + ", ".join(f"{t['repos'][0]} {len(t['units'])}" for t in other)] if other else []
    rest = [brief(t) for t in real if t not in big]
    room, shown = SIZE - sum(len(line) + 1 for line in out + tail), 0
    while shown < len(rest) and (room := room - len(rest[shown]) - 1) > 0:
        shown += 1
    if rest:
        out += ["", "Smaller tracks:", *rest[:shown]]
        if shown < len(rest):
            out.append(f"and {len(rest) - shown} more; --track <text> or --json shows them")
    return out + tail


def brief(t: dict) -> str:
    n = len(t["units"])
    return (f"{t['number']}. [{t['state']}] {short(t['title'], 70)}: {n} piece{'s' * (n != 1)}, {day(t['last'])}; "
            + item(t["units"][0], 50))


def leftovers(data: dict) -> list[str]:
    """What no track holds: changed files, work logs, other sessions and exported chats."""
    tracks, out = data["tracks"], []
    if data["uncommitted"]:
        out += ["", "Changed in this period and not committed:"]
        out += [f"- {u['path']} on {u['branch']}: {u['files']} files, {day(u['at'])}" for u in data["uncommitted"][:12]]
        if len(data["uncommitted"]) > 12:
            out.append(f"- {len(data['uncommitted']) - 12} more folders")
    many = {s["id"]: s for t in tracks for s in t["sessions"] if s["log"] and not s["main"]}
    done = {s["id"] for t in tracks for s in t["sessions"] if s["main"]}
    logged = [s for s in [*many.values(), *data["loose_sessions"]] if s["log"] and s["id"] not in done]
    if logged:
        out += ["", "Work logs of sessions that belong to no track, or to several:"]
        for s in sorted(logged, key=lambda s: when(s["log"]["at"]), reverse=True):
            out.append(f"- {session_name(s)}, {', '.join(s['repos'][:3])}" + (f": {short(s['log']['goal'], 110)}" if s["log"]["goal"] else ""))
            out += [f"  {p}" for p in points(s)]
    silent: dict[str, list[dict]] = {}
    for s in data["loose_sessions"]:
        if not s["log"]:
            silent.setdefault(s["repos"][0], []).append(s)
    if silent:
        out += ["", "Other sessions without a ticket, pull request or branch in a track:"]
        out += [f"- {repo}: " + ", ".join(map(session_name, rows[:8])) + (f" and {len(rows) - 8} more" if len(rows) > 8 else "")
                for repo, rows in silent.items()]
    if data["exports"]:
        by: dict[str, list[dict]] = {}
        for e in data["exports"]:
            by.setdefault(e["project"], []).append(e)
        newest = data["exports"][:3]
        out += ["", "Exported chats in the shared folder, by project (a listed session can be among them): "
                + ", ".join(f"{project} {len(rows)}" for project, rows in by.items()) + ". Newest: "
                + ", ".join(f"{short(e['name'], 50)} ({', '.join(filter(None, [e.get('host'), e['day'][5:]]))})" for e in newest)]
    return out
