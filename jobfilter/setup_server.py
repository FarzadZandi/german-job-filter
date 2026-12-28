"""The setup page: a small web page served only to this computer (127.0.0.1), with a key that only the page knows."""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook

from .adapters.base import JobAd
from .adapters.careerpage import employment_words
from .adapters.joblink import link_source
from .checks import apply
from .config import Config
from .export import (APPLICATION_STATUSES, MARKET_NAME, REMOVED_REASONS, ScoredJob, applications, job_key, refresh_lists,
                     remove_job, removed_keys, restore_job, update_application, write_applications, write_outputs)
from .geography import enrich_location
from .profile import FORMATS, GERMAN_LEVELS, LEVELS, MAX_PLACES, RADII, Profile, ProfileError
from .jobwords import read_job
from .scoring import MAX_FAMILIES, score_text
from .suggest import UnreadableCV, read_cv, suggest

MAX_REQUEST = 15 * 1024 * 1024
RESULT_LISTS = ("PRIORITY", "REVIEW", "DE Required")
RESULT_COLUMNS = ("title", "employer", "location", "distance_km", "score", "url", "must_have", "posted", "other_flags")
RESULT_LIMIT = 25
MAX_LINKS = 50


def _lines(value: object) -> list[str]:
    return [line.strip() for line in re.split(r"[\n,;]", str(value or "")) if line.strip()]


def _rows(path: Path) -> list[tuple[str, dict[str, Any]]]:
    if not path.exists():
        return []
    book = load_workbook(path, read_only=True)
    try:
        found = []
        for sheet in book.worksheets:
            lines = sheet.iter_rows(values_only=True)
            header = [str(value) for value in next(lines, ())]
            found += [(sheet.title, dict(zip(header, line))) for line in lines]
        return found
    finally:
        book.close()


class SearchRun:
    """One search at a time, in its own process, so the page stays usable."""

    def __init__(self, config_path: Path, output_dir: Path) -> None:
        self.config_path, self.log = config_path, output_dir / "last_run.log"
        self.process: subprocess.Popen | None = None

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, *command: str) -> None:
        if self.running:
            raise ProfileError("A search is already running.")
        self.log.parent.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        with self.log.open("w", encoding="utf-8") as handle:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "jobfilter", "--config", str(self.config_path), *command],
                stdout=handle, stderr=subprocess.STDOUT, cwd=self.config_path.parent,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}, **options)

    def stop(self) -> None:
        if self.running and self.process:
            self.process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)

    def state(self) -> dict[str, Any]:
        lines = self.log.read_text(encoding="utf-8", errors="replace").splitlines() if self.log.exists() else []
        code = self.process.poll() if self.process else None
        return {"running": self.running, "started": self.process is not None, "ok": code == 0 if code is not None else None,
                "lines": lines[-200:]}


class SetupApp:
    def __init__(self, config: Config, config_path: Path) -> None:
        self.config, self.key = config, secrets.token_urlsafe(24)
        self.run = SearchRun(config_path, config.output_dir)
        self.server: ThreadingHTTPServer | None = None
        # Open copies of the page. When the last one closes and none comes back (a reload does), the app closes.
        self.page_loaded, self.open_pages, self._pages_lock = threading.Event(), 0, threading.Lock()

    def page_opened(self) -> None:
        with self._pages_lock:
            self.open_pages += 1
        self.page_loaded.set()

    def page_gone(self, wait: float = 6.0) -> None:
        with self._pages_lock:
            self.open_pages = max(0, self.open_pages - 1)

        def close_if_none() -> None:
            with self._pages_lock:
                none = self.open_pages == 0
            if none and self.server is not None:
                self.run.stop()
                self.server.shutdown()

        threading.Timer(wait, close_if_none).start()

    def state(self, _: dict[str, Any]) -> dict[str, Any]:
        profile, problem = None, ""
        if self.config.search_path.exists():
            try:
                profile = asdict(Profile.load(self.config.search_path))
            except ProfileError as error:
                problem = f"{self.config.search_path.name} has a problem: {error} Saving here replaces it."
        return {"profile": profile, "problem": problem, "results": str(self.config.output_dir),
                "choices": {"formats": list(FORMATS), "german": list(GERMAN_LEVELS), "levels": list(LEVELS),
                            "radii": list(RADII), "max_places": MAX_PLACES, "max_families": MAX_FAMILIES}}

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        profile = Profile.from_dict(data["profile"])
        if "@" not in profile.contact_email or " " in profile.contact_email:
            raise ProfileError("Enter your e-mail address. It is sent to the job sites so they can reach you.")
        profile.save(self.config.search_path)
        unknown = [place.town for place in profile.places if enrich_location(place.town, place.town).distance_km is None]
        return {"searches": len(profile.searches()), "unknown_towns": unknown}

    def guide(self, data: dict[str, Any]) -> dict[str, Any]:
        """The whole prompt: the person's choice, their job names, their present profile and START_HERE.md."""
        names = _lines(data.get("job_names"))
        head = ["Follow the instructions below for the assistant. My CV is attached.",
                f"I want: {'one CV' if data.get('one_cv') else 'CV families'}",
                f"Job names I have in mind: {', '.join(names) or 'none'}"]
        if data.get("profile"):
            present = {key: value for key, value in asdict(Profile.from_dict(data["profile"])).items() if key != "contact_email"}
            head += ["", "This is my present profile. Update it:", "", "```yaml",
                     yaml.safe_dump(present, allow_unicode=True, sort_keys=False, width=110).strip(), "```"]
        guide = files("jobfilter").joinpath("data/START_HERE.md").read_text(encoding="utf-8")
        return {"text": "\n".join([*head, "", "---", "", guide[guide.index("# Instructions for the assistant"):]])}

    def one_cv(self, data: dict[str, Any]) -> dict[str, Any]:
        """One family straight from one CV, without an assistant. The other settings stay as they are."""
        profile = Profile.from_cv(self.cv(data), _lines(data.get("job_names")))
        if isinstance(data.get("settings"), dict):
            kept = {key: value for key, value in data["settings"].items() if key not in {"families", "tools"}}
            profile = Profile.from_dict({**kept, "tools": profile.tools, "families": asdict(profile)["families"]})
        return {"profile": asdict(profile)}

    def job_names(self, data: dict[str, Any]) -> dict[str, Any]:
        profile = Profile.from_dict(data["profile"])
        placed = profile.add_job_names(_lines(data.get("job_names")), str(data.get("family") or "").strip())
        return {"profile": asdict(profile), "placed": placed}

    def read_answer(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"profile": asdict(Profile.from_answer(str(data.get("text", ""))))}

    def results(self, _: dict[str, Any]) -> dict[str, Any]:
        """The jobs found so far, by CV family, best first."""
        families: dict[str, dict[str, Any]] = {}
        removed = removed_keys(self.config.output_dir)
        for name in ("jobs_vollzeit.xlsx", "jobs_other.xlsx"):
            for sheet, row in _rows(self.config.output_dir / name):
                if sheet in RESULT_LISTS and row.get("primary_cv_family"):
                    key = job_key(row)
                    if key in removed:
                        continue
                    family = families.setdefault(str(row["primary_cv_family"]), {"jobs": [], "total": 0, "asked": []})
                    family["total"] += 1
                    family["jobs"].append({column: row.get(column) for column in RESULT_COLUMNS} | {"list": sheet, "key": key})
        for _, row in _rows(self.config.output_dir / MARKET_NAME):
            family = families.get(str(row.get("cv_family")))
            if family and row.get("in_profile") == "no" and int(row.get("jobs") or 0) >= 2 and len(family["asked"]) < 12:
                family["asked"].append({"keyword": row["keyword"], "jobs": row["jobs"]})
        for family in families.values():
            family["jobs"].sort(key=lambda job: (RESULT_LISTS.index(job["list"]), -float(job["score"] or 0)))
            family["jobs"] = family["jobs"][:RESULT_LIMIT]
        answer: dict[str, Any] = {"families": dict(sorted(families.items()))}
        if removed:
            answer["removed"] = len(removed)
        return answer

    def cv(self, data: dict[str, Any]) -> dict[str, Any]:
        try:
            content = base64.b64decode(str(data.get("content", "")), validate=True)
        except binascii.Error as error:
            raise ProfileError("The file did not arrive completely. Try again.") from error
        return suggest(read_cv(str(data.get("name", "")), content))

    def start(self, data: dict[str, Any]) -> dict[str, Any]:
        if not self.config.search_path.exists():
            raise ProfileError("Save your search first.")
        try:
            limit = int(data.get("max_ads", 50))
        except (TypeError, ValueError) as error:
            raise ProfileError("The number of ads must be a whole number.") from error
        if limit < 0:
            raise ProfileError("The number of ads must be 0 (all) or more.")
        self.run.start("run", "--max-ads", str(limit))
        return self.run.state()

    def add_links(self, data: dict[str, Any]) -> dict[str, Any]:
        """Read jobs the person found, given as links, in the same way as a search."""
        if not self.config.search_path.exists():
            raise ProfileError("Save your search first.")
        links = [line.strip() for line in str(data.get("links") or "").splitlines() if line.strip()]
        if not links or len(links) > MAX_LINKS:
            raise ProfileError(f"Paste 1 to {MAX_LINKS} links, one per line.")
        for link in links:
            link_source(link)
        self.run.start("add", "--", *links)
        return self.run.state()

    def add_text(self, data: dict[str, Any]) -> dict[str, Any]:
        """Match one ad whose text the person pasted."""
        if not self.config.search_path.exists():
            raise ProfileError("Save your search first.")
        if self.run.running:
            raise ProfileError("A search is running. Add the job when it has finished.")
        title, employer, town, url, text = (str(data.get(key) or "").strip() for key in ("title", "employer", "town", "url", "text"))
        if not title or not employer or len(text) < 40:
            raise ProfileError("Fill in the job title, the employer and the text of the ad.")
        if url:
            link_source(url)
        profile = Profile.load(self.config.search_path)
        keywords = profile.dictionary()
        kind = employment_words(None, text) or ("Vollzeit" if "vollzeit" in profile.formats else "")
        ad = JobAd(url, title, employer, town, full_text=text, employment_type=kind)
        result = apply(score_text(title, text, keywords, self.config.thresholds, employment_type=kind), title, employer, text,
                       keywords, added=True)
        write_outputs([ScoredJob(ad, "added", result, read_job(text, title, employer, keywords))], self.config.output_dir,
                      keywords=keywords, home=profile.home)
        return {"family": result.primary_cv_family, "list": result.band}

    def stop(self, _: dict[str, Any]) -> dict[str, Any]:
        self.run.stop()
        return self.run.state()

    def _refresh_excel(self, lists: bool = True) -> bool:
        """Write applications.xlsx and the Excel lists again.

        False when a search is writing the lists, or Excel has one of the files open.
        """
        try:
            write_applications(self.config.output_dir)
        except OSError:
            return False
        if not lists:
            return True
        if self.run.running:
            return False
        try:
            profile = Profile.load(self.config.search_path) if self.config.search_path.exists() else None
            refresh_lists(self.config.output_dir, profile.dictionary() if profile else None, profile.home if profile else "")
        except (OSError, ProfileError):
            return False
        return True

    def remove_job(self, data: dict[str, Any]) -> dict[str, Any]:
        """Take a job off the list: the person applied, or does not want it."""
        reason = str(data.get("reason") or "")
        if reason not in REMOVED_REASONS:
            raise ProfileError("Choose Applied or Not interested.")
        record: dict[str, Any] = {key: str(data.get(key) or "").strip() for key in ("url", "title", "employer", "location", "list")}
        if not record["title"]:
            raise ProfileError("This job has no title.")
        # The job's own row adds the ad's text, the proposed CV family and the date it was found.
        key = job_key(record)
        row = next((row for name in ("jobs_vollzeit.xlsx", "jobs_other.xlsx") for _, row in _rows(self.config.output_dir / name)
                    if job_key(row) == key), None)
        if row:
            record |= {name: row.get(name) for name in ("primary_cv_family", "fetched_date", "posted", "full_text")}
        try:
            key = remove_job(self.config.output_dir, record, reason, cv=str(data.get("cv") or ""),
                             applied_on=str(data.get("applied_on") or ""), note=str(data.get("note") or ""))
        except ValueError as error:
            raise ProfileError(str(error)) from error
        return {"key": key, "reason": REMOVED_REASONS[reason], "excel": self._refresh_excel()}

    def applications(self, _: dict[str, Any]) -> dict[str, Any]:
        """The jobs the person applied for, with the CV used and the status (all decided jobs are in applications.xlsx)."""
        return {"applications": applications(self.config.output_dir), "statuses": list(APPLICATION_STATUSES)}

    def update_application(self, data: dict[str, Any]) -> dict[str, Any]:
        """Change the status, the CV, the date or the note of one application."""
        values = {name: (str(data[name]) if data.get(name) is not None else None) for name in ("status", "cv", "note", "applied_on")}
        try:
            entry = update_application(self.config.output_dir, str(data.get("key") or ""), **values)
        except ValueError as error:
            raise ProfileError(str(error)) from error
        return {"application": entry, "excel": self._refresh_excel(lists=False)}

    def restore_job(self, data: dict[str, Any]) -> dict[str, Any]:
        """Put a removed job back on its list (Undo)."""
        if not restore_job(self.config.output_dir, str(data.get("key") or "")):
            raise ProfileError("This job is not in the removed list.")
        return {"excel": self._refresh_excel()}

    def quit(self, _: dict[str, Any]) -> dict[str, Any]:
        """Close the whole program, like Ctrl+C in its window. A running search is stopped and keeps what it read."""
        self.run.stop()
        if self.server is not None:
            threading.Timer(0.3, self.server.shutdown).start()
        return {"closed": True}

    def progress(self, _: dict[str, Any]) -> dict[str, Any]:
        return self.run.state()

    def folder(self, _: dict[str, Any]) -> dict[str, Any]:
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(self.config.output_dir)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(self.config.output_dir)])
        return {}


ACTIONS = ("state", "save", "guide", "read_answer", "one_cv", "job_names", "results", "cv", "start", "add_links", "add_text", "stop",
           "progress", "folder", "remove_job", "restore_job", "applications", "update_application", "quit")


def _handler(app: SetupApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def _send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; img-src data:; connect-src 'self'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict[str, Any]) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")

        def _local(self) -> bool:
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self) -> None:  # noqa: N802
            if not self._local() or self.path != f"/?key={app.key}":
                return self._json(404, {"error": "Open the page with the address the program printed."})
            page = files("jobfilter").joinpath("data/setup.html").read_text(encoding="utf-8")
            page = page.replace("__KEY__", app.key).replace("__LOGO__", _logo())
            app.page_opened()
            self._send(200, page.encode("utf-8"), "text/html")

        def do_POST(self) -> None:  # noqa: N802
            if self._local() and secrets.compare_digest(self.path, f"/api/gone?key={app.key}"):
                # The page was closed or reloaded (a beacon, which cannot carry the key header).
                app.page_gone()
                return self._json(200, {})
            name = self.path.removeprefix("/api/")
            if not self._local() or not secrets.compare_digest(self.headers.get("X-Key", ""), app.key) or name not in ACTIONS:
                return self._json(403, {"error": "Not allowed."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size > MAX_REQUEST:
                    self.close_connection = True
                    return self._json(413, {"error": "This file is too large."})
                data = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(data, dict):
                    raise ProfileError("Unexpected request.")
                self._json(200, getattr(app, name)(data))
            except (ProfileError, UnreadableCV) as error:
                self._json(400, {"error": str(error)})
            except (ValueError, KeyError, TypeError, OSError) as error:
                self._json(400, {"error": f"That did not work: {error}"})

    return Handler


def _logo() -> str:
    """The logo as a data address, so the page and its window icon need no second request."""
    data = files("jobfilter").joinpath("data/logo.png").read_bytes()
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def _app_browser() -> str:
    """Edge or Chrome, which can show the page as a window of its own (app mode), or ""."""
    if os.name == "nt":
        roots = [os.environ.get(name, "") for name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        tails = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
        candidates = [os.path.join(root, tail) for tail in tails for root in roots if root]
    elif sys.platform == "darwin":
        candidates = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                      "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                      "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    else:
        candidates = [shutil.which(name) or "" for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((path for path in candidates if path and os.path.isfile(path)), "")


def open_window(address: str, profile_dir: Path, on_close=None, page_loaded: threading.Event | None = None) -> None:
    """Show the app in a window of its own. Closing that window closes the app. Without Edge or Chrome, the
    page opens in the usual browser. Edge sometimes starts itself again for a new profile, so the first program
    ends at once although the window opens: the usual browser is used only when the page was never loaded."""
    browser = _app_browser()
    if not browser:
        webbrowser.open(address)
        return
    profile_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # A profile of its own makes the window a separate program, so the app knows when it is closed.
    process = subprocess.Popen([browser, f"--app={address}", f"--user-data-dir={profile_dir}", "--window-size=1100,900",
                                "--no-first-run", "--no-default-browser-check"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def watch() -> None:
        process.wait()
        if time.monotonic() - started >= 5:
            if on_close:
                on_close()
        elif not (page_loaded and page_loaded.wait(15)):
            webbrowser.open(address)  # no window showed the page: use the usual browser

    threading.Thread(target=watch, daemon=True).start()


def make_server(config: Config, config_path: Path, port: int = 0) -> tuple[ThreadingHTTPServer, SetupApp, str]:
    app = SetupApp(config, config_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(app))
    app.server = server
    return server, app, f"http://127.0.0.1:{server.server_address[1]}/?key={app.key}"


def serve(config: Config, config_path: Path, *, port: int = 0, open_browser: bool = True) -> None:
    server, app, address = make_server(config, config_path, port)
    print(f"Setup page: {address}\nKeep this window open. Press Ctrl+C, or the button Close the app on the page, to close it.", flush=True)
    if open_browser:
        threading.Timer(0.4, open_window, (address, config.cache_dir / "window", server.shutdown, app.page_loaded)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.run.stop()
        server.server_close()
        print("The job filter is closed.", flush=True)
