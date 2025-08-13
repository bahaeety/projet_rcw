from fastapi import FastAPI, Request, Form, Depends, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi_jwt_auth import AuthJWT
from fastapi_jwt_auth.exceptions import AuthJWTException
from sqlalchemy.orm import Session
from sqlalchemy import desc, text
from werkzeug.security import check_password_hash, generate_password_hash
import unicodedata, io
from datetime import datetime, timedelta

# PDF
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from database import get_db
from models import Transaction, Utilisateur, TauxChange, TransactionStatusHistory, Alert
from schemas import Parametres
from auth_routes import auth_router
from transaction_routes import transaction_router
from rates_routes import router as rates_router
from alerts_routes import router as alerts_router
from users_routes import router as users_router

app = FastAPI(title="API Gestion Transactions Numériques", debug=True)

@AuthJWT.load_config
def get_config():
    return Parametres()

@app.exception_handler(AuthJWTException)
def authjwt_exception_handler(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

# API routers
app.include_router(auth_router)
app.include_router(transaction_router)
app.include_router(rates_router)
app.include_router(alerts_router)
app.include_router(users_router)

# Static & templates
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# -------- Helpers HTML --------
def _current_user(db: Session, Authorize: AuthJWT) -> Utilisateur | None:
    try:
        Authorize.jwt_required()
        sub = Authorize.get_jwt_subject()
        if not sub:
            return None
        return db.query(Utilisateur).filter(Utilisateur.nom == sub).first()
    except Exception:
        return None

def _role_of(u: Utilisateur | None) -> str | None:
    if not u:
        return None
    raw = getattr(u.role, "value", str(u.role)) if u.role else ""
    return (raw or "").upper()

def _status_code(val: str | None) -> str | None:
    if val is None:
        return None
    if hasattr(val, "value"):
        val = val.value
    return str(val).strip().upper()

def _strip_accents(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))

def _normalize_status_input(val: str | None) -> str | None:
    if val is None:
        return None
    raw = _strip_accents(str(val)).strip().upper()
    aliases = {
        "EN_ATTENTE":"EN_ATTENTE",
        "VALIDEE":"VALIDEE", "VALIDE":"VALIDEE", "TERMINE":"VALIDEE", "TERMINEE":"VALIDEE",
        "ANNULEE":"ANNULEE", "ANNULE":"ANNULEE"
    }
    return aliases.get(raw, raw)

def _latest_rate(db: Session, from_cur: str, to_cur: str) -> float | None:
    if from_cur.upper() == to_cur.upper():
        return 1.0
    r = (db.query(TauxChange)
            .filter(TauxChange.from_currency == from_cur.upper(),
                    TauxChange.to_currency == to_cur.upper())
            .order_by(desc(TauxChange.timestamp)).first())
    return r.rate if r else None

def _recent_rates(db: Session, limit: int = 12):
    return (db.query(TauxChange).order_by(TauxChange.timestamp.desc()).limit(limit).all())

def _log_status_change(db: Session, tx: Transaction, old_status: str | None, new_status: str, by_user_id: int | None):
    db.add(TransactionStatusHistory(tx_id=tx.id, old_status=old_status, new_status=new_status, changed_by=by_user_id))

def _can_view_tx(u: Utilisateur | None, tx: Transaction) -> bool:
    role = _role_of(u)
    return (role == "SUPERVISEUR") or (role == "CLIENT" and tx.client_id == (u.id if u else None))

def _parse_date(d: str | None, end: bool = False):
    if not d:
        return None
    try:
        if len(d) == 10:  # YYYY-MM-DD (input type="date")
            base = datetime.strptime(d, "%Y-%m-%d")
            return base + timedelta(hours=23, minutes=59, seconds=59) if end else base
        return datetime.fromisoformat(d)
    except Exception:
        return None

# ---------- Pages ----------
@app.get("/", response_class=HTMLResponse)
def read_index(request: Request, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    return templates.TemplateResponse("index.html", {"request": request, "user": u.nom if u else None, "role": _role_of(u)})

@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})

# login
@app.post("/login")
def login_post(
    request: Request,
    nom: str = Form(...),
    password: str = Form(...),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    user = db.query(Utilisateur).filter(Utilisateur.nom == nom).first()
    if not user:
        return templates.TemplateResponse("login.html", {"request": request, "error": "Nom ou mot de passe incorrect"})
    if check_password_hash(user.password, password) or (not user.password.startswith("pbkdf2:") and user.password == password):
        if not user.password.startswith("pbkdf2:"):
            user.password = generate_password_hash(password); db.commit()
        access = Authorize.create_access_token(subject=user.nom)
        refresh = Authorize.create_refresh_token(subject=user.nom)
        redirect = RedirectResponse("/transactions", status_code=status.HTTP_302_FOUND)
        Authorize.set_access_cookies(access, redirect); Authorize.set_refresh_cookies(refresh, redirect)
        return redirect
    return templates.TemplateResponse("login.html", {"request": request, "error": "Nom ou mot de passe incorrect"})

@app.get("/signup", response_class=HTMLResponse)
def signup_get(request: Request):
    return templates.TemplateResponse("signup.html", {"request": request, "error": None})

@app.post("/signup", response_class=HTMLResponse)
def signup_post(
    request: Request,
    nom: str = Form(...),
    email: str = Form(...),
    role: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    if password != confirm:
        return templates.TemplateResponse("signup.html", {"request": request, "error": "Les mots de passe ne correspondent pas."})
    if db.query(Utilisateur).filter(Utilisateur.nom == nom).first():
        return templates.TemplateResponse("signup.html", {"request": request, "error": "Nom déjà utilisé."})
    if db.query(Utilisateur).filter(Utilisateur.email == email).first():
        return templates.TemplateResponse("signup.html", {"request": request, "error": "Email déjà utilisé."})
    u = Utilisateur(nom=nom, email=email, password=generate_password_hash(password), role=role.upper())
    db.add(u); db.commit()
    access = Authorize.create_access_token(subject=u.nom)
    refresh = Authorize.create_refresh_token(subject=u.nom)
    redirect = RedirectResponse("/transactions", status_code=status.HTTP_302_FOUND)
    Authorize.set_access_cookies(access, redirect); Authorize.set_refresh_cookies(refresh, redirect)
    return redirect

@app.get("/logout")
def logout(Authorize: AuthJWT = Depends()):
    redirect = RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    Authorize.unset_jwt_cookies(redirect)
    return redirect

# ---------- Transactions (liste + filtres) ----------
@app.get("/transactions", response_class=HTMLResponse)
def read_transactions_page(
    request: Request,
    client: str | None = None,
    service: str | None = None,
    status: str | None = None,
    start: str | None = None,
    end: str | None = None,
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    u = _current_user(db, Authorize)
    if not u:
        return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)

    q = db.query(Transaction).join(Transaction.client)
    if client:
        q = q.filter(Utilisateur.nom == client)
    if service:
        q = q.filter(Transaction.service == service.upper())
    if status:
        q = q.filter(Transaction.status == _normalize_status_input(status))

    d_start = _parse_date(start, end=False)
    d_end = _parse_date(end, end=True)
    if d_start:
        q = q.filter(Transaction.timestamp >= d_start)
    if d_end:
        q = q.filter(Transaction.timestamp <= d_end)

    # visibilité : un client ne voit que ses transactions
    if _role_of(u) == "CLIENT":
        q = q.filter(Transaction.client_id == u.id)

    transactions = q.order_by(Transaction.timestamp.desc()).all()
    return templates.TemplateResponse(
        "transactions.html",
        {
            "request": request,
            "user": u.nom,
            "role": _role_of(u),
            "transactions": transactions,
            # pour garder l'état du formulaire
            "f_client": client or "",
            "f_service": (service or "").upper(),
            "f_status": _normalize_status_input(status) or "",
            "f_start": start or "",
            "f_end": end or "",
        }
    )

# -------- CLIENT : créer transaction --------
@app.get("/transactions/new", response_class=HTMLResponse)
def tx_new_get(request: Request, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u:
        return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    if _role_of(u) != "CLIENT":
        return RedirectResponse("/transactions", status_code=status.HTTP_302_FOUND)
    prefill = {
        "from": request.query_params.get("from") or "",
        "to":   request.query_params.get("to") or "CAD",
        "rate": request.query_params.get("rate") or "",
    }
    return templates.TemplateResponse("transaction_new.html",
        {"request": request, "user": u.nom, "role": _role_of(u), "error": None, "rates": _recent_rates(db), "prefill": prefill})

@app.post("/transactions/new", response_class=HTMLResponse)
def tx_new_post(
    request: Request,
    transaction_number: str = Form(...),
    amount: float = Form(...),
    currency: str = Form(...),
    service: str = Form(...),
    country: str | None = Form(None),
    base_currency: str | None = Form("CAD"),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    u = _current_user(db, Authorize)
    if not u:
        return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    if _role_of(u) != "CLIENT":
        return templates.TemplateResponse("transaction_new.html",
            {"request": request, "user": u.nom, "role": _role_of(u), "error": "Accès réservé au client.", "rates": _recent_rates(db)})

    if db.query(Transaction).filter_by(transaction_number=transaction_number).first():
        return templates.TemplateResponse("transaction_new.html",
            {"request": request, "user": u.nom, "role": _role_of(u), "error": "Numéro de transaction déjà existant.", "rates": _recent_rates(db)})

    base = (base_currency or "CAD").upper()
    rate = _latest_rate(db, currency, base)
    if rate is None:
        return templates.TemplateResponse("transaction_new.html",
            {"request": request, "user": u.nom, "role": _role_of(u),
             "error": f"Taux manquant {currency}->{base}. Demandez à un agent de le créer.", "rates": _recent_rates(db)})

    t = Transaction(
        transaction_number=transaction_number,
        amount=amount,
        currency=currency.upper(),
        service=service.upper(),
        country=country or None,
        client_id=u.id,
        agent_id=None,
        conversion_rate=rate,
        base_currency=base,
        amount_converted=amount * rate,
        status="EN_ATTENTE"
    )
    db.add(t); db.flush()
    _log_status_change(db, t, None, "EN_ATTENTE", u.id)
    if t.amount and t.amount > 10000:
        db.add(Alert(tx_id=t.id, client_id=t.client_id, reason=f"Montant élevé: {t.amount} {t.currency}", severity="HIGH"))
    db.commit()
    return RedirectResponse("/transactions", status_code=status.HTTP_302_FOUND)

# -------- AGENT : créer taux --------
@app.get("/rates/new", response_class=HTMLResponse)
def rate_new_get(request: Request, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u: return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    if _role_of(u) != "AGENT": return RedirectResponse("/", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse("rate_new.html", {"request": request, "user": u.nom, "role": _role_of(u), "error": None})

@app.post("/rates/new", response_class=HTMLResponse)
def rate_new_post(
    request: Request,
    from_currency: str = Form(...),
    to_currency: str   = Form(...),
    rate: float        = Form(...),
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    u = _current_user(db, Authorize)
    if not u: return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    if _role_of(u) != "AGENT":
        return templates.TemplateResponse("rate_new.html", {"request": request, "user": u.nom, "role": _role_of(u), "error": "Accès réservé à l'agent."})
    r = TauxChange(from_currency=from_currency.upper(), to_currency=to_currency.upper(), rate=rate)
    db.add(r); db.commit()
    return RedirectResponse("/transactions", status_code=status.HTTP_302_FOUND)

# -------- PAGE LISTE TAUX --------
@app.get("/rates", response_class=HTMLResponse)
def rates_browse(request: Request, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u: return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    rows = db.query(TauxChange).order_by(TauxChange.timestamp.desc()).limit(200).all()
    return templates.TemplateResponse("rates_list.html", {"request": request, "user": u.nom, "role": _role_of(u), "rates": rows})

# -------- SUPERVISEUR : gérer transactions --------
@app.get("/admin/transactions", response_class=HTMLResponse)
def admin_tx(request: Request, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u: return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)
    if _role_of(u) != "SUPERVISEUR": return RedirectResponse("/", status_code=status.HTTP_302_FOUND)
    rows = db.query(Transaction).order_by(Transaction.timestamp.desc()).limit(500).all()
    return templates.TemplateResponse("admin_transactions.html", {"request": request, "user": u.nom, "role": _role_of(u), "rows": rows, "error": None})

@app.post("/admin/transactions/{tx_id}/status")
def admin_tx_status(tx_id: int, new_status: str = Form(...), Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u or _role_of(u) != "SUPERVISEUR": return RedirectResponse("/", status_code=status.HTTP_302_FOUND)
    new_status_norm = _normalize_status_input(new_status)
    ALLOWED = {"EN_ATTENTE", "VALIDEE", "ANNULEE"}
    if new_status_norm not in ALLOWED: return RedirectResponse("/admin/transactions", status_code=status.HTTP_302_FOUND)
    tx = db.query(Transaction).get(tx_id)
    if not tx: return RedirectResponse("/admin/transactions", status_code=status.HTTP_302_FOUND)
    old = _status_code(tx.status)
    db.execute(text('UPDATE "transaction" SET status = :s WHERE id = :id'), {"s": new_status_norm, "id": tx_id})
    _log_status_change(db, tx, old, new_status_norm, u.id)
    db.commit()
    return RedirectResponse("/admin/transactions", status_code=status.HTTP_302_FOUND)

@app.post("/admin/transactions/{tx_id}/delete")
def admin_tx_delete(tx_id: int, Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u or _role_of(u) != "SUPERVISEUR": return RedirectResponse("/", status_code=status.HTTP_302_FOUND)
    db.query(TransactionStatusHistory).filter_by(tx_id=tx_id).delete(synchronize_session=False)
    db.query(Alert).filter_by(tx_id=tx_id).delete(synchronize_session=False)
    tx = db.query(Transaction).get(tx_id)
    if tx: db.delete(tx)
    db.commit()
    return RedirectResponse("/admin/transactions", status_code=status.HTTP_302_FOUND)

# -------- Reçus JSON/PDF (client & superviseur) --------
@app.get("/transactions/id/{tx_id}/receipt")
def tx_receipt_by_id(
    tx_id: int,
    format: str = "json",
    Authorize: AuthJWT = Depends(),
    db: Session = Depends(get_db)
):
    u = _current_user(db, Authorize)
    if not u:
        return RedirectResponse("/login", status_code=status.HTTP_302_FOUND)

    tx = db.query(Transaction).get(tx_id)
    if not tx:
        return JSONResponse({"detail": "Transaction non trouvée"}, status_code=404)
    if not _can_view_tx(u, tx):
        return JSONResponse({"detail": "Non autorisé"}, status_code=403)

    if (format or "").lower() != "pdf":
        data = {
            "transaction_number": tx.transaction_number,
            "amount": tx.amount,
            "currency": tx.currency,
            "service": getattr(tx.service, "value", tx.service),
            "status": getattr(tx.status, "value", tx.status),
            "country": tx.country,
            "timestamp": tx.timestamp.isoformat() if tx.timestamp else None,
            "conversion_rate": tx.conversion_rate,
            "base_currency": getattr(tx, "base_currency", None),
            "amount_converted": getattr(tx, "amount_converted", None),
            "client_id": tx.client_id,
        }
        return JSONResponse(data, status_code=200)

    # --- PDF ---
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    y = 800
    c.setFont("Helvetica-Bold", 14); c.drawString(50, y, f"Reçu — Transaction {tx.transaction_number}"); y -= 30
    c.setFont("Helvetica", 11)
    lines = [
        f"Client ID : {tx.client_id}",
        f"Montant   : {tx.amount:.2f} {tx.currency}",
        f"Service   : {getattr(tx.service,'value',tx.service)}",
        f"Statut    : {getattr(tx.status,'value',tx.status)}",
        f"Pays      : {tx.country or '-'}",
        f"Date/Heure: {tx.timestamp}",
    ]
    if tx.conversion_rate:
        lines += [
            f"Taux appliqué    : {tx.conversion_rate}",
            f"Devise de base   : {getattr(tx,'base_currency','')}",
            f"Montant converti : {getattr(tx,'amount_converted','')}",
        ]
    for s in lines:
        c.drawString(50, y, s); y -= 18
    c.showPage(); c.save(); buffer.seek(0)

    from fastapi.responses import StreamingResponse
    return StreamingResponse(
        buffer, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="receipt_{tx.transaction_number}.pdf"'}
    )

# Diag
@app.get("/me")
def me(Authorize: AuthJWT = Depends(), db: Session = Depends(get_db)):
    u = _current_user(db, Authorize)
    if not u: raise AuthJWTException(status_code=401, message="Non authentifié")
    return {"user": u.nom, "role": _role_of(u)}
