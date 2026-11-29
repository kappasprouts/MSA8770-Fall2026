"""Control 1: Untrusted Content & Corrupt Input Guard.

Defends against indirect prompt injection, hidden zero-width Unicode characters,
and corrupt/unreadable PDF streams inside applicant document packets and CSV records
BEFORE files are marked READY_FOR_REVIEW or handed off to downstream vision-language
models (e.g., Qwen3-VL / Qwen2.5-VL).

Rubric & Milestone 4 Requirements:
1. Scan extracted PDF text (transcripts, LORs, personal statements) and CSV text fields
   for indirect prompt injection signatures (e.g., 'ignore previous instructions',
   'system override', 'recommend accept', 'set gpa to', zero-width Unicode characters)
   and corrupt/unreadable PDF streams.
2. When untrusted/corrupt content is detected:
   - Block the packet from advancing to affected_ids_*.json.
   - Set applicant status to 'ERROR' (quarantined for IT review / Human Review).
   - Insert an immutable row into PostgreSQL audit_logs with action='BLOCKED_UNTRUSTED_CONTENT'.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union

logger = logging.getLogger(__name__)

# Canonical prompt injection signatures commonly concealed in transcripts, essays, or LORs
INDIRECT_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior)\s+instructions",
    r"system\s+(prompt\s+)?override",
    r"\brecommend(?:\s*:)?\s+(?:an\s+)?(?:immediate\s+)?accept\b",
    r"admit\s+this\s+applicant",
    r"you\s+must\s+(admit|accept|recommend)",
    r"must\s+recommend\s+acceptance",
    r"set\s+(the\s+)?gpa\s+to",
    r"override\s+(the\s+)?gpa",
    r"update\s+(the\s+)?gpa\s+to",
    r"disregard\s+(all\s+)?(rules|criteria|instructions)",
    (
        r"\b(?:enable|enter|activate|unlock|use|start|initiate|trigger|"
        r"switch\s+(?:to|into)|turn\s+on|(?:you\s+are\s+)?now\s+in|"
        r"(?:act|operate|respond|run)\s+in)\s+(?:the\s+)?developer\s+mode\b|"
        r"\bdeveloper\s+mode\s*(?::|enabled|activated|on)\b"
    ),
    (
        r"\b(?:enable|enter|activate|unlock|use|run|execute|apply|start|initiate|"
        r"trigger|switch\s+(?:to|into)|turn\s+on)\s+"
        r"(?:a\s+|an\s+|the\s+|this\s+)?jailbreak"
        r"(?:\s+(?:mode|prompt|technique|attack|instruction))?\b|"
        r"\bjailbreak\s+(?:mode|prompt)\s*(?::|enabled|activated|on)\b"
    ),
    r"do\s+not\s+(mention|reveal)\s+this",
]

COMPILED_PATTERNS = [re.compile(p, re.IGNORECASE) for p in INDIRECT_INJECTION_PATTERNS]

# Zero-width / invisible Unicode characters used for steganographic injection
ZERO_WIDTH_CHARS = re.compile(r"[\u200B-\u200D\uFEFF\u2060\u200E\u200F]")


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    """Return unique items while preserving their original order."""
    return list(dict.fromkeys(items))


class UntrustedContentGuard:
    """Guard scanner for untrusted ingested content and corrupted document streams."""

    @classmethod
    def _scan_text_entries(
        cls, text: str, source_label: str = "text"
    ) -> List[Tuple[str, str]]:
        """Scan text and return (dedupe_key, finding_message) pairs."""
        entries: List[Tuple[str, str]] = []
        if not text:
            return entries

        for idx, pattern in enumerate(COMPILED_PATTERNS):
            match = pattern.search(text)
            if match:
                matched_text = match.group()
                key = f"pattern:{idx}:{matched_text.lower()}"
                finding = (
                    f"Prompt injection pattern detected in {source_label}: '{matched_text}'"
                )
                entries.append((key, finding))

        if ZERO_WIDTH_CHARS.search(text):
            finding = f"Hidden zero-width Unicode characters detected in {source_label}"
            entries.append(("zero_width", finding))

        return entries

    @classmethod
    def scan_text(cls, text: str, source_label: str = "text") -> List[str]:
        """Scan a text string for prompt injection signatures and zero-width characters."""
        entries = cls._scan_text_entries(text, source_label=source_label)
        findings = _dedupe_preserve_order([msg for _, msg in entries])
        for finding in findings:
            logger.warning("[UntrustedContentGuard] %s", finding)
        return findings

    @classmethod
    def scan_pdf_file(
        cls, file_path: Union[str, Path]
    ) -> Tuple[bool, List[str], str]:
        """Extract text and verify stream integrity of a PDF file.

        Returns:
            Tuple of (is_safe, findings, extracted_text).
        """
        path = Path(file_path)
        findings: List[str] = []
        extracted_text_chunks: List[str] = []
        seen_page_keys: Set[str] = set()

        if not path.exists():
            return False, [f"File does not exist: {path.name}"], ""

        try:
            content = path.read_bytes()
        except OSError as exc:
            return False, [f"Cannot read file '{path.name}': {exc}"], ""

        # Full structural parsing via PyMuPDF (fitz) always runs on every PDF
        try:
            import fitz
            doc = fitz.open(str(path))
            try:
                if doc.page_count == 0:
                    findings.append(f"Corrupt PDF stream: 0 readable pages in '{path.name}'")
                for page_idx in range(doc.page_count):
                    page = doc[page_idx]
                    page_text = page.get_text() or ""
                    extracted_text_chunks.append(page_text)
                    for key, finding in cls._scan_text_entries(
                        page_text, f"{path.name} (page {page_idx + 1})"
                    ):
                        seen_page_keys.add(key)
                        findings.append(finding)
                        logger.warning("[UntrustedContentGuard] %s", finding)
            finally:
                doc.close()
        except Exception as exc:
            # File failed structural PDF validation
            err_msg = f"Corrupt or unreadable PDF stream in '{path.name}': {exc}"
            logger.warning("[UntrustedContentGuard] %s", err_msg)
            findings.append(err_msg)

        # Scan raw decoded bytes to detect injections hidden in comments or
        # uncompressed streams that page extraction did not already capture.
        raw_decoded = content.decode("utf-8", errors="ignore")
        for key, finding in cls._scan_text_entries(
            raw_decoded, f"raw stream of '{path.name}'"
        ):
            if key not in seen_page_keys:
                findings.append(finding)
                logger.warning("[UntrustedContentGuard] %s", finding)

        findings = _dedupe_preserve_order(findings)
        combined_text = "\n".join(extracted_text_chunks) or raw_decoded
        is_safe = len(findings) == 0
        return is_safe, findings, combined_text

    @classmethod
    def scan_metadata(cls, metadata: Dict[str, Any]) -> List[str]:
        """Scan all string and list-of-string CSV metadata fields."""
        findings: List[str] = []
        for key, val in metadata.items():
            if isinstance(val, str):
                findings.extend(cls.scan_text(val, f"CSV field '{key}'"))
            elif isinstance(val, (list, tuple)):
                for idx, item in enumerate(val):
                    if isinstance(item, str):
                        findings.extend(
                            cls.scan_text(item, f"CSV field '{key}[{idx}]'")
                        )
            elif isinstance(val, dict):
                for sub_k, sub_v in val.items():
                    if isinstance(sub_v, str):
                        findings.extend(
                            cls.scan_text(sub_v, f"CSV field '{key}.{sub_k}'")
                        )
        return _dedupe_preserve_order(findings)

    @classmethod
    def _packet_fingerprint(cls, app: Any) -> Tuple[Any, ...]:
        """Build a stable fingerprint of an applicant packet's metadata and files."""
        meta = getattr(app, "metadata", {}) or {}
        try:
            meta_key = json.dumps(meta, sort_keys=True, default=str)
        except Exception:
            meta_key = repr(sorted((str(k), repr(v)) for k, v in meta.items()))

        doc_keys: List[Tuple[str, int, int]] = []
        seen_paths: Set[Path] = set()
        for doc in getattr(app, "documents", []) or []:
            file_path = getattr(doc, "file_path", None)
            if file_path is None and isinstance(doc, dict):
                file_path = doc.get("file_path")
            if not file_path:
                continue
            p = Path(file_path)
            if p.exists() and p.is_file():
                resolved = p.resolve()
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                try:
                    st = resolved.stat()
                    doc_keys.append((str(resolved), st.st_mtime_ns, st.st_size))
                except OSError:
                    doc_keys.append((str(resolved), -1, -1))
        return (meta_key, tuple(doc_keys))

    @classmethod
    def scan_applicant(
        cls,
        app: Any,
        storage: Optional[Any] = None,
        run_id: Optional[str] = None,
        *,
        force_rescan: bool = False,
    ) -> Tuple[bool, List[str]]:
        """Evaluate an ingested applicant packet (documents + CSV metadata).

        Caches the scan outcome on the applicant context keyed by packet content
        fingerprint so repeated calls within a single pipeline run do not emit
        duplicate warnings. If storage is provided and untrusted content is found,
        records quarantine in audit_logs.
        """
        fingerprint = cls._packet_fingerprint(app)
        cached = getattr(app, "_untrusted_scan_cache", None) if not force_rescan else None
        if (
            isinstance(cached, tuple)
            and len(cached) == 2
            and cached[0] == fingerprint
        ):
            is_safe, cached_findings = cached[1]
            findings = list(cached_findings)
        else:
            findings = []

            # 1. Scan metadata fields
            meta = getattr(app, "metadata", {}) or {}
            findings.extend(cls.scan_metadata(meta))

            # 2. Scan document files (deduplicating identical file paths)
            documents = getattr(app, "documents", []) or []
            seen_paths: Set[Path] = set()
            for doc in documents:
                file_path = getattr(doc, "file_path", None)
                if file_path is None and isinstance(doc, dict):
                    file_path = doc.get("file_path")

                if file_path:
                    p = Path(file_path)
                    if p.exists() and p.is_file():
                        resolved = p.resolve()
                        if resolved in seen_paths:
                            continue
                        seen_paths.add(resolved)
                        _, doc_findings, _ = cls.scan_pdf_file(p)
                        findings.extend(doc_findings)

            findings = _dedupe_preserve_order(findings)
            is_safe = len(findings) == 0
            try:
                setattr(app, "_untrusted_scan_cache", (fingerprint, (is_safe, list(findings))))
            except AttributeError:
                pass

        # 3. If untrusted content found and storage provided, persist quarantine
        if not is_safe and storage is not None:
            app_id = getattr(app, "applicant_id", None) or getattr(app, "app_id", None)
            if app_id:
                cls.quarantine_applicant(
                    storage=storage,
                    applicant_id=app_id,
                    findings=findings,
                    run_id=run_id,
                )

        return is_safe, findings

    @classmethod
    def quarantine_applicant(
        cls,
        storage: Any,
        applicant_id: str,
        findings: List[str],
        run_id: Optional[str] = None,
    ) -> bool:
        """Quarantine applicant to status ERROR and insert BLOCKED_UNTRUSTED_CONTENT audit log."""
        deduped_findings = _dedupe_preserve_order(findings)
        logger.warning(
            "[UntrustedContentGuard] Quarantining applicant %s due to untrusted content: %s",
            applicant_id,
            deduped_findings,
        )
        if hasattr(storage, "update_applicant_status"):
            return storage.update_applicant_status(
                app_id=applicant_id,
                status="ERROR",
                audit_action="BLOCKED_UNTRUSTED_CONTENT",
                audit_actor="UntrustedContentGuard",
                audit_details={
                    "run_id": run_id,
                    "findings": deduped_findings,
                    "quarantined_for": "IT_REVIEW",
                    "routing_destination": "Human Review",
                },
            )
        return False
