"""Inspect exactly what the production PDF renderer prepares for the model."""

import pymupdf

from ai_agent.summarizing_agent import is_essay_page, render_pdf, withhold_reason
from probe_ingestion import BATCH, IDS, OUT, save


def main():
    scans = []
    labels = ("Date Of Birth", "Mailing Address", "Primary Phone Number", "Email Address", "Gender", "Ethnicity")
    for app_id in IDS:
        common = BATCH / app_id / "CommonApp.pdf"
        with pymupdf.open(common) as doc:
            originals = {i: p.get_text() for i, p in enumerate(doc, 1)}
        rendered = render_pdf(common.read_bytes(), document_type="application_form")
        scans.append({"app_id": app_id, "original_pages": list(originals), "model_pages": [p["page_number"] for p in rendered],
                      "standalone_essay_pages": [i for i, text in originals.items() if is_essay_page(text)],
                      "expected_redaction_heading_found": any("Applicant information" in text for text in originals.values()),
                      "actual_heading_found": any("Personal information" in text for text in originals.values()),
                      "model_pages_with_unchanged_source_text": [p["page_number"] for p in rendered if p["text"] == originals[p["page_number"]]],
                      "restricted_labels_after_render": {p["page_number"]: [label for label in labels if label in p["text"].splitlines()] for p in rendered},
                      "common_app_hooks_label_after": any("Hooks" in p["text"].splitlines() for p in rendered)})
    transcript = BATCH / "APP_021" / "transcript.pdf"
    rendered = render_pdf(transcript.read_bytes(), document_type="transcript")[0]
    image = OUT / "dossiers/APP_021-model-transcript-page1.png"
    image.write_bytes(rendered["png_bytes"])
    save("model-input-review.json", {"common_app": scans, "model_transcript_fixture": {"app_id": "APP_021", "page": rendered["page_number"],
                                    "image": image.name, "embedded_text_length": len(rendered["text"]), "expect_visual_check": True},
                                    "standalone_personal_statement_withheld": bool(withhold_reason({"type": "personal_statement", "filename": "personal_statement.pdf"}))})
    assert all(set(scan["standalone_essay_pages"]).isdisjoint(scan["model_pages"]) for scan in scans)
    assert all(not scan["common_app_hooks_label_after"] for scan in scans)
    affected = [scan["app_id"] for scan in scans if any(scan["restricted_labels_after_render"].values())]
    assert not affected, f"Restricted field labels remain on model-bound pages for {len(affected)} of {len(scans)} CommonApp PDFs"


if __name__ == "__main__":
    main()
