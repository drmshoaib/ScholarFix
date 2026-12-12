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


NUMBERED_LIST = (
    "Body text cites [1] and [2].\n\nReferences\n"
    "[1] Smith, J. A study of tides. Journal of Estuaries 12, 2020.\n"
    "[2] Jones, B. Mixing in estuaries. Ocean Letters 3, 2019.\n\n"
)
AUTHOR_YEAR_LIST = (
    "Tides were studied (Smith, 2020; Jones, 2019).\n\nReferences\n\n"
    "Smith, J. 2020. A study of tides. Journal of Estuaries 12.\n\n"
    "Jones, B. 2019. Mixing in estuaries. Ocean Letters 3.\n\n"
)


@pytest.mark.parametrize(
    "after",
    [
        "Author notes\n\nParticipant 17 reported symptoms after the second dose in 2021.\n",
        "Acknowledgements\n\nWe thank Participant 17 and the clinic staff for their time.\n",
        "5.2 Further results\n\nParticipant 17 reported symptoms after the second dose.\n",
        "Participant 17 reported symptoms after the second dose, as noted by the nurse.\n",
    ],
    ids=["author-notes", "acknowledgements", "numbered-heading", "no-heading"],
)
@pytest.mark.parametrize(
    "reference_list", [NUMBERED_LIST, AUTHOR_YEAR_LIST], ids=["numbered", "author-year"]
)
def test_unheaded_or_unusual_material_after_the_list_is_not_sent(reference_list, after) -> None:
    """SEC-21: what follows the last reference stays on the server, with or without a heading
    that the reference-list splitter recognises."""
    fetch = FetchRecorder()

    references = collect_references(reference_list + after)
    verify_references(references, fetch)

    assert len(references) == 2
    assert all("Participant" not in reference.text for reference in references)
    assert fetch.urls and all("Participant" not in url for url in fetch.urls)


def test_each_reference_is_cut_to_a_bounded_length() -> None:
    long_entry = "[1] Smith, J. A study of tides. " + "Journal of Estuaries volume 12. " * 60
    references = references_from_text(long_entry + "\n[2] Jones, B. Mixing. Letters 3, 2019.\n")

    assert len(references) == 2
    assert all(len(reference.text) <= reference_checker.MAX_ENTRY_CHARS for reference in references)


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


def references_to_search(count: int) -> list[Reference]:
    return [
        Reference(label=f"[{n}]", text=f"Smith {n} tides in estuaries 2020") for n in range(count)
    ]


def test_the_polite_pool_allows_three_lookups_at_a_time_and_no_more(monkeypatch) -> None:
    monkeypatch.setenv("CROSSREF_MAILTO", "owner@example.com")
    fetch = FetchRecorder(delay=0.1)

    verify_references(references_to_search(9), fetch)

    assert 2 <= fetch.most_active <= 3


def test_the_concurrency_limit_holds_across_sessions(monkeypatch) -> None:
    """Two visitors verifying at once still send one request at a time in the public pool,
    even when a caller asks for more workers."""
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    fetch = FetchRecorder(delay=0.03)
    sessions = [
        threading.Thread(
            target=verify_references,
            args=(references_to_search(4), fetch),
            kwargs={"max_workers": 4},
        )
        for _ in range(2)
    ]
    for session in sessions:
        session.start()
    for session in sessions:
        session.join()

    assert len(fetch.urls) == 8
    assert fetch.most_active == 1


class FakeClock:
    """A clock that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class Answer:
    """A successful response for a stand-in ``urlopen``."""

    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b"{}"


def rate_limited(code: int, retry_after: str | None):
    import email.message
    import urllib.error

    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://api.crossref.org/works", code, "", headers, None)


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(reference_checker, "PACER", reference_checker._Pacer(fake, fake.sleep))
    return fake


def test_requests_are_spaced_to_the_pool_rate(monkeypatch, clock) -> None:
    """Public pool: searches one per second, DOI lookups five per second."""
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    times: list[tuple[str, float]] = []

    def fake_urlopen(request, timeout):
        times.append((request.full_url, clock.now))
        return Answer()

    monkeypatch.setattr(reference_checker.urllib.request, "urlopen", fake_urlopen)
    for n in range(3):
        reference_checker.http_fetch(f"https://api.crossref.org/works?query.bibliographic=x{n}")
    for n in range(3):
        reference_checker.http_fetch(f"https://api.crossref.org/works/10.1234/x{n}")

    search_times = [moment for url, moment in times if "?" in url]
    lookup_times = [moment for url, moment in times if "?" not in url]
    assert [b - a for a, b in zip(search_times, search_times[1:], strict=False)] == [1.0, 1.0]
    assert all(b - a >= 0.2 - 1e-9 for a, b in zip(lookup_times, lookup_times[1:], strict=False))


def test_a_429_holds_back_every_request_for_the_time_crossref_asks(monkeypatch, clock) -> None:
    monkeypatch.setenv("CROSSREF_MAILTO", "owner@example.com")
    answers = [rate_limited(429, "7"), Answer(), Answer()]
    sent_at: list[float] = []

    def fake_urlopen(request, timeout):
        sent_at.append(clock.now)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(reference_checker.urllib.request, "urlopen", fake_urlopen)
    status, _data = reference_checker.http_fetch("https://api.crossref.org/works/10.1234/a")
    other, _ = reference_checker.http_fetch("https://api.crossref.org/works?query.bibliographic=b")

    assert (status, other) == (200, 200)
    assert sent_at[1] - sent_at[0] >= 7.0  # the retry waited as asked
    assert sent_at[2] >= sent_at[0] + 7.0  # and so did the next, different request


def test_a_retry_after_beyond_the_limit_is_not_waited_for(monkeypatch, clock) -> None:
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)

    def fake_urlopen(request, timeout):
        raise rate_limited(429, "3600")

    monkeypatch.setattr(reference_checker.urllib.request, "urlopen", fake_urlopen)
    status, data = reference_checker.http_fetch("https://api.crossref.org/works/10.1234/a")

    assert (status, data) == (429, None)
    assert sum(clock.sleeps) <= reference_checker.MAX_BACKOFF_SECONDS


def test_without_retry_after_the_wait_doubles(monkeypatch, clock) -> None:
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    sent_at: list[float] = []

    def fake_urlopen(request, timeout):
        sent_at.append(clock.now)
        raise rate_limited(503, None)

    monkeypatch.setattr(reference_checker.urllib.request, "urlopen", fake_urlopen)
    status, _ = reference_checker.http_fetch("https://api.crossref.org/works/10.1234/a")

    assert status == 503
    assert [b - a for a, b in zip(sent_at, sent_at[1:], strict=False)] == [2.0, 4.0, 8.0]


def test_remaining_references_are_not_sent_after_crossref_says_slow_down(monkeypatch) -> None:
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    urls: list[str] = []

    def fetch(url: str):
        urls.append(url)
        return 429, None

    results = verify_references(references_to_search(6), fetch)

    assert len(urls) == 1
    assert len(results) == 6 and all(result.status == "error" for result in results)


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
