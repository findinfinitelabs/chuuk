"""One store for every page the app reads from wol.jw.org, so a page is asked
of the site once and then kept.

Everything that fetches from wol.jw.org at request time goes through here: the
Watchtower Library search and its English lookups, Article Analysis, the
Translation Game and the Talk Builder's references. ``through`` is the way in:
it answers from the store, and otherwise runs the caller's fetch and keeps the
result. ``get`` and ``put`` are its two halves.

Three things keep the number of requests down:

- One copy per article, however it was linked. An article is known by its
  language and document number and a Bible chapter by its book and chapter, so
  the address a person pasted (with a search highlight, a paragraph anchor or
  another region code) finds the copy the search page stored.
- One request per page at a time. When several threads want the same page at
  once (the English lookups run six at a time and often share an article), the
  first fetches it and the rest wait for that copy.
- A few recently used pages stay in memory, compressed, so reading the same
  article again costs the database nothing.

How long a page is kept depends on what it is:

- an article or a Bible chapter (``/wol/d/``, ``/wol/b/``, ``/wol/bc/``) does
  not change, so it is kept for good;
- a search result or a listing page changes as publications are added, so it
  is kept for a week.

Pages are held compressed in the ``talk_images`` collection, under ids that
begin ``page:``. That collection already holds binary documents read by id,
and the shared-throughput database is at its limit of 25 collections and
refuses a new one. Reads and writes here are by ``_id`` only; the collection's
one other query (a talk's images, by ``talk_id``) is given an index so it does
not have to scan the stored pages.

Until ``configure`` is called (tests, scripts) the store holds nothing and
every ``get`` misses.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import zlib
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

COLLECTION = "talk_images"
LISTING_TTL = timedelta(days=7)
# A page larger than this compressed is not kept (the document limit is 2 MB).
MAX_BYTES = 1_500_000
# A real page is never this short; an empty answer is the site declining.
MIN_CHARS = 500

# Compressed pages kept in memory, most recently used last (about 60 KB each).
MEMORY_PAGES = 64

_get_collection = None
_indexed = False
STATS = {"hits": 0, "misses": 0, "stored": 0, "waited": 0}
_memory: OrderedDict[str, tuple[bytes, datetime]] = OrderedDict()
_memory_lock = threading.Lock()
_flights: dict[str, threading.Lock] = {}
_flights_lock = threading.Lock()

_DOC = re.compile(r"wol\.jw\.org/([a-z-]+)/wol/d/[^/?#]+/[^/?#]+/(\d+)", re.I)
_BIBLE = re.compile(r"wol\.jw\.org/([a-z-]+)/wol/b/[^/?#]+/[^/?#]+/([^/?#]+)/(\d+)/(\d+)", re.I)


def configure(get_collection) -> None:
    """``get_collection()`` returns the collection to keep pages in, or None."""
    global _get_collection, _indexed
    _get_collection = get_collection
    _indexed = False
    with _memory_lock:
        _memory.clear()


def canonical(url: str) -> str:
    """What a page is, apart from how it was linked.

    An article is its language and document number: the region code in the
    path, a ``?q=`` search highlight and a ``#h=`` anchor all lead to the same
    text. A Bible chapter is its language, edition, book and chapter. Anything
    else (a search, a listing) is its address without the anchor.
    """
    url = (url or "").strip()
    m = _DOC.search(url)
    if m:
        return f"doc:{m.group(1).lower()}:{m.group(2)}"
    m = _BIBLE.search(url)
    if m:
        return f"bible:{m.group(1).lower()}:{m.group(2).lower()}:{m.group(3)}:{m.group(4)}"
    plain = url.split("#", 1)[0]
    return re.sub(r"^https?://(www\.)?", "https://", plain, flags=re.I)


def page_key(url: str) -> str:
    """The stored page's id: one per page, however it was linked."""
    return "page:" + hashlib.sha1(canonical(url).encode("utf-8")).hexdigest()


def keeps_for_good(url: str) -> bool:
    return any(part in url for part in ("/wol/d/", "/wol/b/", "/wol/bc/"))


def _collection():
    global _indexed
    if _get_collection is None:
        return None
    try:
        col = _get_collection()
    except Exception:
        return None
    if col is not None and not _indexed:
        _indexed = True
        try:
            col.create_index("talk_id")
        except Exception as e:  # the store still works; only a talk's delete is slower
            log.warning("wol page store: could not index talk_id: %s", e)
    return col


def get(url: str, now: datetime | None = None) -> str | None:
    """The stored page, or None when it is not held or has gone stale."""
    col = _collection()
    if col is None:
        return None
    key = page_key(url)
    with _memory_lock:
        held = _memory.get(key)
        if held:
            _memory.move_to_end(key)
    if held:
        packed, at = held
    else:
        try:
            doc = col.find_one({"_id": key})
        except Exception as e:
            log.warning("wol page store: read failed: %s", e)
            return None
        if not doc or not doc.get("gz"):
            STATS["misses"] += 1
            return None
        try:
            packed, at = bytes(doc["gz"]), doc.get("fetched_at")
        except Exception:
            return None
    if not keeps_for_good(url):
        if not isinstance(at, datetime):
            return None
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if (now or datetime.now(timezone.utc)) - at > LISTING_TTL:
            STATS["misses"] += 1
            return None
    try:
        html = zlib.decompress(packed).decode("utf-8")
    except Exception as e:
        log.warning("wol page store: unreadable page %s: %s", url, e)
        return None
    if not held:
        _remember(key, packed, at)
    STATS["hits"] += 1
    return html


def _remember(key: str, packed: bytes, at) -> None:
    with _memory_lock:
        _memory[key] = (packed, at)
        _memory.move_to_end(key)
        while len(_memory) > MEMORY_PAGES:
            _memory.popitem(last=False)


def put(url: str, html: str, now: datetime | None = None) -> bool:
    """Keep a page that was just fetched. Short or oversized pages are not kept."""
    col = _collection()
    if col is None or not html or len(html) < MIN_CHARS:
        return False
    packed = zlib.compress(html.encode("utf-8"), 6)
    if len(packed) > MAX_BYTES:
        return False
    at = now or datetime.now(timezone.utc)
    try:
        from bson.binary import Binary  # noqa: PLC0415

        col.update_one(
            {"_id": page_key(url)},
            {"$set": {"kind": "wol_page", "url": url.split("#", 1)[0], "gz": Binary(packed), "chars": len(html), "fetched_at": at}},
            upsert=True,
        )
    except Exception as e:
        log.warning("wol page store: could not keep %s: %s", url, e)
        return False
    _remember(page_key(url), packed, at)
    STATS["stored"] += 1
    return True


def through(url: str, fetch):
    """The page at ``url``: the stored copy, else ``fetch()``'s answer, which is
    kept when it is a page (a string). ``fetch`` may answer None or raise; the
    store keeps nothing then and passes it on.

    Only one caller at a time fetches a given page. The others wait for it and
    read the copy it stored.
    """
    held = get(url)
    if held is not None:
        return held
    key = page_key(url)
    with _flights_lock:
        flight = _flights.setdefault(key, threading.Lock())
    waited = not flight.acquire(blocking=False)
    if waited:
        flight.acquire()
    try:
        if waited:
            STATS["waited"] += 1
            held = get(url)
            if held is not None:
                return held
        html = fetch()
        if isinstance(html, str):
            put(url, html)
        return html
    finally:
        flight.release()
        with _flights_lock:
            if _flights.get(key) is flight and not flight.locked():
                _flights.pop(key, None)
