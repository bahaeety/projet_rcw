from database import engine, Base
from models import Utilisateur, Transaction, TauxChange, TransactionStatusHistory, Alert

if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    print("✅ Schéma de la base créé/mis à jour.")
