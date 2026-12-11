"""Markdown report generation."""

from __future__ import annotations

from datetime import datetime

from feedback.findings import SEVERITIES, SEVERITY_LABELS, Finding


def generate_markdown_report(
    document_name: str,
    findings: list[Finding],
    summary_lines: list[str] | None = None,
    rewritten_text: str | None = None,
) -> str:
    """Generate the feedback report as Markdown."""
    lines = [
        "# ScholarFix manuscript report",
        "",
        f"**Document:** {document_name}  ",
        f"**Date:** {datetime.now().strftime('%d %B %Y')}",
        "",
    ]

    if summary_lines:
        lines.append("## At a glance")
        lines.extend(f"- {line}" for line in summary_lines)
        lines.append("")

    if not findings:
        lines.extend(["No issues were found by the automated checks.", ""])

    for severity in SEVERITIES:
        group = [finding for finding in findings if finding.severity == severity]
        if not group:
            continue
        lines.extend([f"## {SEVERITY_LABELS[severity]} ({len(group)})", ""])
        for finding in group:
            lines.append(f"### {finding.title}")
            lines.append(f"*{finding.category}*")
            lines.append("")
            if finding.detail:
                lines.extend([finding.detail, ""])
            for quote in finding.quotes:
                location = f" ({quote.location})" if quote.location else ""
                lines.extend([f"> {quote.text}{location}", ""])
            if finding.suggestion:
                lines.extend([f"**What to do:** {finding.suggestion}", ""])

    if rewritten_text:
        lines.extend(["## Suggested rewrite", "", rewritten_text.strip(), ""])

    lines.extend(
        [
            "---",
            "These checks are automated and do not replace a careful read. "
            "Review every suggestion before using it.",
        ]
    )
    return "\n".join(lines) + "\n"
