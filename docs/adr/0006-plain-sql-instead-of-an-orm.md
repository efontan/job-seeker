# Plain SQL on SQLAlchemy Core, without ORM models

Every query is SQL written by hand and run with SQLAlchemy's `text()` on an `AsyncConnection` from the engine's connection pool. SQLAlchemy and Alembic stay, but there are no ORM models or sessions, and queries are not built from objects. The owner wants each query to be visible and cheap: an ORM makes it easy to issue one query per row or load more than needed without noticing.

Migrations are SQL too, run by Alembic. With no models to keep in step, the tables are defined in one place, at the cost of Alembic's autogeneration. `backend/schema.sql` shows the complete schema; it is generated from the migrations and CI fails when it is out of date. Column names live in SQL strings, so integration tests against a real Postgres are what catches a mismatch.
