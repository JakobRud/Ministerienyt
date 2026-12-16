#!/usr/bin/env python3
"""Afgør om en udløser skal hente nyheder; ingen tredjepartsafhængigheder."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

DEEP_SCHEDULE = "23 3 * * *"
AUDIT_SCHEDULE = "23 4 1 * *"
DEGRADED_FRESH_MINUTES = 10
PRIMARY_RUNNER = "ubuntu-latest"
ALTERNATE_RUNNER = "ubuntu-24.04-arm"
INDEPENDENT_RUNNER = "macos-15-intel"
RUNNERS = (PRIMARY_RUNNER, ALTERNATE_RUNNER, INDEPENDENT_RUNNER)
VIEW_PATHS = {"minister": "", "agency": "styrelsesnyt/"}
STATE_BRANCH = "ministerienyt-state"
DANISH_TIME = ZoneInfo("Europe/Copenhagen")


def broad_failure(failed: int, active: int) -> bool:
    return failed >= 4 and failed * 5 >= active


def affected_sources(payload: dict) -> tuple[int, list[dict]]:
    rows = [r for r in payload.get("sources", []) if isinstance(r, dict) and not r.get("retired_from")]
    return len(rows), [r for r in rows if r.get("crawl_ok", r.get("ok")) is False]


def choose_runner(payloads: list[dict], now: datetime) -> str:
    """Prøv den anden GitHub-familie efter et bredt forbindelsesudfald."""
    recent = []
    for payload in payloads:
        try:
            stamp = datetime.fromisoformat(str(payload["updated_at"]).replace("Z", "+00:00"))
            if stamp.tzinfo and -timedelta(minutes=5) <= now - stamp <= timedelta(hours=6):
                recent.append(payload)
        except (ValueError, KeyError, TypeError):
            continue
    labels = {p.get("crawl_runner", PRIMARY_RUNNER) for p in recent}
    last_runner = next((name for name in RUNNERS if labels == {name}), PRIMARY_RUNNER)
    # Overspring en optaget reserve allerede efter ét helt manglende tidsrum.
    # Et job uden tildelt maskine kan ikke selv gemme en fejlstatus.
    if len(recent) == 1:
        try:
            last_slot = datetime.fromisoformat(recent[0]["crawl_slot"])
            if last_slot.tzinfo and update_slot(now) - last_slot >= timedelta(hours=1):
                return PRIMARY_RUNNER if last_runner == ALTERNATE_RUNNER else ALTERNATE_RUNNER
        except (KeyError, ValueError, TypeError):
            pass
    # Sikkerhedsnet for status uden et gyldigt tidsrum.
    if recent and all(
        now - datetime.fromisoformat(p["updated_at"]) > timedelta(minutes=65) for p in recent
    ):
        return ALTERNATE_RUNNER
    for p in recent:
        active, failed = affected_sources(p)
        # Fortsæt på det net, som netop hentede en stor gruppe af kilderne.
        recovered = p.get("network_recovered")
        if (p.get("recovery_runner") in RUNNERS and isinstance(recovered, list)
                and broad_failure(len(recovered), active)):
            return p["recovery_runner"]
        # På reserven kan selv én kilde have et vedvarende DNS-problem.
        # Tæl særskilte tidsrum, ikke gentagne hentninger i samme tidsrum.
        if last_runner == INDEPENDENT_RUNNER and any(
            isinstance(row.get("issue_slots"), int) and row["issue_slots"] >= 2
            and any(marker in str(error).casefold() for error in row.get("errors", []) or []
                    for marker in ("nameresolutionerror", "failed to resolve"))
            for row in failed
        ):
            return ALTERNATE_RUNNER
        network = sum(any(
            marker in str(error).casefold()
            for error in row.get("errors", []) or []
            for marker in ("connecttimeout", "connect timeout", "nameresolutionerror", "failed to resolve")
        ) for row in failed)
        if broad_failure(network, active):
            # De to Linux-miljøer har vist de samme samtidige forbindelsesfejl.
            # Skift kun ved bredt netudfald, aldrig på grund af fx en 404.
            return ALTERNATE_RUNNER if last_runner == INDEPENDENT_RUNNER else INDEPENDENT_RUNNER
    return last_runner


def update_mode(event: str, schedule: str, full_audit: bool) -> str:
    if full_audit or (event == "schedule" and schedule == AUDIT_SCHEDULE):
        return "full"
    if event == "schedule" and schedule == DEEP_SCHEDULE:
        return "deep"
    return "fast"


def update_slot(now: datetime) -> datetime:
    """Seneste primære start (:07 og :37 hele døgnet)."""
    local = now.astimezone(DANISH_TIME)
    if local.minute < 7:
        # Gå tilbage i UTC, også når uret springer eller gentager en time.
        local = (now - timedelta(minutes=local.minute + 1)).astimezone(DANISH_TIME)
    minute = 37 if local.minute >= 37 else 7
    return local.replace(minute=minute, second=0, microsecond=0).astimezone(timezone.utc)


def schedule_decision(payload: dict | None, now: datetime, slot: datetime) -> tuple[bool, bool]:
    """En normal opdatering pr. visning og tidsrum; højst ét ekstra dækningsforsøg."""
    if not payload:
        return True, False
    try:
        if datetime.fromisoformat(payload["crawl_slot"]) != slot:
            return True, False
        updated_at = datetime.fromisoformat(payload["updated_at"])
        if updated_at.tzinfo is None or updated_at > now + timedelta(minutes=5):
            return True, False
    except (KeyError, ValueError, TypeError):
        return True, False
    active, failed = affected_sources(payload)
    retry = (
        broad_failure(len(failed), active) and not payload.get("crawl_slot_retry")
        and now - updated_at >= timedelta(minutes=DEGRADED_FRESH_MINUTES)
    )
    return retry, retry


def read_public_status(base_url: str, view: str, now: datetime) -> dict:
    suffix = VIEW_PATHS[view] + "status.json"
    request = Request(f"{base_url.rstrip('/')}/{suffix}?t={int(now.timestamp())}",
                      headers={"User-Agent": "Ministerienyt-update-check/9.0", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=15) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError("Status var ikke et objekt")
    return payload


def read_failed_attempt(repository: str, view: str, now: datetime) -> dict | None:
    if not repository:
        return None
    address = f"https://raw.githubusercontent.com/{repository}/{STATE_BRANCH}/{view}/last_failure.json"
    try:
        with urlopen(f"{address}?t={int(now.timestamp())}", timeout=5) as response:
            failure = json.load(response)
            return failure if isinstance(failure, dict) else None
    except (OSError, ValueError):
        return None


def latest_runner_status(published: dict | None, failure: dict | None) -> list[dict]:
    candidates = []
    for data in (published, failure):
        if not data:
            continue
        try:
            stamp = datetime.fromisoformat(data["updated_at"])
            if stamp.tzinfo:
                candidates.append((stamp, data))
        except (ValueError, TypeError, KeyError):
            continue
    return [max(candidates, key=lambda x: x[0])[1]] if candidates else []


def public_base_url() -> str:
    """Benyt først et eventuelt eget domæne, når det er konfigureret i Pages."""
    base = os.environ["PAGES_URL"].rstrip("/") + "/"
    config = Path(__file__).with_name("site_config.json")
    if config.exists():
        override = json.loads(config.read_text(encoding="utf-8")).get("public_base_url")
        if override:
            if not re.fullmatch(r"https://(?:[a-z0-9-]+\.)+[a-z]{2,63}/?", override):
                raise ValueError("public_base_url skal være en HTTPS-adresse til eget domæne.")
            base = override.rstrip("/") + "/"
    return base


def main() -> int:
    if "MODE" not in os.environ and "UPDATE_EVENT" in os.environ:
        # Under manuel upload kan 8.0.8's workflow nå at indlæse denne fil,
        # før pages.yml udskiftes. Bevar den eksisterende Pages-udgivelse.
        output = "run=false\nmode=fast\n"
        if os.environ.get("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
                file.write(output)
        print("Opdateringen venter på den nye workflowfil til version 8.1.")
        return 0
    mode = os.environ.get("MODE", "fast")
    force = os.environ.get("FORCE_UPDATE", "false") == "true"
    view = os.environ.get("VIEW", "minister")
    now = datetime.now(timezone.utc)
    slot = update_slot(now)
    run, retry = True, False
    payload = None
    try:
        payload = read_public_status(public_base_url(), view, now)
        if mode == "fast" and not force:
            run, retry = schedule_decision(payload, now, slot)
        print("Opdatering nødvendig." if run else "Visningen er allerede udgivet for dette tidsrum.")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # Statusfejl må ikke blokere genopretning.
        print("Status kunne ikke bekræftes; opdaterer. " + type(exc).__name__)
    failure = read_failed_attempt(os.environ.get("GITHUB_REPOSITORY", ""), view, now) if run else None
    runner = choose_runner(latest_runner_status(payload, failure), now)
    output = (
        f"run={'true' if run else 'false'}\nrunner={runner}\n"
        f"slot={slot.isoformat()}\nretry={'true' if retry else 'false'}\n"
    )
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
            file.write(output)
    print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
