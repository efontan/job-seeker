"""Types of the parameters that several tools take."""

from typing import Annotated

from pydantic import Field

# No more than its column holds.
type JobId = Annotated[int, Field(ge=1, le=2**31 - 1)]
