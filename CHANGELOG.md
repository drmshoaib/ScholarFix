# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

- Fixed uploads being re-processed on every Streamlit rerun, which discarded the current rewrite.
- The rewrite now uses the selected section and the "AI depth" temperature; API failures are shown as errors.
- Math and citation checks on LaTeX uploads read the raw source, so `\cite` keys and `$...$` are seen.
- PDF exports are built in memory; no temporary files are left behind.

## 0.1.0 - 2026-05-25

- Added professional README, project metadata, license, citation file, and environment template.
- Standardised the canonical Streamlit entry point as `app.py`.
- Added central configuration for paths, model selection, dev mode, and Firebase credentials.
- Moved legacy prototype files into `archive/`.
- Improved helper modules with type hints, docstrings, safer HTML diff rendering, and cleaner reports.
- Added pytest coverage for text metrics, feedback checks, reporting helpers, configuration, and parser/PDF smoke paths.
- Updated `.gitignore` to keep secrets, local virtual environments, uploads, and generated reports out of version control.
