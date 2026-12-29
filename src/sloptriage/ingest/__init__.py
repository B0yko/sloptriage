"""Turn reports from files, e-mail, GitHub and HackerOne JSON into a Report."""

from __future__ import annotations

import json
import sys
from email.errors import MessageError
from pathlib import Path

from sloptriage.ingest.eml import load_eml
from sloptriage.ingest.github import load_event_payload, report_from_issue
from sloptriage.ingest.hackerone import report_from_hackerone
from sloptriage.models import Report

__all__ = [
    "load_report",
    "load_eml",
    "load_event_payload",
    "report_from_issue",
    "report_from_hackerone",
]

MAX_REPORT_BYTES = 5_000_000


class IngestError(ValueError):
    """The input is not a report sloptriage can read."""


def load_report(location: str) -> Report:
    """Load a report from a path or ``-`` (stdin), detecting the format."""
    name = "stdin" if location == "-" else Path(location).name
    try:
        if location == "-":
            data = sys.stdin.buffer.read(MAX_REPORT_BYTES + 1)
        else:
            path = Path(location)
            if not path.is_file():
                raise IngestError(f"{location}: no such file")
            # A stat alone cannot bound the read if the file grows.
            with path.open("rb") as stream:
                data = stream.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        raise IngestError(f"{name}: cannot read report ({exc.strerror})") from exc
    if len(data) > MAX_REPORT_BYTES:
        raise IngestError(f"{name}: larger than {MAX_REPORT_BYTES} bytes")
    data = data.removeprefix(b"\xef\xbb\xbf")
    lower = name.lower()
    stripped = data.lstrip()
    if lower.endswith(".json") or (not lower.endswith(".eml") and stripped.startswith(b"{")):
        try:
            doc = json.loads(data.decode("utf-8"))
            if not isinstance(doc, dict):
                raise IngestError(f"{name}: expected a JSON object")
            if "vulnerability_information" in doc:
                report = report_from_hackerone(doc)
            elif "issue" in doc:
                report = load_event_payload(doc)
            elif "body" in doc and "number" in doc:
                report = report_from_issue(doc, source="github")
            else:
                raise IngestError(
                    f"{name}: JSON is neither a GitHub issue/event nor a HackerOne report"
                )
            # Escaped lone surrogates cannot be written to a UTF-8 verdict.
            for field in (
                report.id,
                report.title,
                report.body_markdown,
                report.created_at,
                report.url,
            ):
                if field is not None:
                    field.encode("utf-8")
            return report
        except IngestError:
            raise
        except (ValueError, RecursionError) as exc:
            raise IngestError(f"{name}: invalid JSON report") from exc
    if lower.endswith(".eml") or stripped[:200].lower().startswith(
        (b"from:", b"received:", b"mime-version:", b"return-path:")
    ):
        try:
            return load_eml(data, name)
        except (MessageError, LookupError, ValueError, RecursionError) as exc:
            raise IngestError(f"{name}: invalid email report") from exc
    text = data.decode("utf-8", "replace")
    title = ""
    for line in text.splitlines():
        if line.strip():
            title = line.strip().lstrip("#").strip()[:200]
            break
    source = "stdin" if location == "-" else "file"
    return Report(source=source, id=name, title=title, body_markdown=text)
