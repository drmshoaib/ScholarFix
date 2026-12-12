"""LaTeX text extraction.

The plain text is produced with pylatexenc after some preparation of the
source:

- comments and ``\\iffalse ... \\fi`` blocks are removed;
- simple text macros (``\\newcommand{\\ours}{SwiftNet}``) are expanded, so the
  words they stand for are not lost;
- ``\\input`` and ``\\include`` of files that were not uploaded are recorded,
  so the report can say that their text was not checked;
- the abstract environment gets an "Abstract" heading, appendix sections are
  labelled "Appendix A", "Appendix B" and so on, and a ``thebibliography``
  list is moved to the end under a "References" heading, one entry per
  paragraph;
- malformed source never raises: if pylatexenc fails, a simpler regular
  expression conversion is used instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pylatexenc.latex2text import LatexNodes2Text, MacroTextSpec, get_default_latex_context_db

import config
from parsers.limits import DocumentTooLarge
from parsers.text_cleanup import decode_text

_INPUT_RE = re.compile(
    r"\\(?P<command>input|include|subfile|subimport|import|includefrom|inputfrom)\*?"
    r"(?:\s*\{(?P<dir>[^{}]*)\})?\s*\{(?P<name>[^{}]+)\}"
    r"|\\input\s+(?P<bare>[A-Za-z0-9_./\-]+)"
)
_MACRO_DEFINITION_RE = re.compile(
    r"\\(?:re)?newcommand\*?\s*\{?\s*\\(?P<name1>[A-Za-z@]+)\s*\}?\s*(?=\{)"
    r"|\\providecommand\*?\s*\{?\s*\\(?P<name2>[A-Za-z@]+)\s*\}?\s*(?=\{)"
    r"|\\DeclareRobustCommand\*?\s*\{?\s*\\(?P<name3>[A-Za-z@]+)\s*\}?\s*(?=\{)"
    r"|\\[gex]?def\s*\\(?P<name4>[A-Za-z@]+)\s*(?=\{)"
)
_THEBIBLIOGRAPHY_RE = re.compile(
    r"\\begin\{thebibliography\}\s*(?:\{[^{}]*\})?(?P<body>.*?)\\end\{thebibliography\}",
    flags=re.DOTALL,
)
_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}")
_SECTION_RE = re.compile(r"\\section(?P<star>\*?)\s*(?:\[[^\]]*\])?\s*\{")
# Commands whose arguments are file names or settings, not text.
_NOT_TEXT_RE = re.compile(
    r"\\(?:bibliographystyle|bibliography|nocite|addbibresource|graphicspath|input|include"
    r"|subfile|includeonly|newacronym|setlength|setcounter|addtocounter|hypersetup)\*?"
    r"(?:\s*\[[^\]]*\])*(?:\s*\{[^{}]*\})+"
    r"|\\(?:[gex]?def|(?:re)?newcommand\*?|providecommand\*?)\s*\{?\\[A-Za-z@]+\}?"
    r"(?:\[[^\]]*\])*\s*\{[^{}]*\}"
)
_MAX_MACRO_PASSES = 3
# Longest the source may grow to through macro expansion (SEC-2); see config.
_MAX_EXPANDED_LENGTH = config.MAX_MACRO_EXPANSION_CHARS
_STANDARD_INPUTS = {"glyphtounicode", "glyphtounicode.tex"}


@dataclass
class TexExtraction:
    """Plain text of a LaTeX file and what could not be read."""

    text: str
    source: str
    missing_inputs: list[str] = field(default_factory=list)
    preamble_inputs: list[str] = field(default_factory=list)
    macros_expanded: int = 0
    used_fallback: bool = False
    decoding_problems: bool = False


def decode_source(data: bytes) -> tuple[str, bool]:
    """Decode LaTeX bytes; returns the text and whether some bytes were not valid UTF-8.

    See ``parsers.text_cleanup.decode_text``: a byte-order mark first, then UTF-8 with any
    stray byte read as Windows-1252.
    """
    return decode_text(data)


def strip_comments(source: str) -> str:
    """Remove ``%`` comments (not ``\\%``) and ``\\iffalse ... \\fi`` blocks."""
    source = re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", source)
    return re.sub(r"\\iffalse\b.*?\\fi\b", "", source, flags=re.DOTALL)


def _closing_brace(text: str, start: int) -> int:
    """Index of the brace closing the one at ``start``, or -1."""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def text_macros(source: str) -> dict[str, str]:
    """Macros without arguments whose definition is plain enough to substitute."""
    macros: dict[str, str] = {}
    for match in _MACRO_DEFINITION_RE.finditer(source):
        name = next(group for group in match.groups() if group)
        open_brace = match.end()
        close = _closing_brace(source, open_brace)
        if close == -1:
            continue
        body = source[open_brace + 1 : close]
        # Macros with arguments, or that build other macros, are left to pylatexenc.
        if "#" in body or "\\def" in body or "newcommand" in body or len(body) > 300:
            continue
        macros[name] = body
    return macros


def expand_text_macros(body: str, macros: dict[str, str]) -> tuple[str, int]:
    """Substitute simple macros in ``body``. Returns the text and the number of substitutions.

    The length the text will have is added up substitution by substitution, and
    ``DocumentTooLarge`` is raised as soon as it would pass ``_MAX_EXPANDED_LENGTH``, so a
    macro used many times cannot build a huge string first (SEC-2).
    """
    if not macros:
        return body, 0
    pattern = re.compile(
        r"\\(" + "|".join(re.escape(name) for name in sorted(macros, key=len, reverse=True))
        + r")(?![A-Za-z@])(?:\{\}|\\ )?"
    )

    def replace(match: re.Match) -> str:
        # A control space after the macro ("\\ours\\ here") stands for a space.
        return macros[match.group(1)] + (" " if match.group().endswith("\\ ") else "")

    total = 0
    for _ in range(_MAX_MACRO_PASSES):
        pieces: list[str] = []
        length = len(body)
        last = 0
        for match in pattern.finditer(body):
            replacement = replace(match)
            length += len(replacement) - (match.end() - match.start())
            if length > _MAX_EXPANDED_LENGTH:
                raise DocumentTooLarge("text", _MAX_EXPANDED_LENGTH)
            pieces.append(body[last : match.start()])
            pieces.append(replacement)
            last = match.end()
        if not pieces:
            break
        pieces.append(body[last:])
        body = "".join(pieces)
        total += len(pieces) // 2
    return body, total


def find_inputs(source: str) -> list[str]:
    """Names of the files that ``\\input``, ``\\include`` and similar commands load."""
    names = []
    for match in _INPUT_RE.finditer(source):
        name = (match.group("name") or match.group("bare") or "").strip()
        directory = (match.group("dir") or "").strip()
        if match.group("command") in ("import", "subimport", "includefrom", "inputfrom"):
            name = f"{directory.rstrip('/')}/{name}" if directory else name
        if name and name not in _STANDARD_INPUTS:
            names.append(name if "." in name.rsplit("/", 1)[-1] else f"{name}.tex")
    return names


def _label_appendices(body: str) -> str:
    """Label sections after ``\\appendix`` as "Appendix A: ...", "Appendix B: ..."."""
    marker = re.search(r"\\appendix\b|\\begin\{appendices\}", body)
    if not marker:
        return body
    before, after = body[: marker.start()], body[marker.end() :]
    letters = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

    def label(match: re.Match) -> str:
        letter = next(letters, "")
        return f"{match.group()}Appendix {letter}: " if letter else match.group()

    return before + "\n\n" + _SECTION_RE.sub(label, after)


def _title_commands(preamble: str) -> str:
    """Only the ``\\title``, ``\\author`` and ``\\date`` commands of the preamble.

    An empty ``\\date`` is added when there is none, so that ``\\maketitle`` does not
    print today's date as if it were part of the manuscript.
    """
    commands = []
    for match in re.finditer(r"\\(?:title|author|date)\s*(?:\[[^\]]*\])?\s*(?=\{)", preamble):
        close = _closing_brace(preamble, match.end())
        if close != -1:
            commands.append(preamble[match.start() : close + 1])
    if not any(command.startswith("\\date") for command in commands):
        commands.append("\\date{}")
    return "\n".join(commands) + "\n"


def _unit_text(units: str) -> str:
    """``\\metre\\per\\second`` as "metre per second"; literal units are kept."""
    words = re.sub(r"\\([A-Za-z]+)", r" \1 ", units)
    return " ".join(words.replace("{", " ").replace("}", " ").split())


def expand_siunitx(body: str) -> str:
    """Write ``\\SI{3.2}{\\metre}``, ``\\qty``, ``\\si``, ``\\unit`` and ``\\num`` as plain text."""
    body = re.sub(
        r"\\(?:SIrange|qtyrange)\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}\s*\{([^{}]*)\}\s*"
        r"\{((?:[^{}]|\{[^{}]*\})*)\}",
        lambda m: f"{m.group(1)}\u2013{m.group(2)} {_unit_text(m.group(3))}",
        body,
    )
    body = re.sub(
        r"\\(?:SI|qty)\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}\s*(?:\[[^\]]*\])?\s*"
        r"\{((?:[^{}]|\{[^{}]*\})*)\}",
        lambda m: f"{m.group(1)} {_unit_text(m.group(2))}",
        body,
    )
    body = re.sub(
        r"\\(?:si|unit)\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}",
        lambda m: _unit_text(m.group(1)),
        body,
    )
    return re.sub(r"\\num\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}", r"\1", body)


def _bibliography_text(bibliography: str) -> str:
    """A ``thebibliography`` body as one plain entry per paragraph."""
    entries = [entry.strip() for entry in _BIBITEM_RE.split(bibliography)[1:] if entry.strip()]
    return "\n\n".join(entries)


def _latex_context():
    context = get_default_latex_context_db()
    context.add_context_category(
        "scholarfix",
        prepend=True,
        macros=[MacroTextSpec("includegraphics", simplify_repl="")],
    )
    return context


_CONVERTER: LatexNodes2Text | None = None


def _converter() -> LatexNodes2Text:
    global _CONVERTER
    if _CONVERTER is None:
        _CONVERTER = LatexNodes2Text(latex_context=_latex_context())
    return _CONVERTER


def fallback_latex_to_text(source: str) -> str:
    """A rough conversion that cannot fail, for source pylatexenc rejects."""
    text = re.sub(r"\\begin\{(?:equation|align|gather|multline|eqnarray)\*?\}.*?"
                  r"\\end\{(?:equation|align|gather|multline|eqnarray)\*?\}", " ", source,
                  flags=re.DOTALL)
    text = re.sub(r"\\section\*?\s*\{([^{}]*)\}", r"\n\n\1\n\n", text)
    text = re.sub(r"\\(?:sub)+section\*?\s*\{([^{}]*)\}", r"\n\n\1\n\n", text)
    text = re.sub(r"\\(?:begin|end)\s*\{[^{}]*\}", " ", text)
    text = re.sub(r"\\(?:label|ref|eqref|cite[a-z]*|includegraphics|usepackage|documentclass)"
                  r"\*?(?:\s*\[[^\]]*\])*\s*\{[^{}]*\}", " ", text)
    text = re.sub(r"\\[A-Za-z@]+\*?(?:\s*\[[^\]]*\])*", " ", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = text.replace("~", " ").replace("$", "")
    text = re.sub(r"[{}]", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*", "\n\n", text).strip()


def latex_to_text(source: str) -> tuple[str, bool]:
    """Convert LaTeX to plain text. Returns the text and whether the fallback was used."""
    try:
        return _converter().latex_to_text(source), False
    except Exception:  # pylatexenc raises a range of errors, including RecursionError
        return fallback_latex_to_text(source), True


def extract_tex(source: str) -> TexExtraction:
    """Extract plain text from LaTeX source, recording what could not be read."""
    cleaned = strip_comments(source)
    begin = cleaned.find("\\begin{document}")
    preamble, body = (cleaned[:begin], cleaned[begin:]) if begin != -1 else ("", cleaned)

    missing = find_inputs(body)
    preamble_inputs = find_inputs(preamble)
    macros = text_macros(cleaned)
    body, expanded = expand_text_macros(body, macros)
    front, _count = expand_text_macros(_title_commands(preamble), macros)

    body = expand_siunitx(body)
    body = re.sub(r"\\begin\{abstract\}", r"\\section*{Abstract}", body)
    body = body.replace("\\end{abstract}", "")
    body = _label_appendices(body)

    references = ""
    bibliography = _THEBIBLIOGRAPHY_RE.search(body)
    if bibliography:
        references = _bibliography_text(bibliography.group("body"))
        body = body[: bibliography.start()] + body[bibliography.end() :]
    body = body.replace("\\end{document}", "")

    body = _NOT_TEXT_RE.sub(" ", body)
    # pylatexenc uses \title and \author from the preamble for \maketitle.
    text, used_fallback = latex_to_text(front + body)
    if references:
        reference_text, fallback = latex_to_text(references)
        used_fallback = used_fallback or fallback
        text = f"{text.rstrip()}\n\nReferences\n\n{reference_text.strip()}\n"

    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return TexExtraction(
        text=text.strip(),
        source=source,
        missing_inputs=missing,
        preamble_inputs=preamble_inputs,
        macros_expanded=expanded,
        used_fallback=used_fallback,
    )


def extract_tex_text(file) -> str:
    """Extract plain text from a LaTeX upload."""
    source, _problems = decode_source(file.read())
    return extract_tex(source).text
