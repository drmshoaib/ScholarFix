"""What leaves the server: Crossref lookups and OpenAI rewrites.

Every network call is replaced by a recorder, so nothing is sent anywhere.
"""

from __future__ import annotations

import threading
import time
import urllib.parse

import pytest

from feedback import reference_checker
from feedback.reference_checker import (
    Reference,
    collect_references,
    references_from_text,
    verify_reference,
    verify_references,
)
from feedback.rewrite import RewriteItem, rewrite_passages

ALLOWED_HOSTS = {"api.crossref.org", "doi.org"}


class FetchRecorder:
    """Stands in for ``http_fetch``: records URLs and answers "not found"."""

    def __init__(self, delay: float = 0.0) -> None:
        self.urls: list[str] = []
        self.delay = delay
        self.active = 0
        self.most_active = 0
        self._lock = threading.Lock()

    def __call__(self, url: str):
        with self._lock:
            self.urls.append(url)
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        time.sleep(self.delay)
        with self._lock:
            self.active -= 1
        return 404, None


def test_doi_lookup_sends_only_the_doi() -> None:
    fetch = FetchRecorder()
    reference = Reference(
        label="[1]",
        text="Smith, J. Confidential draft title. Journal 2020. doi:10.1234/abc.5",
        doi="10.1234/abc.5",
    )

    verify_reference(reference, fetch)

    assert fetch.urls[0] == "https://api.crossref.org/works/10.1234/abc.5"
    assert all("Confidential" not in url for url in fetch.urls)


def test_search_sends_at_most_400_characters_of_one_reference() -> None:
    fetch = FetchRecorder()
    reference = Reference(label="[1]", text="Smith, J. A study of tides. " + "x" * 2_000)

    verify_reference(reference, fetch)

    query = urllib.parse.parse_qs(urllib.parse.urlsplit(fetch.urls[0]).query)
    assert len(query["query.bibliographic"][0]) <= 400


@pytest.mark.parametrize(
    "doi",
    [
        "10.1234/x@evil.example",
        "10.1234/x?url=https://evil.example",
        "10.1234/x#https://evil.example",
        "10.1234/../../../../evil",
        "10.1234/x%2F..%2Fevil",
    ],
)
def test_lookups_stay_on_crossref_and_doi_org(doi: str) -> None:
    fetch = FetchRecorder()

    verify_reference(Reference(label="[1]", text="Smith 2020 tides", doi=doi), fetch)

    for url in fetch.urls:
        parts = urllib.parse.urlsplit(url)
        assert parts.scheme == "https"
        assert parts.hostname in ALLOWED_HOSTS
        assert not parts.query and not parts.fragment


def test_books_theses_and_preprints_are_not_sent() -> None:
    fetch = FetchRecorder()
    for text in (
        "Doe, J. My unpublished thesis. PhD dissertation, 2021.",
        "Doe, J. Work in preparation, 2024.",
        "Doe, J. A preprint. arXiv:2101.00001, 2021.",
    ):
        verify_reference(Reference(label="[1]", text=text), fetch)

    assert fetch.urls == []


@pytest.mark.xfail(
    strict=True,
    reason="SEC-21: the last reference runs to the end of the text, so following text is sent",
)
def test_text_after_the_reference_list_is_not_sent() -> None:
    manuscript = (
        "Body text cites [1] and [2].\n\nReferences\n"
        "[1] Smith, J. A study of tides. Journal of Estuaries 12, 2020.\n"
        "[2] Jones, B. Mixing in estuaries. Ocean Letters 3, 2019.\n\n"
        "Appendix A\n\nParticipant 17 reported symptoms after the second dose.\n"
    )

    references = collect_references(manuscript)

    assert len(references) == 2
    assert all("Participant" not in reference.text for reference in references)


@pytest.mark.xfail(
    strict=True,
    reason="SEC-5: two lookups run at once, above Crossref's public-pool limit of one",
)
def test_lookups_respect_the_public_pool_concurrency_limit(monkeypatch) -> None:
    """Without CROSSREF_MAILTO the requests go to Crossref's public pool: one at a time.

    Crossref's access page (updated 16 October 2025) sets the public pool at one concurrent
    request and the polite pool, with a mailto address, at three.
    """
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    fetch = FetchRecorder(delay=0.05)
    references = [Reference(label=f"[{n}]", text=f"Smith {n} tides 2020") for n in range(6)]

    verify_references(references, fetch)

    assert fetch.most_active <= 1


def test_user_agent_identifies_the_app_and_contact(monkeypatch) -> None:
    sent = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout):
        sent["agent"] = request.get_header("User-agent")
        sent["timeout"] = timeout
        return Response()

    monkeypatch.setenv("CROSSREF_MAILTO", "owner@example.com")
    monkeypatch.setattr(reference_checker.urllib.request, "urlopen", fake_urlopen)

    reference_checker.http_fetch("https://api.crossref.org/works/10.1234/x")

    assert "ScholarFix" in sent["agent"] and "mailto:owner@example.com" in sent["agent"]
    assert 0 < sent["timeout"] <= 30


def test_numbered_reference_list_is_split_into_entries() -> None:
    references = references_from_text(
        "[1] Smith, J. A study of tides. Journal 12, 2020.\n"
        "[2] Jones, B. Mixing in estuaries. Letters 3, 2019.\n"
    )
    assert [reference.label for reference in references] == ["[1]", "[2]"]


def test_rewrite_sends_only_the_chosen_rewritable_passages() -> None:
    prompts: list[str] = []

    class Client:
        """Answers with a faithful rewrite, so no passage is sent again after a rejection."""

        def __init__(self) -> None:
            self.chat = self
            self.completions = self

        def create(self, **kwargs):
            prompt = kwargs["messages"][-1]["content"]
            prompts.append(prompt)
            passage = prompt.split("\n")[1]  # the text between the passage markers
            message = type("M", (), {"content": passage.replace(" today", "")})
            return type("R", (), {"choices": [type("C", (), {"message": message})]})

    passages = [
        ("First passage with enough words to be rewritten by the model today.", True),
        ("\\begin{equation} x = y \\end{equation}", False),
        ("Second passage with enough words to be rewritten by the model today.", True),
    ]
    items = rewrite_passages(passages, client=Client(), max_workers=1)

    assert len(prompts) == 2
    assert all("equation" not in prompt for prompt in prompts)
    assert sum("First passage" in prompt for prompt in prompts) == 1
    assert isinstance(items[1], RewriteItem) and items[1].rewrite == passages[1][0]
