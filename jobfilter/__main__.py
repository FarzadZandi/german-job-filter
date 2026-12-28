from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from dataclasses import replace
from pathlib import Path

from .adapters import adapter_for_url
from .adapters.company_ats import load_company_sources
from .adapters.imported_csv import imported_csv_source_url
from .adapters.joblink import link_source
from .config import Config
from .fetch import FetchError, Fetcher
from .profile import Profile, ProfileError
from .runner import enrich_external_description, format_summary, run
from .scoring import load_keywords, score_text
from .suggest import UnreadableCV, read_cv, suggest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobfilter", description="Find and sort jobs in Germany by your own CV families.")
    parser.add_argument("--config", default="config.yaml")
    commands = parser.add_subparsers(dest="command")
    setup = commands.add_parser("setup", help="open the setup page (the default)")
    setup.add_argument("--port", type=int, default=0)
    setup.add_argument("--no-browser", action="store_true", help="only print the address")
    commands.add_parser("check", help="check the search profile and list its searches")
    cv = commands.add_parser("suggest", help="suggest titles, terms and tools from a CV")
    cv.add_argument("file", type=Path)
    run_parser = commands.add_parser("run", help="search, score and write the Excel lists")
    run_parser.add_argument("--url", action="append", default=[], help="a Jobsuche search address, instead of the profile's own")
    run_parser.add_argument("--urls-file", type=Path)
    run_parser.add_argument("--max-pages", type=int, help="limit of result pages per search; 0 means all")
    run_parser.add_argument("--max-ads", type=int, help="limit of ads to read; 0 means all")
    run_parser.add_argument("--since", help="only ads of the last days, for example 7d")
    run_parser.add_argument("--out", type=Path)
    add = commands.add_parser("add", help="read jobs you found yourself, given as links")
    add.add_argument("links", nargs="+", help='an address, or "Title | address"')
    score = commands.add_parser("score-text", help="score one saved ad")
    score.add_argument("--file", required=True, type=Path)
    score.add_argument("--title", default="")
    score.add_argument("--employment-type", default="")
    explain = commands.add_parser("explain", help="fetch and explain one Jobsuche ad")
    explain.add_argument("--url", required=True)
    return parser


def _urls(args: argparse.Namespace) -> list[str]:
    values = list(args.url)
    if args.urls_file:
        values.extend(line.strip() for line in args.urls_file.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#"))
    return values


def _profile(config: Config) -> Profile | None:
    """The person's profile, or None when config.yaml names a finished dictionary instead."""
    if config.keywords_path:
        return None
    if not config.search_path.exists():
        raise ProfileError("No search profile yet. Run: jobfilter setup")
    return Profile.load(config.search_path)


def _more_sources(config: Config) -> list[str]:
    sources = load_company_sources(config.companies_path, ("germany", "deutschland")) if config.companies_path else []
    if config.import_csv:
        sources.append(imported_csv_source_url(config.import_csv, source="csv"))
    return sources


def _command(args: argparse.Namespace) -> int:
    config = Config.load(args.config)
    if args.command in {None, "setup"}:
        from .setup_server import serve
        serve(config, Path(args.config).expanduser().resolve(), port=getattr(args, "port", 0),
              open_browser=not getattr(args, "no_browser", False))
        return 0
    if args.command == "suggest":
        for name, values in suggest(read_cv(args.file.name, args.file.read_bytes())).items():
            print(f"{name}: {', '.join(values) or '-'}")
        return 0

    profile = _profile(config)
    keywords = profile.dictionary() if profile else load_keywords(config.keywords_path)
    if profile and profile.contact_email and "replace-with" in config.contact_email:
        config = replace(config, contact_email=profile.contact_email)

    if args.command == "check":
        if not profile:
            print(f"Dictionary {config.keywords_path} is valid: {len(keywords['cv_families'])} CV families.")
            return 0
        searches = profile.searches()
        for code, family in profile.codes():
            own = [url for name, url in searches if name == code]
            print(f"{code} {family.name}: {len(own)} searches, for example {own[0]}")
        portals = ""
        if profile.employer_portals:
            from .employers import searched
            portals = f", {len(searched())} employer portals"
        print(f"The profile is valid: {len(profile.families)} CV families, {len(searches)} searches, "
              f"{len(profile.career_pages)} career pages{portals}.")
        return 0
    if args.command == "score-text":
        result = score_text(args.title, args.file.read_text(encoding="utf-8"), keywords, config.thresholds, employment_type=args.employment_type)
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "add":
        paths = run([link_source(link) for link in args.links], config, max_ads=0, keywords=keywords,
                    home=profile.home if profile else "")
        print(format_summary(paths[2]))
        return 0
    if args.command == "run":
        urls, groups = _urls(args), {}
        if not urls:
            if profile:
                searches = profile.searches()
                urls, groups = [url for _, url in searches], {url: code for code, url in searches}
            urls += [*(profile.career_sources() if profile else []), *_more_sources(config)]
        full_time_xlsx, other_xlsx, stats = run(
            urls, config, max_pages=args.max_pages, max_ads=args.max_ads, since=args.since, output_dir=args.out,
            keywords=keywords, groups=groups, home=profile.home if profile else "",
        )
        print(format_summary(stats))
        print(f"Vollzeit Excel: {full_time_xlsx}")
        print(f"Other Excel: {other_xlsx}")
        print(f"All jobs so far: {full_time_xlsx.parent.parent}")
        return 0
    fetcher = Fetcher(config)
    ad = adapter_for_url(args.url).parse_detail(fetcher.get(args.url, cache_detail=True).text, args.url)
    try:
        ad, _ = enrich_external_description(ad, fetcher)
    except (FetchError, ValueError) as exc:
        # Explain remains useful when a partner page is unavailable; the run
        # command logs and counts the same condition.
        logging.warning("Could not use external description: %s", exc)
    result = score_text(ad.title, ad.full_text, keywords, config.thresholds, employment_type=ad.employment_type)
    print(json.dumps({"job": {"title": ad.title, "employer": ad.employer, "url": ad.url}, "score": result.as_dict()}, ensure_ascii=False, indent=2))
    return 0


def _interrupt(*_: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if hasattr(signal, "SIGBREAK"):  # Windows: the page's Stop button
        signal.signal(signal.SIGBREAK, _interrupt)
    try:
        return _command(args)
    except (FetchError, ProfileError, UnreadableCV, FileNotFoundError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
