import pytest

from job_seeker.collection.engineering_filter import is_engineering_title


@pytest.mark.parametrize(
    "title",
    [
        "Senior Backend Engineer",
        "Sr. Full-Stack Developer (React/Node)",
        "Staff Software Engineer, Payments",
        "Senior Salesforce Engineer | Resellers Team",  # "Salesforce" is not "sales"
        "Site Reliability Engineer",
        "DevOps Lead",
        "Engineering Manager",
        "Technical Lead IA (Cloud AWS, Arquitectura & Desarrollo)",
        "Desarrolladora Frontend Semi Senior",
        "Ingeniero de Datos",
        "QA Automation Engineer",
        "AI/ML Engineer - Fully Remote | Upto $85/hr",
        "CTO",
    ],
)
def test_keeps_software_engineering_titles(title: str) -> None:
    assert is_engineering_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Account Executive",
        "Sales Engineer",
        "Technical Recruiter",
        "Mechanical Engineer",
        "Civil Engineer - Fully Remote | Upto $110/hr",
        "Aerospace Engineer - Fully Remote | Upto $85/hr",
        "Hardware Engineer - RF Specialist",
        "Bellatrix: Spanish > Portuguese (BR) Lyric Translation Reviewer",
        "Product Designer",
        "Engineering PhD",
    ],
)
def test_discards_other_titles(title: str) -> None:
    assert not is_engineering_title(title)
