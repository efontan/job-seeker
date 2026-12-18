import pytest

from job_seeker.identity import job_identity, normalize_company, normalize_location


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Case, whitespace, accents and punctuation.
        (("Acme", "Senior Backend Engineer", "Remote"), ("  ACME ", "senior  backend engineer", "remote")),
        (("Nubank", "Desarrollador Python", "Bogotá"), ("Nubank", "Desarrollador Python", "Bogota")),
        # Legal suffixes, including dotted ones.
        (("Acme Inc.", "Backend Engineer", "Remote"), ("Acme", "Backend Engineer", "Remote")),
        (("Globant S.A.", "Backend Engineer", "Remote"), ("Globant", "Backend Engineer", "Remote")),
        # Seniority abbreviations and location markers in the title.
        (("Acme", "Sr. Backend Engineer", "Remote"), ("Acme", "Senior Backend Engineer", "Remote")),
        (("Acme", "Backend Engineer (Remote)", "Remote"), ("Acme", "Backend Engineer", "Remote")),
        # Location word order and synonyms.
        (("Acme", "Backend Engineer", "Remote - LATAM"), ("Acme", "Backend Engineer", "LATAM (Remote)")),
        (("Acme", "Backend Engineer", "Remote (Latin America)"), ("Acme", "Backend Engineer", "Remote, LATAM only")),
        (("Acme", "Backend Engineer", "Hybrid - CABA"), ("Acme", "Backend Engineer", "Buenos Aires (hybrid)")),
    ],
)  # fmt: skip
def test_same_job_written_differently_has_same_identity(a, b) -> None:
    assert job_identity(*a) == job_identity(*b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Same title in different places is a different opening.
        (("Acme", "Backend Engineer", "Remote (LATAM)"), ("Acme", "Backend Engineer", "Remote (US)")),
        (("Acme", "Backend Engineer", "Remote"), ("Acme", "Frontend Engineer", "Remote")),
        (("Acme", "Backend Engineer", "Remote"), ("Acme Labs", "Backend Engineer", "Remote")),
        # Seniority matters.
        (("Acme", "Senior Backend Engineer", "Remote"), ("Acme", "Backend Engineer", "Remote")),
        # C++ and C# must not collapse to "c".
        (("Acme", "C++ Developer", "Remote"), ("Acme", "C# Developer", "Remote")),
    ],
)  # fmt: skip
def test_different_jobs_have_different_identities(a, b) -> None:
    assert job_identity(*a) != job_identity(*b)


def test_company_made_only_of_a_suffix_word_is_kept() -> None:
    assert normalize_company("Co.") == "co"


def test_location_is_order_insensitive() -> None:
    assert normalize_location("Argentina, Chile") == normalize_location("Chile and Argentina")
