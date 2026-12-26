"""One store for every page the app reads from wol.jw.org, so a page is asked
of the site once and then kept.

Everything that fetches from wol.jw.org at request time goes through here: the
Watchtower Library search and its English lookups, Article Analysis, the
Translation Game and the Talk Builder's references. ``get`` answers from the
store; ``put`` keeps a page that was just fetched.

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
import zlib
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

COLLECTION = "talk_images"
LISTING_TTL = timedelta(days=7)
# A page larger than this compressed is not kept (the document limit is 2 MB).
MAX_BYTES = 1_500_000
# A real page is never this short; an empty answer is the site declining.
MIN_CHARS = 500

_get_collection = None
_indexed = False
STATS = {"hits": 0, "misses": 0, "stored": 0}


def configure(get_collection) -> None:
    """``get_collection()`` returns the collection to keep pages in, or None."""
    global _get_collection, _indexed
    _get_collection = get_collection
    _indexed = False


def page_key(url: str) -> str:
    """One id per page however it was linked: the part after # only says where
    on the page to scroll."""
    plain = (url or "").split("#", 1)[0].strip()
    return "page:" + hashlib.sha1(plain.encode("utf-8")).hexdigest()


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
    try:
        doc = col.find_one({"_id": page_key(url)})
    except Exception as e:
        log.warning("wol page store: read failed: %s", e)
        return None
    if not doc or not doc.get("gz"):
        STATS["misses"] += 1
        return None
    if not keeps_for_good(url):
        at = doc.get("fetched_at")
        if not isinstance(at, datetime):
            return None
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if (now or datetime.now(timezone.utc)) - at > LISTING_TTL:
            STATS["misses"] += 1
            return None
    try:
        html = zlib.decompress(bytes(doc["gz"])).decode("utf-8")
    except Exception as e:
        log.warning("wol page store: unreadable page %s: %s", url, e)
        return None
    STATS["hits"] += 1
    return html


def put(url: str, html: str, now: datetime | None = None) -> bool:
    """Keep a page that was just fetched. Short or oversized pages are not kept."""
    col = _collection()
    if col is None or not html or len(html) < MIN_CHARS:
        return False
    packed = zlib.compress(html.encode("utf-8"), 6)
    if len(packed) > MAX_BYTES:
        return False
    try:
        from bson.binary import Binary  # noqa: PLC0415

        col.update_one(
            {"_id": page_key(url)},
            {"$set": {"kind": "wol_page", "url": url.split("#", 1)[0], "gz": Binary(packed), "chars": len(html), "fetched_at": now or datetime.now(timezone.utc)}},
            upsert=True,
        )
    except Exception as e:
        log.warning("wol page store: could not keep %s: %s", url, e)
        return False
    STATS["stored"] += 1
    return True
