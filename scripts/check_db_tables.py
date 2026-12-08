import sys
sys.path.insert(0, "backend")
from database import engine
from sqlalchemy import text

with engine.connect() as conn:
    v = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
    print("Alembic version in DB:", v)
    t = conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")).fetchall()
    print("Tables in public schema:")
    for row in t:
        print("  -", row[0])
