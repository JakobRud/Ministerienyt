#!/usr/bin/env python3
"""Byg og gem én visning ad gangen; udgiv altid et komplet Pages-websted."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
from dataclasses import fields
from datetime import datetime
from pathlib import Path

import ministerier_nyheder as news
from update_gate import public_base_url, STATE_BRANCH, VIEW_PATHS, INDEPENDENT_RUNNER, ALTERNATE_RUNNER

DATA_FILES = (
    "archive.json", "health.json", "source_state.json", "source_audit.json",
    "diagnostics.json", "diagnostics.html", "alerts.json", "rejected_candidates.json",
)
PUBLIC_FILES = ("index.html", "feed.xml", "status.json", "manifest.webmanifest",
                "service-worker.js", "robots.txt", "icon-192.png", "icon-512.png")


def git(repo: Path, *args: str, check: bool = True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check)


def load_state(repo: Path, state: Path, *, writable: bool) -> None:
    ref = f"refs/heads/{STATE_BRANCH}"
    remote = git(repo, "ls-remote", "--exit-code", "origin", ref, check=False)
    if remote.returncode == 2:
        if not writable:
            state.mkdir()
            return
        git(repo, "worktree", "add", "--detach", str(state), "HEAD")
        git(state, "rm", "-rq", "--", ".")
    else:
        remote.check_returncode()
        git(repo, "fetch", "--no-tags", "--depth=1", "origin", ref)
        git(repo, "worktree", "add", "--detach", str(state), "FETCH_HEAD")


def commit_state(state: Path, view: str, label: str) -> None:
    git(state, "add", "--", view)
    diff = git(state, "diff", "--cached", "--quiet", check=False)
    if diff.returncode == 0:
        return
    if diff.returncode != 1:
        diff.check_returncode()
    git(state, "-c", "user.name=github-actions[bot]", "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", f"Gem {view}: {label} [skip ci]")
    git(state, "push", "origin", f"HEAD:refs/heads/{STATE_BRANCH}")


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Forventede JSON-objekt i {path.name}")
    return data


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prefix(view: str) -> str:
    return "agency_" if view == "agency" else ""


def allowed_sources(repo: Path, view: str) -> list[dict]:
    return news.load_sources_config(repo / (prefix(view) + "sources.json"))


def view_config(repo: Path, view: str) -> dict:
    return news.load_site_config(repo / (prefix(view) + "site_config.json"))


def copy_baseline(repo: Path, view: str, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    for name in DATA_FILES:
        source = repo / (prefix(view) + name)
        if source.is_file():
            shutil.copyfile(source, to / name)


def include_audit(repo: Path, view: str, data: Path, audit: Path) -> None:
    if not (audit / "archive.json").is_file():
        return
    names = {s["name"] for s in allowed_sources(repo, view)}
    current, _ = news.load_archive(data / "archive.json", names)
    saved, _ = news.load_archive(audit / "archive.json", names)
    ids = {x.article_id for x in current}
    urls = {news.canonical_url(x.url) for x in current}
    additions = [x for x in saved if x.article_id not in ids and news.canonical_url(x.url) not in urls]
    if additions:
        news.save_archive(data / "archive.json", news.merge_archive(current, additions))
    if (audit / "source_audit.json").is_file():
        shutil.copyfile(audit / "source_audit.json", data / "source_audit.json")
    print(f"{view}: {len(additions)} hidtil usete arkivfund kontrolleres før næste udgivelse.")


def crawl_view(repo: Path, state: Path, result: Path, view: str, mode: str, base: str) -> None:
    data = result / "data"
    public = result / "public"
    data.mkdir(parents=True)
    public.mkdir()
    previous = state / view / "data"
    if previous.is_dir():
        shutil.copytree(previous, data, dirs_exist_ok=True)
    else:
        copy_baseline(repo, view, data)
    include_audit(repo, view, data, state / view / "audit")

    run_collector(repo, result, view, mode, base)


def run_collector(repo: Path, result: Path, view: str, mode: str, base: str, *, recover=False):
    data, public = result / "data", result / "public"
    url = base + VIEW_PATHS[view]
    flags = {"fast": ["--fast"], "deep": [], "full": ["--full-audit"]}[mode]
    if recover:
        flags.append("--recover-network")
    subprocess.run([
        sys.executable, str(repo / "ministerier_nyheder.py"),
        "--sources", str(repo / (prefix(view) + "sources.json")),
        "--config", str(repo / (prefix(view) + "site_config.json")),
        "--site-url", url, "--feed-url", url + "feed.xml",
        "--archive", str(data / "archive.json"),
        "--source-state", str(data / "source_state.json"),
        "--source-audit-output", str(data / "source_audit.json"),
        "--health-output", str(data / "health.json"),
        "--status-output", str(public / "status.json"),
        "--rss-output", str(public / "feed.xml"),
        "--html-output", str(public / "index.html"),
        "--diagnostics-output", str(data / "diagnostics.json"),
        "--diagnostics-html", str(data / "diagnostics.html"),
        "--rejected-log", str(data / "rejected_candidates.json"),
        "--alerts-output", str(data / "alerts.json"), *flags,
    ], cwd=repo, check=True)
    if mode == "fast":
        status = validate_public(public)
        if not recover and os.environ.get("GITHUB_OUTPUT") and news.network_targets(status):
            runner = (ALTERNATE_RUNNER if status["crawl_runner"] == INDEPENDENT_RUNNER
                      else INDEPENDENT_RUNNER)
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
                file.write(f"recovery_runner={runner}\n")


def validate_public(public: Path) -> dict:
    if not all((public / name).is_file() and (public / name).stat().st_size for name in PUBLIC_FILES):
        raise ValueError(f"Ufuldstændig visning: {public}")
    status = read_json(public / "status.json")
    updated = datetime.fromisoformat(status["updated_at"])
    if updated.tzinfo is None or not any((public / "archive").glob("20[0-9][0-9].json")):
        raise ValueError("Visningen mangler tidsstempel eller årsarkiv.")
    # Ældre, gemte visninger kan mangle optællingen. Alle nye har den.
    if "display_items_after_deduplication" in status:
        expected = status["display_items_after_deduplication"]
        ids, urls = set(), []
        for path in sorted((public / "archive").glob("20[0-9][0-9].json"), reverse=True):
            part = read_json(path)
            rows = part.get("items")
            if (part.get("year") != int(path.stem) or not isinstance(rows, list) or not rows
                    or len(rows) != part.get("count")):
                raise ValueError(f"Ufuldstændigt årsarkiv: {path.name}")
            for item in rows:
                key = item.get("id")
                if not key or key in ids or not item.get("title") or not item.get("url"):
                    raise ValueError(f"Manglende artikeldata eller gentaget ID i {path.name}")
                ids.add(key)
                urls.append(item["url"])
        feed = news.SafeET.parse(public / "feed.xml")
        if len(urls) != expected or urls != [r.findtext("link") for r in feed.findall("./channel/item")]:
            raise ValueError("Uoverensstemmelse mellem årsarkiv, status og RSS.")
        if f'data-updated="{updated.isoformat()}"' not in (public / "index.html").read_text(encoding="utf-8"):
            raise ValueError("Uoverensstemmelse mellem sidens og statusfilens tidsstempel.")
    if status.get("version") == "9.0" or (public / "reader.json").exists():
        reader = read_json(public / "reader.json")
        recent = read_json(public / "recent.json")
        if not reader.get("feeds") or not recent.get("items") or recent.get("updated") != updated.isoformat():
            raise ValueError("Den personlige nyhedsoversigt er ufuldstændig.")
        if {s["url"]: s["count"] for s in reader["shards"]} != {
                "archive/"+p.name: read_json(p)["count"] for p in (public/"archive").glob("20[0-9][0-9].json")}:
            raise ValueError("Krydsarkivet matcher ikke årsarkiverne.")
        for row in reader["feeds"]:
            path = row["path"]
            if not re.fullmatch(r"feeds/[0-9a-f]{16}\.xml", path) or news.SafeET.parse(public/path).find("channel/title") is None:
                raise ValueError("Ugyldigt RSS-feed.")
    return status


def bootstrap_view(repo: Path, view: str, target: Path, base: str) -> None:
    # Ved første udrulning bruges arkiv og kontrol fra 8.0.8 til den
    # anden visning, med det oprindelige tidsstempel og alle artikel-ID'er.
    data, public = target / "data", target / "public"
    copy_baseline(repo, view, data)
    sources = allowed_sources(repo, view)
    names = {s["name"] for s in sources}
    items, _ = news.load_archive(data / "archive.json", names)
    if not items:
        raise ValueError(f"Intet bevaret arkiv til {view}; udgivelsen erstattes ikke.")
    health = read_json(data / "health.json")
    updated = datetime.fromisoformat(health["updated_at"])
    valid = {f.name for f in fields(news.SourceStatus)}
    statuses = [news.SourceStatus(**{k: v for k, v in row.items() if k in valid})
                for row in health["sources"] if row["name"] in names]
    config = view_config(repo, view)
    _, _, lookup, _ = news.source_presentation(sources, statuses, config, updated)
    display = news.deduplicate_for_display(items)
    archive_shards = news.write_archive_shards(public, display, lookup)
    url = base + VIEW_PATHS[view]
    news.write_reader_assets(public, display, lookup, archive_shards, url, config, updated)
    (public / "index.html").write_text(news.build_html(
        display, url + "feed.xml", sources, statuses, site_url=url,
        noindex=bool(config.get("noindex")), goatcounter_code=str(config.get("goatcounter_code", "")),
        ui_config=config, archive_shards=archive_shards, presentation_at=updated, updated_at=updated,
    ), encoding="utf-8")
    (public / "feed.xml").write_bytes(news.build_rss(display, url, url + "feed.xml", lookup, config, updated_at=updated))
    write_json(public / "status.json", dict(health, version=news.APP_VERSION))
    (public / "robots.txt").write_text(
        "User-agent: *\nDisallow: /\n" if config.get("noindex") else "User-agent: *\nAllow: /\n", encoding="utf-8"
    )
    news.generate_pwa_assets(public, config)
    validate_public(public)


def write_sitemap(site: Path, base: str) -> None:
    # Begge visninger udgives uafhængigt. Brug de faktiske sider, ikke filtrerede URL'er.
    # GitHub bruger kontonavnets store/små bogstaver. Normalisér som canonical,
    # men bevar stiens store M i /Ministerienyt/.
    base = news.normalize_url(base, keep_query=False)
    root = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for suffix in VIEW_PATHS.values():
        head = (site / suffix / "index.html").read_text(encoding="utf-8").partition("</head>")[0]
        doc = BeautifulSoup(head, "html.parser")
        canonical = doc.select_one('link[rel="canonical"]')
        robots = doc.select_one('meta[name="robots"]')
        url = base.rstrip("/") + "/" + suffix
        if canonical and canonical.get("href") == url and not (robots and "noindex" in robots.get("content", "").lower()):
            ET.SubElement(ET.SubElement(root, "url"), "loc").text = url
    target = site / "sitemap.xml"
    if len(root):
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)
        with (site / "robots.txt").open("a", encoding="utf-8") as file:
            file.write("\nSitemap: " + base.rstrip("/") + "/sitemap.xml\n")
    else:
        target.unlink(missing_ok=True)


def publish_google_verification(repo: Path, site: Path) -> None:
    """Medtag kun Googles uændrede bekræftelsesfiler fra main i det færdige site."""
    for src in repo.glob("google*.html"):
        if (not re.fullmatch(r"google[a-zA-Z0-9_-]+\.html", src.name)
                or src.is_symlink() or not src.is_file() or src.stat().st_size > 512):
            continue
        data = src.read_bytes()
        if data.strip() == ("google-site-verification: " + src.name).encode("ascii"):
            (site / src.name).write_bytes(data)


def receive_live(repo: Path, state: Path, result: Path, site: Path, view: str, base: str) -> bool:
    candidate = validate_public(result / "public")
    target = state / view
    work_failure = target / "last_failure.json"
    if not candidate.get("healthy_sources"):
        target.mkdir(parents=True, exist_ok=True)
        write_json(work_failure, candidate)
        print(f"{view}: Ingen kilder kunne hentes. Senest brugbare visning bevares.")
        return False
    if (target / "public").is_dir():
        previous = validate_public(target / "public")
        current_stamp = datetime.fromisoformat(candidate["updated_at"])
        previous_stamp = datetime.fromisoformat(previous["updated_at"])
        if candidate.get("total_archive_items", 0) < previous.get("total_archive_items", 0) * 0.9:
            raise ValueError(f"{view}: arkivet er faldet mere end 10 %. Bevarer den seneste udgave.")
        if previous_stamp > current_stamp:
            raise ValueError(f"{view}: et nyere resultat er allerede gemt.")
    sibling = next(name for name in VIEW_PATHS if name != view)
    if not (state / sibling / "public").is_dir():
        bootstrap_view(repo, sibling, state / sibling, base)
    validate_public(state / sibling / "public")
    for folder in ("public", "data"):
        destination = target / folder
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(result / folder, destination)
    if site.exists():
        raise ValueError("Den samlede udgivelsesmappe skal være ny.")
    # Kopiér roden først, så dens filer aldrig kan overskrive underpunktet.
    for name, suffix in VIEW_PATHS.items():
        shutil.copytree(state / name / "public", site / suffix)
    write_sitemap(site, base)
    publish_google_verification(repo, site)
    work_failure.unlink(missing_ok=True)
    return True


def receive_audit(state: Path, result: Path, view: str) -> None:
    data = result / "data"
    if not (data / "archive.json").is_file():
        raise ValueError("Arkivkontrollen har ikke leveret et læsbart arkiv.")
    target = state / view / "audit"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("archive.json", "source_audit.json"):
        if (data / name).is_file():
            shutil.copyfile(data / name, target / name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["crawl", "recover", "publish", "audit"])
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    parser.add_argument("--site", default=Path("site"), type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parent
    view = os.environ["VIEW"]
    if view not in VIEW_PATHS:
        raise ValueError("Ukendt visning.")
    base = public_base_url()
    if args.command == "recover":
        before = validate_public(args.result / "public")
        run_collector(repo, args.result, view, "fast", base, recover=True)
        after = validate_public(args.result / "public")
        if after["healthy_sources"] > before["healthy_sources"] and os.getenv("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
                file.write("improved=true\n")
        return 0
    load_state(repo, args.state.resolve(), writable=args.command != "crawl")
    if args.command == "crawl":
        crawl_view(repo, args.state, args.result, view, os.environ["MODE"], base)
    elif args.command == "publish":
        publishable = receive_live(repo, args.state, args.result, args.site, view, base)
        commit_state(args.state, ".", f"udgivelse af {view}" if publishable else f"hentefejl i {view}")
        if os.environ.get("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
                file.write(f"publishable={'true' if publishable else 'false'}\n")
    else:
        receive_audit(args.state, args.result, view)
        commit_state(args.state, view, "arkivkontrol")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
