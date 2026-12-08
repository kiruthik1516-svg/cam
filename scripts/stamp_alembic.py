import sys
sys.path.insert(0, "backend")
from database import engine
from sqlalchemy import text

with engine.begin() as conn:
    conn.execute(text("UPDATE alembic_version SET version_num = '0005_sentinel_os'"))

with engine.connect() as conn:
    v = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
    print("Updated alembic version in DB:", v)
