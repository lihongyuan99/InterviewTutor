"""Validated display metadata for sources actually returned by Magpie."""

from typing import Any, Literal

from pydantic import BaseModel

from app.core.tools import _public_link

SAVED_SEARCH_PROVENANCE = "interview_tutor_search_sources_v1"


class PublicSearchSource(BaseModel):
    title: str
    url: str


class PublicSearchReport(BaseModel):
    provider: Literal["magpie"]
    status: Literal["found", "empty", "failed", "cached"]
    source_count: int
    sources: list[PublicSearchSource] | None = None


def read_search_report(value: Any) -> PublicSearchReport | None:
    if not isinstance(value, dict) or value.get("provider") != "magpie":
        return None
    status, count = value.get("status"), value.get("source_count")
    if status not in ("found", "empty", "failed", "cached") or type(count) is not int:
        return None
    if (status in ("found", "cached") and not 1 <= count <= 12) or (status in ("empty", "failed") and count):
        return None

    raw_sources = value.get("sources")
    sources = None
    if count and isinstance(raw_sources, list) and len(raw_sources) == count:
        # Drop the entire list on a mismatch; numbering must never shift.
        verified = []
        seen = set()
        for source in raw_sources:
            if not isinstance(source, dict):
                break
            url, title = source.get("url"), source.get("title")
            if not isinstance(url, str) or len(url) > 2048 or url in seen or not _public_link(url):
                break
            if not isinstance(title, str):
                break
            seen.add(url)
            verified.append(PublicSearchSource(title=" ".join(title.split())[:140], url=url))
        if len(verified) == count:
            sources = verified

    return PublicSearchReport(provider="magpie", status=status, source_count=count, sources=sources)
