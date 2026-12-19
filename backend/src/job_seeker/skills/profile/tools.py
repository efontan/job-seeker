from job_seeker.profile import Profile
from job_seeker.skills.context import SkillContext, Tools


def tools(context: SkillContext) -> Tools:
    draft = context.draft
    if draft is None:
        return []

    async def change_profile(changes: Profile) -> str:
        """Fill in the Profile form. Give only the fields that change, each one complete: a list
        replaces the one there is. Leave out all others."""
        given = {name: getattr(changes, name) for name in changes.model_fields_set}
        if "eligibility" in given:
            criteria = changes.eligibility
            given["eligibility"] = draft.profile.eligibility.model_copy(
                update={name: getattr(criteria, name) for name in criteria.model_fields_set}
            )
        draft.profile = draft.profile.model_copy(update=given)
        draft.changed |= given.keys()
        return "The form is filled in. The owner has to review it and save."

    return [change_profile]
