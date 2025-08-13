# migrate_add_tx_columns.py
from sqlalchemy import text
from database import engine

sqls = [
    "ALTER TABLE transaction ADD COLUMN IF NOT EXISTS base_currency VARCHAR(3);",
    "ALTER TABLE transaction ADD COLUMN IF NOT EXISTS conversion_rate DOUBLE PRECISION;",
    "ALTER TABLE transaction ADD COLUMN IF NOT EXISTS amount_converted DOUBLE PRECISION;"
]

# Valeurs par défaut raisonnables pour les anciennes lignes
defaults = [
    "UPDATE transaction SET base_currency='CAD' WHERE base_currency IS NULL;",
    # Si même devise que la base -> conversion triviale
    "UPDATE transaction SET conversion_rate=1.0 WHERE conversion_rate IS NULL AND currency = base_currency;",
    "UPDATE transaction SET amount_converted=amount WHERE amount_converted IS NULL AND currency = base_currency;"
]

with engine.begin() as conn:
    for s in sqls:
        conn.execute(text(s))
    for s in defaults:
        conn.execute(text(s))

print("✅ Colonnes ajoutées/normalisées.")
