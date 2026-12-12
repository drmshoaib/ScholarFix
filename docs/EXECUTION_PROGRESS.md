# Execution progress

Record of the launch-readiness run, 11 to 12 December 2026. Integration branch `launch/phase1`, base `8d99a82` on `main`. At `e4cdcbf` it holds 70 commits since the base. It was pushed to `origin` on 12 December 2026 with the owner's authorisation, and is not merged into `main`.

Every stage is finished. What remains is owner work, listed in `docs/MANUAL_ACTIONS_REQUIRED.md`. Each workstream ran in its own git worktree and branch, and the lead merged them into `launch/phase1` one at a time, running the full suite after each merge. Hashes come from `git log --oneline 8d99a82..HEAD`.

| Stage | State | Commits (merge in bold) |
| --- | --- | --- |
| Initial audit (`docs/INITIAL_AUDIT.md`) | Done | `48ac764` |
| A. Platform: migrations, purchases, one credit path, webhook, accounts, analytics, admin, hand-over, deployment guide | Done, merged | `ed80a5e`, `e6c7d74`, `9b4d300`; **`60ab734`** |
| B. Manuscripts: two-column PDF, citation styles, integrity checks, retractions, journal checks, linear-time checks | Done, merged | `dca0e09`, `bea2c0c`, `3f3f51e`, `d46d9dd`, `43d1106`, `2ce0027`, `2ffffbd`; **`3f603b6`** |
| C. Rewriting: client limits, injection guard, output checks, Word package, unit economics | Done, merged | `891468e`, `9c20017`, `0e5dca1`, `408e488`; **`73214e0`** |
| D. Experience: clearer report, upload errors, feedback buttons, journey and accessibility tests, mobile navigation | Done, merged | `0e6b91d`, `6f7eae1`; **`02fb6bb`** |
| E. Security, privacy, legal and QA: security and QA tests, privacy notice and terms, security review, QA plan | Done, merged | `97ffb59`, `cf37b33`, `8bd7a38`, `a6a6b9a`, `084d234`, `091663d`, `0be0ba5`; **`ec82306`** |
| Integration wiring: analytics, hand-over, feedback and outage handling in `app.py`; `packages.txt`; test repairs after the merges | Done | `0a50f41`, `598dfcb`, `b45c7df` |
| F. Security fix pass: SEC-3, 4, 6, 7, 8, 10, 11, 12, 15, 16 and the record of each finding | Done | `e2fceb1`, `c964b4b`, `e29b52c`, `2c81009`, `c7e81a3`, `1330314`, `4c13564`, `c52bb84` |
| G. Final integration: SEC-1, 2, 5, 21, non-UTF-8 files, equation markers, extraction notices in the app | Done | `ac8dd49`, `bba4ba7`, `69ba05b`, `ab3c190`, `0d8bf14`, `bba6f13`, `a9699b6`, `4c21a8c` |
| Launch reports, owner checklist, roadmap and independent acceptance review | Done | `daf66ac` |
| Acceptance fixes: ACC-1 to ACC-16 | Done: 15 fixed, 1 partly fixed (ACC-1) | `b974bfc`, `256f3aa`, `cfcc2df`, `bc25fdd`, `5dbe156`; `4a7a8c6`, `899e65b`, `33e911c`, `c80aaa4`, `0069f95`, `e9604e8`, `1121172`, `95724ad`, `93c2b8b`, `f849bf3`, `0f96549`, `9a54e3d`; **`ea72793`** |
| Push and first CI run: apt source returned 403, lint ran before `ruff` was installed | Failed before any test ran; fixed | `4fb90e7` |
| Second CI run: 40 failures with Streamlit 1.68.0 and PyMuPDF 1.28.2, which the code had never run on | Failed; every dependency pinned exactly | `e4cdcbf` |
| Third CI run (48956803480, `e4cdcbf`) | Green: 1004 passed, 1 skipped, lint passing | |
| Documentation brought up to date after the fixes | Done in the working tree, not committed | |

## Results at each end point

| Point | Passed | Skipped | xfailed | Failed |
| --- | --- | --- | --- | --- |
| Base (`8d99a82`) | 113 | 12 | 0 | 0 |
| After the final integration (`4c21a8c`) | 855 | 26 | 0 | 0 |
| After the acceptance fixes (`ea72793`) | 941 | 63 | 0 | 0 |
| Local run at `e4cdcbf` | 942 | 63 | 0 | 0 |
| GitHub Actions at `e4cdcbf` (Ubuntu 24.04, Python 3.12, PostgreSQL 16) | 1,004 | 1 | 0 | 0 |

The 63 local skips are 62 PostgreSQL cases and one LibreOffice round trip. In CI the PostgreSQL cases run against a real server, and only the LibreOffice round trip skips. `docs/TEST_REPORT.md` has the detail.

## Where the notes are

- Workstream and fix-pass notes: `docs/work/` (A, B, C, D, F and G).
- Security findings and their status: `docs/SECURITY_REVIEW.md`.
- Acceptance review, with a "Status" line under each of its sixteen issues: `docs/ACCEPTANCE_REVIEW.md`.
- What the owner must do: `docs/MANUAL_ACTIONS_REQUIRED.md`; the state of every launch item: `docs/COMMERCIAL_LAUNCH_CHECKLIST.md`.

## Still open

- Merge `launch/phase1` into `main` (the owner).
- Fill in the legal placeholders; production refuses to start until they are gone (ACC-2).
- A Stripe test-mode purchase end to end, and the OpenAI quality check on a funded account.
- Optional: run the PostgreSQL cases against the production provider (Neon or Supabase).
- Numbers of different units can still move past each other in a rewrite (ACC-1).
