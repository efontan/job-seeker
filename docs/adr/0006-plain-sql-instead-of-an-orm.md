# Plain SQL instead of an ORM

The app talks to Postgres with hand-written SQL through psycopg and its connection pool; there is no ORM and no query builder. The owner wants every query to be visible and cheap: an ORM makes it easy to issue one query per row or load more than needed without noticing. The cost is that column names live in SQL strings, so integration tests against a real Postgres are what catches a mismatch with the schema. Migrations still run with Alembic, which brings SQLAlchemy along as its own dependency, but new ones are written as SQL in `op.execute`.
