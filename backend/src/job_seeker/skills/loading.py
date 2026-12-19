"""Reads the Skills. Each is an Agent Skill: a folder with a SKILL.md, which has a header with
its name and description and then instructions, next to the Python tools behind it."""

from pathlib import Path
from types import ModuleType

from job_seeker.agent.interface import Skill
from job_seeker.skills.adding import tools as adding
from job_seeker.skills.collecting import tools as collecting
from job_seeker.skills.companies import tools as companies
from job_seeker.skills.context import SkillContext
from job_seeker.skills.profile import tools as profile
from job_seeker.skills.searching import tools as searching
from job_seeker.skills.tracking import tools as tracking

SKILLS: tuple[ModuleType, ...] = (searching, companies, tracking, adding, collecting, profile)


def load_skills(context: SkillContext) -> list[Skill]:
    """The Skills that can be used in this conversation."""
    skills = []
    for module in SKILLS:
        if tools := module.tools(context):
            _, header, instructions = (
                Path(module.__file__).with_name("SKILL.md").read_text().split("---\n", 2)
            )
            fields = dict(line.split(": ", 1) for line in header.splitlines())
            skills.append(Skill(fields["name"], fields["description"], instructions.strip(), tools))
    return skills
