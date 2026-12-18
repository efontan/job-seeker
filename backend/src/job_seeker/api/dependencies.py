from typing import Annotated

from fastapi import Depends, Request

from job_seeker.db import Database


def get_database(request: Request) -> Database:
    return request.app.state.db


# Endpoints open their own connection, so their transaction commits before they respond.
Db = Annotated[Database, Depends(get_database)]
