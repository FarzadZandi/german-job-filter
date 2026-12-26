"""Board-specific adapters and URL routing."""

from urllib.parse import urlsplit

from .arbeitsagentur import ArbeitsagenturAdapter
from .base import Adapter
from .careerpage import SCHEME as CAREER_PAGE, CareerPageAdapter
from .company_ats import CompanyATSAdapter
from .imported_csv import ImportedCSVAdapter
from .joblink import SCHEME as JOB_LINK, JobLinkAdapter


ADAPTERS: tuple[type[Adapter], ...] = (ArbeitsagenturAdapter,)


def adapter_for_url(url: str) -> Adapter:
    if url.startswith(CAREER_PAGE):
        return CareerPageAdapter(url)
    if url.startswith(JOB_LINK):
        return JobLinkAdapter(url)
    parts = urlsplit(url)
    if parts.scheme == "company-ats":
        return CompanyATSAdapter(url)
    if parts.scheme == "job-import":
        return ImportedCSVAdapter(url)
    host = (parts.hostname or "").lower()
    for adapter_type in ADAPTERS:
        if any(host == pattern or host.endswith(f".{pattern}") for pattern in adapter_type.host_patterns):
            return adapter_type()
    supported = ", ".join(pattern for adapter in ADAPTERS for pattern in adapter.host_patterns)
    raise ValueError(f"Unsupported job-board host {host or '<missing>'}. Supported: {supported}")


__all__ = ["ADAPTERS", "ArbeitsagenturAdapter", "CareerPageAdapter", "CompanyATSAdapter", "ImportedCSVAdapter", "JobLinkAdapter", "adapter_for_url"]
