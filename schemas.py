from pydantic import BaseModel, EmailStr
from typing import Optional, Set, List
from enum import Enum
from datetime import datetime

class RoleEnum(str, Enum):
    CLIENT = "CLIENT"; AGENT = "AGENT"; SUPERVISEUR = "SUPERVISEUR"

class ServiceEnum(str, Enum):
    RIA = "RIA"; WU = "WU"; MG = "MG"

class StatusEnum(str, Enum):
    EN_ATTENTE = "EN_ATTENTE"; VALIDEE = "VALIDEE"; ANNULEE = "ANNULEE"

class InscriptionModel(BaseModel):
    nom: str; email: EmailStr; password: str; role: RoleEnum
    class Config: orm_mode = True

class ConnexionModel(BaseModel):
    nom: str; password: str

class TransactionModel(BaseModel):
    transaction_number: str
    amount: float
    currency: str
    service: ServiceEnum
    country: Optional[str] = None
    client_id: Optional[int]
    agent_id: Optional[int]
    base_currency: Optional[str] = None
    class Config: orm_mode = True

class TransactionStatusModel(BaseModel):
    status: StatusEnum
    class Config: orm_mode = True

class RateIn(BaseModel):
    from_currency: str; to_currency: str; rate: float

class RateOut(RateIn):
    id: int; timestamp: datetime
    class Config: orm_mode = True

class AlertOut(BaseModel):
    id: int; tx_id: Optional[int]; client_id: Optional[int]
    reason: str; severity: str; created_at: datetime; resolved: bool
    class Config: orm_mode = True

class Parametres(BaseModel):
    authjwt_secret_key: str = "change_me_super_secret"
    authjwt_token_location: Set[str] = {"cookies"}
    authjwt_cookie_secure: bool = False      # True en prod HTTPS
    authjwt_cookie_samesite: str = "lax"
    authjwt_cookie_csrf_protect: bool = False
    authjwt_access_cookie_key: str = "access_token_cookie"
    authjwt_refresh_cookie_key: str = "refresh_token_cookie"
