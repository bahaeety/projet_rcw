from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from models import Alert, Utilisateur
from schemas import AlertOut
from fastapi_jwt_auth import AuthJWT

router = APIRouter(prefix="/alerts", tags=["alerts"])

def require_supervisor(db: Session, Authorize: AuthJWT) -> Utilisateur:
    Authorize.jwt_required()
    u = db.query(Utilisateur).filter_by(nom=Authorize.get_jwt_subject()).first()
    if not u or (getattr(u.role, "value", str(u.role)) != "SUPERVISEUR"):
        raise HTTPException(403, "Accès réservé au superviseur")
    return u

@router.get("", response_model=list[AlertOut])
def list_alerts(Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_supervisor(db, Authorize)
    return db.query(Alert).order_by(Alert.created_at.desc()).limit(1000).all()

@router.patch("/{alert_id}/resolve", response_model=AlertOut)
def resolve_alert(alert_id: int, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    _ = require_supervisor(db, Authorize)
    al = db.query(Alert).get(alert_id)
    if not al: raise HTTPException(404, "Alerte introuvable")
    al.resolved = True
    db.commit(); db.refresh(al)
    return al
