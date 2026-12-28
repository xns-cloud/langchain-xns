"""The published texts name both plans and their terms, and nothing broader."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import langchain_xns
from langchain_xns import XNSByteStore

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")

TERMS = (
    "XNS Hold",
    "$6.00 per TB per month",
    "100 GB free tier for new accounts",
    "XNS Flow",
    "$12.00 per TB per month",
    "1 TB = 1024 GB",
    "30-day minimum retention",
    "Unlimited downloads",
    "No request fees",
    "Downloads are unlimited for ordinary use. If one account's traffic ever puts service to other "
    "customers at risk, we'll contact you and may limit it.",
)
CHOICE = (
    "Choose XNS Flow for data you read often, such as AI agents and RAG. "
    "Choose XNS Hold for backups, archives and trying XNS out."
)
SUMMARY_LIMIT = 512  # PyPI refuses a longer package description
RETIRED = (
    "$6 plan",
    "$12 plan",
    "$0 egress",
    "zero-egress",
    "unmetered",
    "free, at any volume",
    "On XNS it is not",
)


def one_line(text: str) -> str:
    """Collapse whitespace so a phrase wrapped over two lines still matches."""
    return " ".join(text.split())


def project_field(name: str) -> str:
    # Read as text: the standard library has no TOML parser on Python 3.10.
    match = re.search(rf'^{name} = "(.*)"$', PYPROJECT, re.MULTILINE)
    return match.group(1) if match else ""


README = one_line((ROOT / "README.md").read_text(encoding="utf-8"))
MODULE_DOC = one_line(langchain_xns.__doc__ or "")
STORE_DOC = one_line(XNSByteStore.__doc__ or "")

FULL_TEXTS = {
    "README": README,
    "module docstring": MODULE_DOC,
    "package description": project_field("description"),
}
ALL_TEXTS = {
    "README": README,
    "module docstring": MODULE_DOC,
    "XNSByteStore docstring": STORE_DOC,
    "pyproject.toml": one_line(PYPROJECT),
}


@pytest.mark.parametrize("term", TERMS)
@pytest.mark.parametrize("where", FULL_TEXTS)
def test_full_texts_name_both_plans_and_their_terms(where, term):
    # Case-insensitive: the package description carries the terms mid-sentence in lower case.
    assert term.lower() in FULL_TEXTS[where].lower()


@pytest.mark.parametrize("where", ["README", "module docstring"])
def test_long_texts_say_which_plan_suits_whom(where):
    assert CHOICE in FULL_TEXTS[where]


def test_package_description_fits_pypi():
    assert 0 < len(project_field("description")) <= SUMMARY_LIMIT


@pytest.mark.parametrize("phrase", RETIRED)
@pytest.mark.parametrize("where", ALL_TEXTS)
def test_no_text_claims_free_reads_for_all_of_xns(where, phrase):
    assert ALL_TEXTS[where], f"{where} is empty"
    assert phrase.lower() not in ALL_TEXTS[where].lower()


def test_version_matches_pyproject():
    assert langchain_xns.__version__ == "0.1.3"
    assert project_field("version") == langchain_xns.__version__
