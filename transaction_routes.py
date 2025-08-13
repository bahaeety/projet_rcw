from datetime import datetime, timedelta
import tempfile
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, FileResponse
from fastapi.encoders import jsonable_encoder
from fastapi_jwt_auth import AuthJWT
from sqlalchemy import func, desc
from sqlalchemy.orm import Session

from database import get_db
from models import Transaction, Utilisateur, TauxChange, TransactionStatusHistory, Alert
from schemas import TransactionModel, TransactionStatusModel, ServiceEnum, StatusEnum

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

transaction_router = APIRouter(prefix="/transactions", tags=["transactions"])

# -------- Helpers auth/role --------
def current_user(db: Session, Authorize: AuthJWT) -> Utilisateur:
    Authorize.jwt_required()
    subject = Authorize.get_jwt_subject()
    user = db.query(Utilisateur).filter_by(nom=subject).first()
    if not user:
        raise HTTPException(401, "Utilisateur non trouvé")
    return user

def role_of(user: Utilisateur) -> str:
    return getattr(user.role, "value", str(user.role))

def ensure_client(user: Utilisateur):
    if role_of(user) != "CLIENT":
        raise HTTPException(403, "Accès réservé au client")

def ensure_superviseur(user: Utilisateur):
    if role_of(user) != "SUPERVISEUR":
        raise HTTPException(403, "Accès refusé (superviseur requis)")

# -------- Helpers taux/alerts/logs --------
def latest_rate(db: Session, from_cur: str, to_cur: str) -> Optional[float]:
    if from_cur.upper() == to_cur.upper():
        return 1.0
    r = (db.query(TauxChange)
            .filter(TauxChange.from_currency==from_cur.upper(),
                    TauxChange.to_currency==to_cur.upper())
            .order_by(desc(TauxChange.timestamp)).first())
    return r.rate if r else None

THRESHOLD_AMOUNT = 10000.0
BURST_WINDOW_MIN = 10
BURST_MAX = 3

def evaluate_alerts_on_create(db: Session, tx: Transaction):
    # Montant > seuil
    if tx.amount and tx.amount > THRESHOLD_AMOUNT:
        db.add(Alert(tx_id=tx.id, client_id=tx.client_id,
                     reason=f"Montant élevé: {tx.amount} {tx.currency}", severity="HIGH"))
    # Rafale de tentatives (même client dans 10 min)
    if tx.client_id:
        since = datetime.utcnow() - timedelta(minutes=BURST_WINDOW_MIN)
        count = (db.query(Transaction)
                   .filter(Transaction.client_id==tx.client_id,
                           Transaction.timestamp>=since).count())
        if count > BURST_MAX:
            db.add(Alert(tx_id=tx.id, client_id=tx.client_id,
                         reason=f"Rafale de {count} transactions en {BURST_WINDOW_MIN} min", severity="MEDIUM"))

def log_status_change(db: Session, tx: Transaction, old_status: Optional[str], new_status: str, by_user: int | None):
    db.add(TransactionStatusHistory(tx_id=tx.id, old_status=old_status, new_status=new_status, changed_by=by_user))

# =========================================
# ===============  API  ===================
# =========================================

# --- CRÉATION D’UNE TRANSACTION (CLIENT UNIQUEMENT) ---
@transaction_router.post("/transaction", status_code=201)
def create_transaction(
    data: TransactionModel,
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    user = current_user(db, Authorize)
    ensure_client(user)  # ⬅️ seuls les CLIENTS peuvent créer

    # Le client ne peut créer qu'en son nom
    if data.client_id and data.client_id != user.id:
        raise HTTPException(403, "Vous ne pouvez créer qu'une transaction pour votre propre compte.")
    if db.query(Transaction).filter_by(transaction_number=data.transaction_number).first():
        raise HTTPException(400, "Numéro de transaction déjà existant")

    base_currency = (data.base_currency or "CAD").upper()
    rate = latest_rate(db, data.currency, base_currency)
    if rate is None:
        raise HTTPException(400, f"Taux manquant {data.currency}->{base_currency}. Demandez à un agent de le créer.")

    t = Transaction(
        transaction_number=data.transaction_number,
        amount=data.amount,
        currency=data.currency.upper(),
        service=data.service.value,
        country=(data.country or None),
        client_id=user.id,                  # ⬅️ imposé : le client courant
        agent_id=None,                      # pourra être assigné plus tard
        conversion_rate=rate,
        base_currency=base_currency,
        amount_converted=(data.amount * rate if data.amount is not None else None),
        status="EN_ATTENTE"
    )
    db.add(t); db.flush()
    log_status_change(db, t, None, "EN_ATTENTE", user.id)
    evaluate_alerts_on_create(db, t)
    db.commit(); db.refresh(t)

    return jsonable_encoder({
        "id": t.id, "transaction_number": t.transaction_number,
        "amount": t.amount, "currency": t.currency,
        "service": t.service_str(), "status": t.status_str(),
        "country": t.country, "timestamp": t.timestamp.isoformat() if t.timestamp else None,
        "conversion_rate": t.conversion_rate, "base_currency": t.base_currency,
        "amount_converted": t.amount_converted, "client_id": t.client_id, "agent_id": t.agent_id
    })

# --- RECHERCHE LISTE (auth requis, rôles libres) ---
@transaction_router.get("/", response_model=List[dict])
def list_transactions(
    client: Optional[str] = Query(None),
    service: Optional[ServiceEnum] = Query(None),
    status: Optional[StatusEnum] = Query(None),
    start: Optional[datetime] = Query(None),
    end: Optional[datetime] = Query(None),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    _ = current_user(db, Authorize)
    q = db.query(Transaction)
    if client:
        q = q.join(Transaction.client).filter(Utilisateur.nom.ilike(f"%{client}%"))
    if service:
        q = q.filter(Transaction.service==service.value)
    if status:
        q = q.filter(Transaction.status==status.value)
    if start:
        q = q.filter(Transaction.timestamp >= start)
    if end:
        q = q.filter(Transaction.timestamp <= end)
    rows = q.order_by(Transaction.timestamp.desc()).limit(1000).all()
    out = []
    for tx in rows:
        out.append({
            "id": tx.id, "transaction_number": tx.transaction_number,
            "amount": tx.amount, "currency": tx.currency,
            "service": tx.service_str(), "status": tx.status_str(),
            "country": tx.country, "timestamp": tx.timestamp.isoformat() if tx.timestamp else None,
            "conversion_rate": tx.conversion_rate, "base_currency": tx.base_currency,
            "amount_converted": tx.amount_converted, "client_id": tx.client_id, "agent_id": tx.agent_id
        })
    return out

# --- REÇU JSON/PDF (auth requis) ---
@transaction_router.get("/{tx_number}/receipt")
def get_receipt(
    tx_number: str,
    format: str = Query('json', pattern="^(json|pdf)$"),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    _ = current_user(db, Authorize)
    tx = db.query(Transaction).filter_by(transaction_number=tx_number).first()
    if not tx: raise HTTPException(404, "Transaction non trouvée")

    if format == 'pdf':
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        c = canvas.Canvas(tmp.name, pagesize=letter)
        c.drawString(50, 750, f"Reçu Transaction {tx.transaction_number}")
        c.drawString(50, 730, f"Client ID   : {tx.client_id}")
        c.drawString(50, 710, f"Montant     : {tx.amount} {tx.currency}")
        c.drawString(50, 690, f"Service     : {tx.service_str()}")
        c.drawString(50, 670, f"Statut      : {tx.status_str()}")
        c.drawString(50, 650, f"Devise base : {tx.base_currency}")
        c.drawString(50, 630, f"Tx conv.    : {tx.conversion_rate}  -> {tx.amount_converted or 0:.2f} {tx.base_currency}")
        c.drawString(50, 610, f"Date/Heure  : {tx.timestamp}")
        c.save()
        return FileResponse(tmp.name, media_type='application/pdf',
                            filename=f"receipt_{tx.transaction_number}.pdf")

    return JSONResponse({
        "id": tx.id, "transaction_number": tx.transaction_number,
        "amount": tx.amount, "currency": tx.currency,
        "service": tx.service_str(), "status": tx.status_str(),
        "country": tx.country, "timestamp": tx.timestamp.isoformat() if tx.timestamp else None,
        "conversion_rate": tx.conversion_rate, "base_currency": tx.base_currency,
        "amount_converted": tx.amount_converted, "client_id": tx.client_id, "agent_id": tx.agent_id
    })

# --- MISE À JOUR (SUPERVISEUR UNIQUEMENT) ---
@transaction_router.put("/update/{id_tx}", status_code=200)
def update_transaction(
    id_tx: int,
    data: TransactionModel,
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    user = current_user(db, Authorize)
    ensure_superviseur(user)  # ⬅️ seul le SUPERVISEUR modifie

    tx = db.query(Transaction).get(id_tx)
    if not tx:
        raise HTTPException(404, "Transaction non trouvée")

    payload = data.dict(exclude_unset=True)
    # Pas de changement de client_id par sécurité (si besoin, ajoute un champ dédié)
    payload.pop("client_id", None)

    if "service" in payload and payload["service"] is not None:
        payload["service"] = payload["service"].value
    for attr, val in payload.items():
        setattr(tx, attr, val)

    # Recalcul conversion si devise/base/montant change
    if any(k in payload for k in ("currency","base_currency","amount")):
        base = (tx.base_currency or "CAD").upper()
        r = latest_rate(db, tx.currency, base)
        if r is None:
            raise HTTPException(400, f"Taux manquant {tx.currency}->{base}")
        tx.conversion_rate = r
        tx.amount_converted = (tx.amount or 0) * r

    db.commit(); db.refresh(tx)
    return jsonable_encoder({
        "id": tx.id, "transaction_number": tx.transaction_number,
        "amount": tx.amount, "currency": tx.currency,
        "service": tx.service_str(), "status": tx.status_str(),
        "country": tx.country, "timestamp": tx.timestamp.isoformat() if tx.timestamp else None,
        "conversion_rate": tx.conversion_rate, "base_currency": tx.base_currency,
        "amount_converted": tx.amount_converted, "client_id": tx.client_id, "agent_id": tx.agent_id
    })

# --- CHANGER STATUT (SUPERVISEUR UNIQUEMENT) ---
@transaction_router.patch("/status/{id_tx}", status_code=200)
def update_status(
    id_tx: int,
    s: TransactionStatusModel,
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    user = current_user(db, Authorize)
    ensure_superviseur(user)

    tx = db.query(Transaction).get(id_tx)
    if not tx: raise HTTPException(404, "Transaction non trouvée")

    old = tx.status_str()
    tx.status = s.status.value  # EN_ATTENTE / VALIDEE / ANNULEE
    log_status_change(db, tx, old, s.status.value, user.id)
    db.commit(); db.refresh(tx)
    return {"id": tx.id, "transaction_number": tx.transaction_number, "status": tx.status_str()}

# --- SUPPRIMER (SUPERVISEUR UNIQUEMENT) ---
@transaction_router.delete("/{id_tx}", status_code=204)
def delete_transaction(
    id_tx: int,
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    user = current_user(db, Authorize)
    ensure_superviseur(user)
    tx = db.query(Transaction).get(id_tx)
    if not tx: raise HTTPException(404, "Transaction non trouvée")
    db.delete(tx); db.commit()
    return
