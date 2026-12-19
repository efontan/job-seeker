import pytest

from job_seeker.seniority import certain_seniority


@pytest.mark.parametrize(
    ("title", "labels", "suffice", "level"),
    [
        # The title says it.
        ("Junior Developer", [], False, "junior"),
        ("Data Engineer Semi Senior", [], False, "semi_senior"),
        ("DESARROLLADOR FULL STACK SEMI- SENIOR", [], False, "semi_senior"),
        ("Backend Ssr.", [], False, "semi_senior"),
        ("Mid-level React Developer", [], False, "semi_senior"),
        ("Sr. Engineer", [], False, "senior"),
        ("Staff Engineer", [], False, "lead"),
        # Several levels: the highest.
        ("Mid/Senior Engineer", [], False, "senior"),
        ("Semi Senior / Senior Developer", [], False, "senior"),
        ("Junior Engineering Manager", [], False, "lead"),
        # Title and label disagree: the highest too.
        ("Semi Senior Developer", ["Senior"], False, "senior"),
        ("Senior Developer", ["Mid-level"], False, "senior"),
        # Only a label says it.
        ("Backend Developer", ["Mid-level"], False, None),
        ("Backend Developer", ["semi senior"], True, "semi_senior"),
        ("Backend Developer", ["entry-level", "junior"], True, "junior"),
        # Nothing says it, or not in words we know.
        ("Backend Developer", [], True, None),
        ("Software Engineer II", [], True, None),
        ("Junior Developer", ["Wizard"], True, None),
        # Not levels.
        ("Engineer, Mid-Market", [], False, None),
        ("Middleware Engineer", [], False, None),
    ],
)
def test_certain_seniority(title, labels, suffice, level) -> None:
    assert certain_seniority(title, labels, labels_suffice=suffice) == level
