from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import desc
from database import get_db
from models import TauxChange, Utilisateur
from schemas import RateIn, RateOut
from fastapi_jwt_auth import AuthJWT

router = APIRouter(prefix="/rates", tags=["rates"])

# -------- Helpers rôle --------
def role_of(u: Utilisateur) -> str:
    return getattr(u.role, "value", str(u.role))

def require_user(db: Session, Authorize: AuthJWT) -> Utilisateur:
    Authorize.jwt_required()
    u = db.query(Utilisateur).filter_by(nom=Authorize.get_jwt_subject()).first()
    if not u: raise HTTPException(401, "Utilisateur non trouvé")
    return u

def require_agent(db: Session, Authorize: AuthJWT) -> Utilisateur:
    u = require_user(db, Authorize)
    if role_of(u) != "AGENT":
        raise HTTPException(403, "Accès réservé à l'agent")
    return u

def require_supervisor(db: Session, Authorize: AuthJWT) -> Utilisateur:
    u = require_user(db, Authorize)
    if role_of(u) != "SUPERVISEUR":
        raise HTTPException(403, "Accès réservé au superviseur")
    return u

# -------- API --------

# Création d'un taux (AGENT)
@router.post("", response_model=RateOut)
def add_rate(rate: RateIn, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_agent(db, Authorize)  # ⬅️ Agent uniquement
    r = TauxChange(from_currency=rate.from_currency.upper(),
                   to_currency=rate.to_currency.upper(),
                   rate=rate.rate)
    db.add(r); db.commit(); db.refresh(r)
    return r

# Modification d'un taux (SUPERVISEUR)
@router.patch("/{rate_id}", response_model=RateOut)
def update_rate(rate_id: int, payload: RateIn, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_supervisor(db, Authorize)  # ⬅️ Superviseur uniquement
    r = db.query(TauxChange).get(rate_id)
    if not r: raise HTTPException(404, "Taux introuvable")
    r.from_currency = payload.from_currency.upper()
    r.to_currency   = payload.to_currency.upper()
    r.rate          = payload.rate
    db.commit(); db.refresh(r)
    return r

# Lecture dernier taux (ouvert à tout utilisateur connecté)
@router.get("/latest", response_model=RateOut)
def latest(from_currency: str = Query(...), to_currency: str = Query(...), Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_user(db, Authorize)
    r = (db.query(TauxChange)
            .filter(TauxChange.from_currency==from_currency.upper(),
                    TauxChange.to_currency==to_currency.upper())
            .order_by(desc(TauxChange.timestamp)).first())
    if not r: raise HTTPException(404, "Aucun taux trouvé")
    return r

# Historique (ouvert à tout utilisateur connecté)
@router.get("/history", response_model=list[RateOut])
def history(from_currency: str, to_currency: str, limit: int = 50, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_user(db, Authorize)
    rows = (db.query(TauxChange)
              .filter(TauxChange.from_currency==from_currency.upper(),
                      TauxChange.to_currency==to_currency.upper())
              .order_by(desc(TauxChange.timestamp))
              .limit(limit).all())
    return rows

# Conversion simple (ouvert à tout utilisateur connecté)
@router.get("/convert")
def convert(amount: float, from_currency: str, to_currency: str, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_user(db, Authorize)
    if from_currency.upper() == to_currency.upper():
        return {"amount": amount, "rate": 1.0, "converted": amount}
    r = (db.query(TauxChange)
           .filter(TauxChange.from_currency==from_currency.upper(),
                   TauxChange.to_currency==to_currency.upper())
           .order_by(desc(TauxChange.timestamp)).first())
    if not r: raise HTTPException(404, "Taux manquant")
    return {"amount": amount, "rate": r.rate, "converted": amount * r.rate}
