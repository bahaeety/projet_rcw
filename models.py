from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, Float, DateTime, ForeignKey, Index
from sqlalchemy.orm import relationship
from sqlalchemy_utils.types import ChoiceType
from database import Base

class Utilisateur(Base):
    __tablename__ = 'utilisateur'
    ROLES = (('CLIENT','client'), ('AGENT','agent'), ('SUPERVISEUR','superviseur'))
    id        = Column(Integer, primary_key=True)
    nom       = Column(String(50), unique=True, nullable=False)
    email     = Column(String(100), unique=True, nullable=False)
    password  = Column(String, nullable=False)
    role      = Column(ChoiceType(choices=ROLES), default='CLIENT')
    is_active = Column(Boolean, default=True)

    transactions_as_client = relationship('Transaction', back_populates='client', foreign_keys='Transaction.client_id')
    transactions_as_agent  = relationship('Transaction', back_populates='agent',  foreign_keys='Transaction.agent_id')

    def role_str(self) -> str:
        return getattr(self.role, "value", str(self.role))

class Transaction(Base):
    __tablename__ = 'transaction'
    SERVICES = (('RIA','RIA'), ('WU','Western Union'), ('MG','MoneyGram'))
    STATUTS  = (('EN_ATTENTE','En attente'), ('VALIDEE','Validée'), ('ANNULEE','Annulée'))

    id                 = Column(Integer, primary_key=True)
    transaction_number = Column(String(100), unique=True, nullable=False, index=True)
    amount             = Column(Float, nullable=False)
    currency           = Column(String(3), nullable=False)
    service            = Column(ChoiceType(choices=SERVICES), nullable=False)
    status             = Column(ChoiceType(choices=STATUTS), default='EN_ATTENTE', index=True)
    country            = Column(String(50), nullable=True, index=True)
    timestamp          = Column(DateTime, default=datetime.utcnow, index=True)

    conversion_rate   = Column(Float, nullable=True)       # currency -> base_currency
    base_currency     = Column(String(3), default='CAD')
    amount_converted  = Column(Float, nullable=True)

    client_id = Column(Integer, ForeignKey('utilisateur.id'), index=True)
    agent_id  = Column(Integer, ForeignKey('utilisateur.id'), index=True)

    client = relationship('Utilisateur', back_populates='transactions_as_client', foreign_keys=[client_id])
    agent  = relationship('Utilisateur', back_populates='transactions_as_agent',  foreign_keys=[agent_id])

    def service_str(self): return getattr(self.service, "value", str(self.service))
    def status_str(self):  return getattr(self.status, "value", str(self.status))

Index("ix_tx_service_country", Transaction.service, Transaction.country)

class TauxChange(Base):
    __tablename__ = 'taux_change'
    id            = Column(Integer, primary_key=True)
    from_currency = Column(String(3), nullable=False, index=True)
    to_currency   = Column(String(3), nullable=False,   index=True)
    rate          = Column(Float, nullable=False)
    timestamp     = Column(DateTime, default=datetime.utcnow, index=True)

class TransactionStatusHistory(Base):
    __tablename__ = 'tx_status_history'
    id         = Column(Integer, primary_key=True)
    tx_id      = Column(Integer, ForeignKey('transaction.id'), index=True)
    old_status = Column(String(20))
    new_status = Column(String(20))
    changed_by = Column(Integer, ForeignKey('utilisateur.id'))
    at         = Column(DateTime, default=datetime.utcnow, index=True)

class Alert(Base):
    __tablename__ = 'alert'
    id        = Column(Integer, primary_key=True)
    tx_id     = Column(Integer, ForeignKey('transaction.id'), index=True, nullable=True)
    client_id = Column(Integer, ForeignKey('utilisateur.id'), index=True, nullable=True)
    reason    = Column(String(255))
    severity  = Column(String(10), default="HIGH")  # LOW/MEDIUM/HIGH
    created_at= Column(DateTime, default=datetime.utcnow)
    resolved  = Column(Boolean, default=False)
