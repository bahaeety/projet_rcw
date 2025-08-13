#!/usr/bin/env bash
set -e

echo "DATABASE_URL=${DATABASE_URL:-postgresql+psycopg2://postgres:postgres@db:5432/transactions_db}"
echo "Init DB schema…"

python - <<'PY'
import os, time, sys
from sqlalchemy import create_engine, text
from database import Base
from models import *  # enregistre les modèles

DB_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@db:5432/transactions_db")

# Attendre Postgres
for i in range(30):
    try:
        eng = create_engine(DB_URL, pool_pre_ping=True)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        break
    except Exception as e:
        print(f"DB not ready yet ({i+1}/30): {e}")
        time.sleep(1)
else:
    sys.exit("ERROR: database not reachable")

# Créer le schéma
Base.metadata.create_all(bind=eng)
print("DB schema ready")
PY

echo "Starting Uvicorn…"
exec uvicorn main:app --host 0.0.0.0 --port 8000 --workers 2
