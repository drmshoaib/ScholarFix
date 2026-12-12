"""Consistency of spelling variants.

Journals accept British or American spelling, and -ise or -ize, but expect one
choice throughout. This check counts a fixed list of variant pairs in the body
of the manuscript (not the reference list, where cited titles keep their own
spelling) and reports a pair only when both forms occur. Only lower-case words
are counted, so names such as "World Health Organization" or "Center for
Ocean Studies" are left alone. Findings are suggestions (low severity).
"""

from __future__ import annotations

import re
from collections import Counter

from feedback.findings import Finding, Quote

CATEGORY = "Consistency"

# Verbs whose -ise and -ize forms are both standard; "analyse" is handled separately
# because Oxford spelling pairs -ize with -yse.
_IZE_STEMS = (
    "organ", "optim", "minim", "maxim", "normal", "character", "general", "parameter",
    "parametr", "regular", "recogn", "summar", "util", "visual", "standard", "real",
    "special", "stabil", "synthes", "hypothes", "categor", "priorit", "linear", "discret",
    "random", "initial", "local", "polar", "critic", "final", "modern", "harmon", "mobil",
    "central", "custom", "digit", "quant", "vector", "token", "symmetr", "homogen",
    "emphas", "memor", "capital", "neutral", "industrial", "global", "personal", "rational",
    "conceptual", "contextual", "operational", "individual", "international", "author",
    "civil", "familiar", "steril", "theor", "trivial", "ion", "magnet", "oxid", "spatial",
    "temporal", "vapor", "vapour", "equal", "factor", "formal", "legal", "minor", "patron",
    "penal", "sanit", "satir", "scrutin", "social", "subsid", "symbol", "sympath",
    "terror", "victim", "western", "fertil", "hospital", "immun", "metabol", "colon",
)  # fmt: skip
_IZE_RE = re.compile(
    r"\b(" + "|".join(_IZE_STEMS) + r")i([sz])(e|es|ed|ing|ation|ations|er|ers|able)\b"
)
_YSE_RE = re.compile(r"\b(analy|paraly|cataly|hydroly|electroly|dialy)([sz])(e|ed|ing|er|ers)\b")
_YZES_RE = re.compile(r"\b(analy|paraly|cataly|hydroly|electroly|dialy)zes\b")

# British form -> American form, for words whose two spellings mean the same.
_BRITISH_AMERICAN = {
    "colour": "color", "colours": "colors", "coloured": "colored", "colouring": "coloring",
    "behaviour": "behavior", "behaviours": "behaviors", "behavioural": "behavioral",
    "favour": "favor", "favourable": "favorable", "favoured": "favored",
    "neighbour": "neighbor", "neighbours": "neighbors", "neighbouring": "neighboring",
    "neighbourhood": "neighborhood", "labour": "labor", "honour": "honor",
    "flavour": "flavor", "humour": "humor", "tumour": "tumor", "tumours": "tumors",
    "odour": "odor", "vigour": "vigor", "rigour": "rigor",
    "modelling": "modeling", "modelled": "modeled", "modeller": "modeler",
    "labelled": "labeled", "labelling": "labeling", "travelled": "traveled",
    "travelling": "traveling", "signalling": "signaling", "signalled": "signaled",
    "cancelled": "canceled", "fuelled": "fueled", "levelled": "leveled",
    "tunnelling": "tunneling", "centre": "center", "centres": "centers",
    "centred": "centered", "fibre": "fiber", "fibres": "fibers", "litre": "liter",
    "litres": "liters", "millimetre": "millimeter", "millimetres": "millimeters",
    "centimetre": "centimeter", "centimetres": "centimeters", "kilometre": "kilometer",
    "kilometres": "kilometers", "theatre": "theater", "defence": "defense",
    "offence": "offense", "catalogue": "catalog", "catalogues": "catalogs",
    "oestrogen": "estrogen", "oedema": "edema", "paediatric": "pediatric",
    "anaemia": "anemia", "haemoglobin": "hemoglobin", "haemorrhage": "hemorrhage",
    "leukaemia": "leukemia", "orthopaedic": "orthopedic", "aluminium": "aluminum",
    "ageing": "aging", "sceptical": "skeptical", "manoeuvre": "maneuver",
    "skilful": "skillful", "plough": "plow",
}  # fmt: skip
_AMERICAN_BRITISH = {american: british for british, american in _BRITISH_AMERICAN.items()}
_BRITISH_AMERICAN_RE = re.compile(
    r"\b("
    + "|".join(sorted(set(_BRITISH_AMERICAN) | set(_AMERICAN_BRITISH), key=len, reverse=True))
    + r")\b"
)

# Terms written as one word, two words or with a hyphen.
_COMPOUNDS = {
    "dataset": (r"data[ \-]sets?", r"datasets?"),
    "timestep": (r"time[ \-]steps?", r"timesteps?"),
    "email": (r"e-mails?", r"emails?"),
    "online": (r"on-line", r"online"),
    "website": (r"web[ \-]sites?", r"websites?"),
    "nonlinear": (r"non-linear(?:ity|ities|ly)?", r"nonlinear(?:ity|ities|ly)?"),
    "coordinate": (r"co-ordinat(?:e|es|ed|ion|ing)", r"coordinat(?:e|es|ed|ion|ing)"),
    "cooperation": (r"co-operat(?:e|es|ed|ion|ive|ing)", r"cooperat(?:e|es|ed|ion|ive|ing)"),
    "wavelength": (r"wave[ \-]lengths?", r"wavelengths?"),
    "workflow": (r"work[ \-]flows?", r"workflows?"),
}


def _examples(counter: Counter[str], limit: int = 4) -> str:
    return ", ".join(f"“{word}” ({count})" for word, count in counter.most_common(limit))


def _context(text: str, word: str) -> Quote:
    match = re.search(rf"\b{re.escape(word)}\b", text)
    if not match:
        return Quote(text=word)
    start, end = max(match.start() - 50, 0), min(match.end() + 50, len(text))
    return Quote(text=f"…{' '.join(text[start:end].split())}…")


def spelling_findings(body: str) -> list[Finding]:
    """Findings for spelling variants used inconsistently in ``body``."""
    findings: list[Finding] = []

    ise: Counter[str] = Counter()
    ize: Counter[str] = Counter()
    for match in _IZE_RE.finditer(body):
        (ise if match.group(2) == "s" else ize)[match.group()] += 1
    if ise and ize:
        minority = ise if sum(ise.values()) < sum(ize.values()) else ize
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title="Both -ise and -ize spellings are used",
                detail=f"-ise: {_examples(ise)}. -ize: {_examples(ize)}.",
                quotes=tuple(_context(body, word) for word in list(minority)[:2]),
                suggestion="Choose one spelling, or follow the journal's style guide, and use "
                "it throughout.",
            )
        )

    yse: Counter[str] = Counter()
    yze: Counter[str] = Counter()
    for match in _YSE_RE.finditer(body):
        (yse if match.group(2) == "s" else yze)[match.group()] += 1
    for match in _YZES_RE.finditer(body):
        yze[match.group()] += 1
    if yse and yze:
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title="Both “analyse” and “analyze” spellings are used",
                detail=f"-yse: {_examples(yse)}. -yze: {_examples(yze)}.",
                suggestion="Use one spelling throughout.",
            )
        )

    british: Counter[str] = Counter()
    american: Counter[str] = Counter()
    for match in _BRITISH_AMERICAN_RE.finditer(body):
        word = match.group()
        (british if word in _BRITISH_AMERICAN else american)[word] += 1
    if british and american:
        minority = british if sum(british.values()) < sum(american.values()) else american
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title="Both British and American spellings are used",
                detail=f"British: {_examples(british)}. American: {_examples(american)}.",
                quotes=tuple(_context(body, word) for word in list(minority)[:2]),
                suggestion="Use one variety of English throughout, as the journal asks.",
            )
        )

    mixed = []
    for _term, (split_form, joined_form) in _COMPOUNDS.items():
        split = Counter(match.group() for match in re.finditer(rf"\b{split_form}\b", body))
        joined = Counter(match.group() for match in re.finditer(rf"\b{joined_form}\b", body))
        if split and joined:
            mixed.append(f"{_examples(split, 2)} and {_examples(joined, 2)}")
    if mixed:
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title="The same term is written in different ways",
                detail="; ".join(mixed) + ".",
                suggestion="Pick one form of each term and use it throughout.",
            )
        )
    return findings
