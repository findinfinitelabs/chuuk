"""The dictionary and phrase rows, held in memory for the Database page.

Reading both collections costs thousands of request units, and the page used to
do it on every page turn, which is what made Cosmos DB answer 429. Here they are
read once, in small pauses, and kept. One worker reads; the other takes its copy
from a file.

Edits are seen without reading everything again: a listener on the database
client notes the id of every row this app inserts, changes or deletes, in a
small journal that the workers share, and only those rows are fetched. Changes
made outside the app appear at the next full read (``TTL``).
"""
from __future__ import annotations

import fcntl
import logging
import os
import pickle
import tempfile
import threading
import time
from pathlib import Path

from pymongo import monitoring

from src.utils.cosmos_retry import retry_throttled

log = logging.getLogger(__name__)

TTL = 6 * 3600
PAGE, PAUSE = 400, 0.25
COLLECTIONS = ("dictionary_entries", "phrases")
FIELDS = (
    "chuukese_word", "chuukese_sentence", "chuukese_phrase", "chuukese", "english_translation", "english", "type", "grammar",
    "grammar_modifier", "scripture", "search_direction", "definition", "source_type", "confidence", "confidence_score",
    "date_added", "created_date", "examples", "notes", "references", "user_confirmed", "is_base_word", "edited_by",
    "definition_senses", "form", "literal", "see_also", "grammar_note", "aliases", "citation", "link",
    "source",
)
PROJECTION = {f: 1 for f in FIELDS}


def _dir() -> Path:
    d = Path(tempfile.gettempdir()) / f"chuuk_entry_rows_{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    return d


def _journal() -> Path:
    return _dir() / "changed.log"


class WriteListener(monitoring.CommandListener):
    """Notes which rows a write touched. Never raises into the write."""

    def started(self, event):
        key = {"insert": "documents", "update": "updates", "delete": "deletes"}.get(event.command_name)
        if not key or event.command.get(event.command_name) not in COLLECTIONS:
            return
        try:
            ids = []
            for op in event.command.get(key) or [{}]:
                got = op.get("_id") if key == "documents" else (op.get("q") or {}).get("_id")
                ids.append(got if got is not None and not isinstance(got, dict) else None)
            note(event.command[event.command_name], ids)
        except Exception:  # pragma: no cover
            log.exception("could not note a dictionary write")

    def succeeded(self, event):
        pass

    def failed(self, event):
        pass


def note(collection: str, ids: list) -> None:
    """Record changed rows; None means a change whose row is not known."""
    with open(_journal(), "ab") as f:
        for i in ids:
            f.write((f"{time.time():.3f}\t{collection}\t" + ("*" if i is None else f"{type(i).__name__}:{i}") + "\n").encode())


class EntryRows:
    def __init__(self, get_db, ttl: float = TTL, pause: float = PAUSE, sleep=time.sleep):
        self._get_db, self._ttl, self._pause, self._sleep = get_db, ttl, pause, sleep
        self._rows: dict[tuple[str, str], dict] = {}
        self._at = 0.0
        self._offset = 0
        self._lock = threading.RLock()
        self._refreshing = False

    # -- reading everything --------------------------------------------------
    def _read_all(self) -> dict:
        db, out = self._get_db(), {}
        for name in COLLECTIONS:
            last = None
            while True:
                q = {} if last is None else {"_id": {"$gt": last}}
                page = retry_throttled(lambda q=q, name=name: list(db[name].find(q, PROJECTION).sort("_id", 1).limit(PAGE)))
                for r in page:
                    out[(name, str(r["_id"]))] = {**r, "_collection": name}
                if len(page) < PAGE:
                    break
                last = page[-1]["_id"]
                self._sleep(self._pause)
        return out

    def _load(self) -> None:
        snap = _dir() / "rows.pickle"
        with open(_dir() / "load.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                with open(snap, "rb") as f:
                    at, offset, rows = pickle.load(f)
                if time.time() - at > self._ttl or at <= self._at or offset > self._size():
                    raise ValueError("old copy")
            except (OSError, ValueError, EOFError, pickle.UnpicklingError):
                at, offset = time.time(), self._size()
                rows = self._read_all()
                tmp = snap.with_suffix(".tmp")
                with open(tmp, "wb") as f:
                    pickle.dump((at, offset, rows), f, protocol=pickle.HIGHEST_PROTOCOL)
                os.replace(tmp, snap)
        with self._lock:
            self._rows, self._at, self._offset = rows, at, offset

    @staticmethod
    def _size() -> int:
        try:
            return _journal().stat().st_size
        except FileNotFoundError:
            return 0

    def _refresh_in_background(self) -> None:
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def run():
            try:
                self._load()
            except Exception as e:
                log.warning("dictionary rows not refreshed, keeping the old copy: %s", e)
                with self._lock:
                    self._at = time.time() - self._ttl + 300  # try again in five minutes
            finally:
                self._refreshing = False

        threading.Thread(target=run, daemon=True, name="entry-rows").start()

    # -- changed rows --------------------------------------------------------
    def _apply_changes(self) -> None:
        size = self._size()
        if size <= self._offset:
            return
        with open(_journal(), "rb") as f:
            f.seek(self._offset)
            lines = f.read(size - self._offset).decode().splitlines()
        wanted: dict[str, set[str]] = {}
        for line in lines:
            _, name, ident = line.split("\t", 2)
            if ident == "*":
                self._refresh_in_background()
            else:
                wanted.setdefault(name, set()).add(ident)
        from bson import ObjectId

        db = self._get_db()
        for name, idents in wanted.items():
            ids = [ObjectId(v) if kind == "ObjectId" else v for kind, v in (i.split(":", 1) for i in sorted(idents))]
            got = {}
            for start in range(0, len(ids), 100):
                part = ids[start : start + 100]
                for r in retry_throttled(lambda part=part, name=name: list(db[name].find({"_id": {"$in": part}}, PROJECTION))):
                    got[str(r["_id"])] = {**r, "_collection": name}
            for i in ids:
                if str(i) in got:
                    self._rows[(name, str(i))] = got[str(i)]
                else:
                    self._rows.pop((name, str(i)), None)
        self._offset = size

    def rows(self) -> list[dict]:
        """Every row. The first call in a worker may wait for the read."""
        if not self._at:
            with self._lock:
                if not self._at:
                    self._load()
        elif time.time() - self._at > self._ttl:
            self._refresh_in_background()
        with self._lock:
            try:
                self._apply_changes()
            except Exception as e:  # an edit may show late; the page still works
                log.warning("changed dictionary rows not read: %s", e)
            return list(self._rows.values())

    def stamp(self) -> tuple:
        """Changes whenever the rows do, so work built from them can be reused."""
        return self._at, self._offset

    def ready(self) -> bool:
        return bool(self._at)

    def warm(self) -> None:
        """Start the read before anyone opens the page."""
        if not self._at:
            self._refresh_in_background()


monitoring.register(WriteListener())
