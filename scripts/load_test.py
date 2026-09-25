"""How many people one portal process can serve at once - measured, not assumed.

Runs closed-loop virtual users against a running server and reports throughput and
latency per kind of request, at rising concurrency. The mix follows how the portal
is used: students' pages poll their own list every four seconds (frontend/src/
usePoll.ts), reviewers open nominations, a few staff read the analytics, and a
morning brings a burst of sign-ins.

Point it at an isolated copy, never at the live portal, and start that server with
PORTAL_OPEN_SIGN_IN=1 (sessions for the virtual users, without an account each) and
PORTAL_RATE_LIMIT=0 (every virtual user shares one address here, where the real
limiter keys on each person's):

    NOMINATION_DB=copy.sqlite PORTAL_OPEN_SIGN_IN=1 PORTAL_RATE_LIMIT=0 \\
        python -m uvicorn src.api.main:app --port 8001
    python scripts/load_test.py --base http://127.0.0.1:8001 --db copy.sqlite

Closed loop means no pause between a user's requests: it finds the most the
process can answer, which is then compared with what a crowd of real users - one
poll every four seconds each - actually asks for.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sqlite3
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field

import httpx

POLL_SECONDS = 4.0
REVIEWERS: list[str] = []


@dataclass
class Tally:
    """Latencies and failures for one kind of request."""

    times: list[float] = field(default_factory=list)
    failures: int = 0
    codes: dict[str, int] = field(default_factory=dict)

    def line(self, name: str, seconds: float) -> str:
        if not self.times:
            return f"  {name:22s} no successful requests, {self.failures} failed"
        ordered = sorted(self.times)

        def at(share: float) -> float:
            return ordered[min(len(ordered) - 1, int(share * len(ordered)))] * 1000

        return (
            f"  {name:22s} {len(ordered) / seconds:7.1f}/s  p50 {at(0.5):6.0f} ms  "
            f"p95 {at(0.95):6.0f} ms  p99 {at(0.99):6.0f} ms  failed {self.failures}"
            + (f" {self.codes}" if self.codes else "")
        )


async def session(
    client: httpx.AsyncClient, role: str, subject: str, category: str | None = None
) -> str:
    body = {"role": role, "subject_id": subject}
    if category:
        body["category"] = category
    response = await client.post("/api/session", json=body)
    response.raise_for_status()
    return response.json()["token"]


async def user(client, kind, token, stop, tallies, nominations):
    """One virtual user, asking again the moment each answer arrives."""
    headers = {"X-Session-Token": token}
    own: list[str] = []
    if kind == "reviewer":
        # A reviewer opens what is on their own desk: another desk's is a 404 by design.
        queue = await client.get("/api/nominations", headers=headers)
        if queue.status_code == 200:
            own = [row["id"] for row in queue.json()["nominations"]][:40]
    while time.perf_counter() < stop:
        if kind == "student":
            name, path = "student list", "/api/nominations"
        elif kind == "reviewer":
            if random.random() < 0.5 or not own:
                name, path = "reviewer queue", "/api/nominations"
            else:
                name, path = "reviewer opens one", f"/api/nominations/{random.choice(own)}"
        else:
            name, path = "analytics page", "/api/analytics/overview?period=all"
        started = time.perf_counter()
        try:
            response = await client.get(path, headers=headers)
            code = str(response.status_code)
        except httpx.HTTPError as error:
            code = type(error).__name__
        took = time.perf_counter() - started
        if code == "200":
            tallies[name].times.append(took)
        else:
            tallies[name].failures += 1
            tallies[name].codes[code] = tallies[name].codes.get(code, 0) + 1


async def phase(
    base: str,
    users: int,
    seconds: float,
    students: list[str],
    nominations: list[str],
    only: str = "",
) -> None:
    limits = httpx.Limits(max_connections=users + 10, max_keepalive_connections=users + 10)
    async with httpx.AsyncClient(base_url=base, timeout=60.0, limits=limits) as client:
        if only:
            kinds = [only] * users
        else:
            kinds = ["student"] * int(users * 0.80) + ["reviewer"] * int(users * 0.15)
            kinds += ["analytics"] * (users - len(kinds))
        tokens = []
        for index, kind in enumerate(kinds):
            if kind == "student":
                tokens.append(await session(client, "student", students[index % len(students)]))
            elif kind == "reviewer":
                # One account keeps at most 20 sessions, so reviewers are spread
                # across every Head of Department the database holds.
                tokens.append(await session(client, "committee", REVIEWERS[index % len(REVIEWERS)]))
            else:
                tokens.append(await session(client, "hos", "hos-01"))
        tallies: dict[str, Tally] = defaultdict(Tally)
        stop = time.perf_counter() + seconds
        started = time.perf_counter()
        await asyncio.gather(*(
            user(client, kind, token, stop, tallies, nominations)
            for kind, token in zip(kinds, tokens, strict=True)
        ))
        took = time.perf_counter() - started
        total = sum(len(t.times) for t in tallies.values())
        failed = sum(t.failures for t in tallies.values())
        print(
            f"\n{users} users at once, {took:.0f}s: "
            f"{total / took:.0f} answers a second, {failed} failed"
        )
        for name in sorted(tallies):
            print(tallies[name].line(name, took))
        print(f"  = enough for about {int(total / took * POLL_SECONDS)} people with the page open, "
              f"polling every {POLL_SECONDS:.0f}s")


async def logins(base: str, count: int, login: str, role: str, password: str) -> None:
    """A burst of real sign-ins: each checks a password with scrypt, a morning's costly part."""
    async with httpx.AsyncClient(base_url=base, timeout=120.0) as client:
        async def one() -> float:
            started = time.perf_counter()
            body = {"role": role, "login_id": login, "password": password}
            response = await client.post("/api/login", json=body)
            response.raise_for_status()
            return time.perf_counter() - started

        started = time.perf_counter()
        times = await asyncio.gather(*(one() for _ in range(count)))
        took = time.perf_counter() - started
        print(f"\n{count} sign-ins at once: all done in {took:.1f}s ({count / took:.1f} a second), "
              f"median {statistics.median(times):.2f}s, slowest {max(times):.2f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="http://127.0.0.1:8001")
    parser.add_argument(
        "--db", required=True, help="the database the server is using, read for handles"
    )
    parser.add_argument("--users", default="25,50,100,200")
    parser.add_argument("--seconds", type=float, default=15.0)
    parser.add_argument(
        "--logins", type=int, default=0, help="also time this many sign-ins at once"
    )
    parser.add_argument("--login", default="hod.cse")
    parser.add_argument("--password", default="")
    parser.add_argument(
        "--only", default="", help="one kind of user only: student, reviewer or analytics"
    )
    arguments = parser.parse_args()

    connection = sqlite3.connect(f"file:{arguments.db}?mode=ro", uri=True)
    REVIEWERS.extend(row[0] for row in connection.execute(
        "SELECT subject_id FROM accounts "
        "WHERE role = 'committee' AND designation = 'Head of Department'"))
    REVIEWERS.extend([] if REVIEWERS else ["sc-01"])
    students = [row[0] for row in connection.execute(
        "SELECT DISTINCT student_id FROM nominations ORDER BY student_id")]
    nominations = [row[0] for row in connection.execute(
        "SELECT id FROM nominations WHERE route_state = 'assigned' AND assigned_to = 'sc-01'")]
    connection.close()
    print(
        f"{len(students)} students and {len(nominations)} nominations "
        f"on sc-01's desk in {arguments.db}"
    )

    for users in (int(value) for value in arguments.users.split(",")):
        asyncio.run(
            phase(arguments.base, users, arguments.seconds, students, nominations, arguments.only)
        )
    if arguments.logins:
        asyncio.run(
            logins(
                arguments.base, arguments.logins, arguments.login, "committee", arguments.password
            )
        )


if __name__ == "__main__":
    main()
