from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from database import get_db
from models import Utilisateur
from fastapi_jwt_auth import AuthJWT

router = APIRouter(prefix="/users", tags=["users"])

def require_supervisor(db: Session, Authorize: AuthJWT):
    Authorize.jwt_required()
    u = db.query(Utilisateur).filter_by(nom=Authorize.get_jwt_subject()).first()
    if not u or (getattr(u.role, "value", str(u.role)) != "SUPERVISEUR"):
        raise HTTPException(403, "Accès réservé au superviseur")

@router.get("")
def list_users(role: str | None = Query(None), Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    require_supervisor(db, Authorize)
    q = db.query(Utilisateur)
    if role:
        q = q.filter(Utilisateur.role==role.upper())
    rows = q.order_by(Utilisateur.nom.asc()).limit(1000).all()
    return [{"id":u.id, "nom":u.nom, "email":u.email, "role":getattr(u.role,"value",str(u.role))} for u in rows]
