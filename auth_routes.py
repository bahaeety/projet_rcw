from fastapi import APIRouter, status, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi_jwt_auth import AuthJWT
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_db
from schemas import InscriptionModel, ConnexionModel
from models import Utilisateur

auth_router = APIRouter(prefix="/auth", tags=["auth"])

@auth_router.post("/inscription", status_code=status.HTTP_201_CREATED)
def inscription(utilisateur: InscriptionModel, db: Session = Depends(get_db)):
    if db.query(Utilisateur).filter(Utilisateur.email == utilisateur.email).first():
        raise HTTPException(400, "Email déjà utilisé")
    if db.query(Utilisateur).filter(Utilisateur.nom == utilisateur.nom).first():
        raise HTTPException(400, "Nom déjà utilisé")
    nouvel = Utilisateur(
        nom=utilisateur.nom,
        email=utilisateur.email,
        password=generate_password_hash(utilisateur.password),
        role=utilisateur.role.value
    )
    db.add(nouvel); db.commit(); db.refresh(nouvel)
    return nouvel

@auth_router.post("/connexion", status_code=200)
def connexion(creds: ConnexionModel, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    user = db.query(Utilisateur).filter(Utilisateur.nom == creds.nom).first()
    if user and check_password_hash(user.password, creds.password):
        access = Authorize.create_access_token(subject=user.nom)
        refresh = Authorize.create_refresh_token(subject=user.nom)
        return jsonable_encoder({"access": access, "refresh": refresh})
    raise HTTPException(400, "Nom d’utilisateur ou mot de passe incorrect.")
