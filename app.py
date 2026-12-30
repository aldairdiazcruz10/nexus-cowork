import os
import re
import secrets
from datetime import datetime, date, time, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, g)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
from werkzeug.middleware.proxy_fix import ProxyFix  # noqa: E402
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)   # Render: enlaces con https
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-cambia-esto")
db_url = os.environ.get("DATABASE_URL", "sqlite:///nexus.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
if db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True, "pool_recycle": 280}
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER"):
    app.config["SESSION_COOKIE_SECURE"] = True

db = SQLAlchemy(app)


# ---------------------------------------------------------------- modelos
class Usuario(db.Model):
    __tablename__ = "usuarios"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    usuario = db.Column(db.String(60), unique=True, nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    rol = db.Column(db.String(20), nullable=False, default="miembro")  # admin | miembro
    activo = db.Column(db.Boolean, nullable=False, default=True)
    creado = db.Column(db.DateTime, default=datetime.utcnow)
    ultimo_acceso = db.Column(db.DateTime)

    def set_password(self, pwd):
        self.password_hash = generate_password_hash(pwd)

    def check_password(self, pwd):
        return check_password_hash(self.password_hash, pwd)

    @property
    def es_admin(self):
        return self.rol == "admin"

    @property
    def es_dueno(self):
        return self.rol == "dueno"

    @property
    def ve_reportes(self):
        return self.rol in ("admin", "dueno")

    @property
    def rol_txt(self):
        return {"admin": "Administrador", "dueno": "Dueño · reportes", "miembro": "Miembro"}.get(self.rol, "Miembro")


class Espacio(db.Model):
    __tablename__ = "espacios"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    tipo = db.Column(db.String(40), nullable=False)  # Escritorio | Sala de reuniones | Oficina privada
    capacidad = db.Column(db.Integer, nullable=False, default=1)
    precio_hora = db.Column(db.Numeric(10, 2), nullable=False, default=0)  # precio por unidad de la modalidad
    modalidad = db.Column(db.String(10), nullable=False, default="hora")  # hora | dia | mes
    precio_dia = db.Column(db.Numeric(10, 2))  # alquiler diario de oficinas que también se alquilan por mes
    descripcion = db.Column(db.String(255))
    activo = db.Column(db.Boolean, nullable=False, default=True)

    @property
    def unidad(self):
        return MODALIDADES.get(self.modalidad, "hora")

    @property
    def reservable(self):
        # las oficinas privadas se alquilan por mes, pero también por día cuando están libres
        return self.modalidad in ("hora", "dia") or self.tipo == "Oficina privada"

    @property
    def alquiler_diario(self):
        return self.modalidad == "mes" and self.tipo == "Oficina privada"

    def precio_sugerido(self, horas):
        if self.alquiler_diario:
            return float(self.precio_dia or 0)
        p = float(self.precio_hora or 0)
        return p * horas if self.modalidad == "hora" else p

    @property
    def precio_txt(self):
        p = float(self.precio_hora or 0)
        return f"S/ {p:,.2f}" if p > 0 else None


class Reserva(db.Model):
    __tablename__ = "reservas"
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=False)
    espacio_id = db.Column(db.Integer, db.ForeignKey("espacios.id"), nullable=False)
    fecha = db.Column(db.Date, nullable=False)
    hora_inicio = db.Column(db.Time, nullable=False)
    hora_fin = db.Column(db.Time, nullable=False)
    estado = db.Column(db.String(20), nullable=False, default="confirmada")  # confirmada | cancelada
    nota = db.Column(db.String(255))
    cliente_id = db.Column(db.Integer, db.ForeignKey("empresas.id"))   # cliente que alquila (recepción)
    monto = db.Column(db.Numeric(10, 2))                               # lo que se cobra
    pagado = db.Column(db.Boolean, nullable=False, default=False)
    metodo = db.Column(db.String(30))
    acceso_token = db.Column(db.String(48), index=True)   # enlace del portal del cliente
    acceso_codigo = db.Column(db.String(8), index=True)   # código corto para escribirlo
    creado = db.Column(db.DateTime, default=datetime.utcnow)

    usuario = db.relationship("Usuario", backref="reservas")
    espacio = db.relationship("Espacio", backref="reservas")
    cliente = db.relationship("Empresa", backref="reservas")

    @property
    def horas(self):
        ini = datetime.combine(self.fecha, self.hora_inicio)
        fin = datetime.combine(self.fecha, self.hora_fin)
        return (fin - ini).seconds / 3600

    @property
    def total(self):
        if self.monto is not None:
            return float(self.monto)
        return self.espacio.precio_sugerido(self.horas)

    @property
    def quien(self):
        return self.cliente.razon_social if self.cliente else self.usuario.nombre

    # ---------- pagos (puede pagarse en partes: adelanto + saldo)
    @property
    def pagado_total(self):
        return round(sum(float(p.monto) for p in self.pagos), 2)

    @property
    def saldo(self):
        return round(max(0.0, (self.total or 0) - self.pagado_total), 2)

    @property
    def estado_pago(self):
        if not self.total:
            return "pagado" if self.pagado_total else "sin_costo"
        if self.saldo <= 0.005:
            return "pagado"
        return "parcial" if self.pagado_total > 0 else "pendiente"

    def sincronizar_pago(self):
        self.pagado = self.estado_pago == "pagado" and bool(self.pagos)
        self.metodo = self.pagos[-1].metodo if self.pagos else None


class ReservaPago(db.Model):
    __tablename__ = "reserva_pagos"
    id = db.Column(db.Integer, primary_key=True)
    reserva_id = db.Column(db.Integer, db.ForeignKey("reservas.id"), nullable=False, index=True)
    monto = db.Column(db.Numeric(10, 2), nullable=False)
    fecha = db.Column(db.Date, nullable=False, default=date.today)   # día en que entró el dinero
    metodo = db.Column(db.String(30))
    nota = db.Column(db.String(255))
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado = db.Column(db.DateTime, default=datetime.now)

    reserva = db.relationship("Reserva", backref=db.backref("pagos", order_by="ReservaPago.id",
                                                            cascade="all, delete-orphan"))


TIPOS_ESPACIO = ["Sala de reuniones", "Auditorio", "Oficina privada", "Oficina virtual",
                 "Escritorio fijo", "Escritorio flex", "Espacio flex", "Zona flex taller", "Convenio"]
MODALIDADES = {"hora": "hora", "dia": "día", "mes": "mes"}

ESPACIOS_NEXUS = [
    # nombre, tipo, capacidad, modalidad, descripción
    ("Sala de reuniones", "Sala de reuniones", 10, "hora", "Sala equipada para 10 personas"),
    ("Auditorio", "Auditorio", 60, "hora", "Eventos, charlas y capacitaciones"),
    ("Oficina privada", "Oficina privada", 4, "mes", "Oficina cerrada para tu equipo"),
    ("Oficina 204", "Oficina privada", 4, "mes", "Oficina privada en el 2.º piso"),
    ("Oficina virtual", "Oficina virtual", 1, "mes", "Domicilio fiscal y recepción de correspondencia"),
    ("Escritorio fijo", "Escritorio fijo", 1, "mes", "Tu escritorio asignado todos los días"),
    ("Escritorio flex", "Escritorio flex", 1, "dia", "Cualquier escritorio libre de la zona compartida"),
    ("Espacio flex", "Espacio flex", 1, "dia", "Acceso a las áreas comunes de trabajo"),
    ("Zona flex taller", "Zona flex taller", 20, "hora", "Área abierta para talleres y dinámicas"),
    ("Convenio", "Convenio", 1, "mes", "Plan para empresas e instituciones en convenio"),
]


# ---------------------------------------------------------------- utilidades
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


def slug(txt):
    import unicodedata
    t = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode().lower()
    return "-".join(t.split())


app.jinja_env.filters["slug"] = slug


@app.before_request
def cargar_usuario_y_csrf():
    g.usuario = None
    uid = session.get("uid")
    if uid:
        u = db.session.get(Usuario, uid)
        if u and u.activo:
            g.usuario = u
        else:
            session.pop("uid", None)
    # el dueño solo ve reportes (y puede cambiar su contraseña o salir)
    if g.usuario and g.usuario.es_dueno and request.endpoint not in (
            "reportes", "reportes_exportar", "perfil", "logout", "static", "login", "error",
            "web", "media_foto", "api_contacto", "cotizacion_publica") and not (request.endpoint or "").startswith("portal"):
        if request.path.startswith("/api/"):
            abort(403)
        return redirect(url_for("reportes"))
    if request.method == "POST":
        token = request.form.get("_csrf") or request.headers.get("X-CSRF")
        if not token or token != session.get("_csrf"):
            abort(400, "Token de seguridad inválido. Recarga la página.")


@app.context_processor
def inyectar():
    return {"yo": g.get("usuario"), "hoy": date.today()}


def login_requerido(f):
    @wraps(f)
    def w(*a, **k):
        if not g.usuario:
            return redirect(url_for("login", next=request.path))
        return f(*a, **k)
    return w


def solo_admin(f):
    @wraps(f)
    @login_requerido
    def w(*a, **k):
        if not g.usuario.es_admin:
            flash("No tienes permiso para entrar a esa sección.", "error")
            return redirect(url_for("panel"))
        return f(*a, **k)
    return w


def parse_hora(s):
    return datetime.strptime(s, "%H:%M").time()


# ---------------------------------------------------------------- autenticación
@app.route("/app")
def inicio():
    if g.usuario and g.usuario.es_dueno:
        return redirect(url_for("reportes"))
    return redirect(url_for("panel" if g.usuario else "login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.usuario:
        return redirect(url_for("panel"))
    identificador = ""
    if request.method == "POST":
        identificador = request.form.get("identificador", "").strip().lower()
        pwd = request.form.get("password", "")
        u = Usuario.query.filter(
            db.or_(db.func.lower(Usuario.email) == identificador,
                   db.func.lower(Usuario.usuario) == identificador)).first()
        if not identificador or not pwd:
            flash("Ingresa tu usuario y contraseña.", "error")
        elif not u or not u.check_password(pwd):
            flash("Usuario o contraseña incorrectos.", "error")
        elif not u.activo:
            flash("Tu cuenta está desactivada. Contacta al administrador.", "error")
        else:
            session.clear()
            session["uid"] = u.id
            session.permanent = bool(request.form.get("recordarme"))
            u.ultimo_acceso = datetime.utcnow()
            db.session.commit()
            nxt = request.args.get("next", "")
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = url_for("reportes") if u.es_dueno else url_for("panel")
            return redirect(nxt)
    return render_template("login.html", identificador=identificador)


@app.route("/recuperar")
def recuperar():
    return render_template("recuperar.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Cerraste sesión correctamente.", "ok")
    return redirect(url_for("login"))


# ---------------------------------------------------------------- panel
def estado_ahora(espacios):
    """Para cada espacio: ¿está ocupado en este momento, libre o tomado por una membresía?"""
    hoy, ahora = date.today(), datetime.now().time()
    res = {}
    rs = Reserva.query.filter(Reserva.fecha == hoy, Reserva.estado == "confirmada").order_by(Reserva.hora_inicio).all()
    con = {b["espacio_id"]: b for b in bloqueos_membresia(hoy, hoy)}
    for e in espacios:
        if e.id in con:
            res[e.id] = ("bloq", "Alquilada por mes", con[e.id]["empresa"] if g.usuario.es_admin else None)
            continue
        delas = [r for r in rs if r.espacio_id == e.id]
        actual = next((r for r in delas if r.hora_inicio <= ahora < r.hora_fin), None)
        if actual:
            fin = actual.hora_fin
            for r in delas:   # reservas seguidas: ocupado hasta que realmente se libere
                if r.hora_inicio <= fin < r.hora_fin:
                    fin = r.hora_fin
            res[e.id] = ("ocupado", f"Ocupado hasta {fin:%H:%M}", actual.quien if g.usuario.es_admin else None)
            continue
        prox = next((r for r in delas if r.hora_inicio > ahora), None)
        if prox:
            res[e.id] = ("pronto", f"Libre hasta {prox.hora_inicio:%H:%M}", None)
        else:
            res[e.id] = ("libre", "Libre", None)
    return res


app.jinja_env.globals["estado_ahora"] = estado_ahora


@app.route("/panel")
@login_requerido
def panel():
    q = Reserva.query.filter(Reserva.estado == "confirmada", Reserva.fecha >= date.today())
    if not g.usuario.es_admin:
        q = q.filter(Reserva.usuario_id == g.usuario.id)
    proximas = q.order_by(Reserva.fecha, Reserva.hora_inicio).limit(6).all()
    reservas_hoy = Reserva.query.filter_by(fecha=date.today(), estado="confirmada")
    stats = {
        "espacios": Espacio.query.filter_by(activo=True).count(),
        "reservas_hoy": reservas_hoy.count() if g.usuario.es_admin
        else reservas_hoy.filter_by(usuario_id=g.usuario.id).count(),
        "proximas": q.count(),
        "usuarios": Usuario.query.filter_by(activo=True).count(),
    }
    if g.usuario.es_admin:
        from membresias import Cuota
        from caja import movimientos_del_dia, resumen_caja
        res = resumen_caja(movimientos_del_dia(date.today()))
        stats["ingreso_alquiler"] = res["por_origen"].get("Alquiler", 0)
        stats["ingreso_membresia"] = res["por_origen"].get("Membresía", 0)
        stats["ingreso_tienda"] = res["por_origen"].get("Tienda", 0)
        stats["ingreso_hoy"] = res["ingresos"]
        stats["efectivo_hoy"] = res["efectivo"] + res["fondo"]
        stats["por_cobrar_hoy"] = sum(r.saldo for r in reservas_hoy.all() if r.cliente_id or r.total)
    ocupados = {r.espacio_id for r in reservas_hoy.all()}
    activos = Espacio.query.filter_by(activo=True).order_by(Espacio.nombre).all()
    espacios = [e for e in activos if e.reservable and not e.alquiler_diario]
    from membresias import Contrato
    con_mes = {c.espacio_id for c in Contrato.query.filter(
        Contrato.cancelado.is_(False), Contrato.fecha_inicio <= date.today(), Contrato.fecha_fin >= date.today()).all()}
    oficinas = [e for e in activos if e.alquiler_diario]
    stats["oficinas_libres"] = sum(1 for e in oficinas if e.id not in con_mes and e.id not in ocupados)
    stats["oficinas_total"] = len(oficinas)
    return render_template("panel.html", proximas=proximas, stats=stats,
                           espacios=espacios, ocupados=ocupados)


# ---------------------------------------------------------------- espacios
@app.route("/espacios")
@login_requerido
def espacios():
    orden = {"hora": 0, "dia": 1, "mes": 2}
    lista = sorted(Espacio.query.all(),
                   key=lambda e: (not e.activo, orden.get(e.modalidad, 3), e.nombre))
    if not g.usuario.es_admin:
        lista = [e for e in lista if e.activo]
    return render_template("espacios.html", espacios=lista, tipos=TIPOS_ESPACIO,
                           modalidades=MODALIDADES)


@app.route("/espacios/guardar", methods=["POST"])
@solo_admin
def espacio_guardar():
    f = request.form
    eid = f.get("id")
    e = db.session.get(Espacio, int(eid)) if eid else Espacio()
    if eid and not e:
        abort(404)
    try:
        e.nombre = f["nombre"].strip()
        e.tipo = f["tipo"] if f["tipo"] in TIPOS_ESPACIO else TIPOS_ESPACIO[0]
        e.capacidad = max(1, int(f.get("capacidad") or 1))
        e.precio_hora = max(0, float(f.get("precio_hora") or 0))
        e.modalidad = f.get("modalidad") if f.get("modalidad") in MODALIDADES else "hora"
        pd = f.get("precio_dia")
        e.precio_dia = max(0, float(pd)) if pd not in (None, "") else None
        e.descripcion = f.get("descripcion", "").strip()[:255]
    except (KeyError, ValueError):
        flash("Revisa los datos del espacio.", "error")
        return redirect(url_for("espacios"))
    if not e.nombre:
        flash("El espacio necesita un nombre.", "error")
        return redirect(url_for("espacios"))
    if not eid:
        db.session.add(e)
    db.session.commit()
    flash("Espacio guardado.", "ok")
    return redirect(url_for("espacios"))


@app.route("/espacios/<int:eid>/estado", methods=["POST"])
@solo_admin
def espacio_estado(eid):
    e = db.session.get(Espacio, eid) or abort(404)
    e.activo = not e.activo
    db.session.commit()
    flash(f"Espacio {'activado' if e.activo else 'desactivado'}.", "ok")
    return redirect(url_for("espacios"))


# ---------------------------------------------------------------- reservas
COLORES_TIPO = {
    "Sala de reuniones": "#E0A800", "Auditorio": "#7C5CE0", "Oficina privada": "#3B78E7",
    "Oficina virtual": "#139C8F", "Escritorio fijo": "#2E9E5B", "Escritorio flex": "#E8710A",
    "Espacio flex": "#D6457E", "Zona flex taller": "#D93A3A", "Convenio": "#5F6368",
}


def espacios_reservables():
    return [e for e in Espacio.query.filter_by(activo=True).order_by(Espacio.nombre).all()
            if e.reservable]


def validar_reserva(espacio, fecha, ini, fin, excluir_id=None, ya_empezo=False):
    """Devuelve un mensaje de error o None si la reserva es válida."""
    if not espacio or not espacio.activo:
        return "Ese espacio no está disponible."
    if not espacio.reservable:
        return f"{espacio.nombre} es un plan mensual y no se reserva por horario."
    if fin <= ini:
        return "La hora de fin debe ser posterior a la de inicio."
    from web import horario
    h_ini, h_fin, domingo = horario()
    if ini < time(h_ini) or fin > time(h_fin):
        return f"El horario de atención es de {h_ini:02d}:00 a {h_fin:02d}:00."
    if fecha.weekday() == 6 and not domingo:
        return "Los domingos el cowork está cerrado."
    if not ya_empezo and datetime.combine(fecha, ini) < datetime.now() - timedelta(minutes=5):
        return "No puedes reservar en una fecha u hora que ya pasó."
    q = Reserva.query.filter(
        Reserva.espacio_id == espacio.id, Reserva.fecha == fecha,
        Reserva.estado == "confirmada",
        Reserva.hora_inicio < fin, Reserva.hora_fin > ini)
    if excluir_id:
        q = q.filter(Reserva.id != excluir_id)
    choque = q.first()
    if choque:
        return (f"{espacio.nombre} ya está reservado de "
                f"{choque.hora_inicio:%H:%M} a {choque.hora_fin:%H:%M} ese día.")
    if espacio.alquiler_diario:
        from membresias import Contrato
        con = Contrato.query.filter(
            Contrato.espacio_id == espacio.id, Contrato.fecha_inicio <= fecha, Contrato.fecha_fin >= fecha,
            db.or_(Contrato.cancelado.is_(False), Contrato.fecha_cancelacion > fecha)).first()
        if con:
            return (f"{espacio.nombre} está alquilada por mes a {con.empresa.razon_social} "
                    f"hasta el {con.fecha_fin:%d/%m/%Y}.")
    return None



METODOS_PAGO = ["Efectivo", "Yape / Plin", "Transferencia", "Tarjeta", "Depósito"]


ESTADOS_PAGO = {"pagado": ("Pagado", "ok"), "parcial": ("Pago parcial", "am"),
                "pendiente": ("Sin pagar", "no"), "sin_costo": ("Sin costo", "gris")}
app.jinja_env.globals["ESTADOS_PAGO"] = ESTADOS_PAGO
app.jinja_env.globals["metodos_pago"] = METODOS_PAGO


def registrar_pago(r, monto, metodo=None, fecha=None, nota=None):
    """Agrega un pago (adelanto o saldo). Devuelve un mensaje de error o None."""
    try:
        monto = round(float(monto), 2)
    except (TypeError, ValueError):
        return "Escribe un monto válido."
    if monto <= 0:
        return "El monto del pago debe ser mayor a cero."
    if r.total and monto > r.saldo + 0.005:
        return f"El pago (S/ {monto:,.2f}) supera el saldo pendiente (S/ {r.saldo:,.2f})."
    r.pagos.append(ReservaPago(monto=monto, metodo=metodo if metodo in METODOS_PAGO else None,
                               fecha=fecha or date.today(), nota=(nota or "").strip()[:255] or None,
                               usuario_id=g.usuario.id if g.get("usuario") else None))
    r.sincronizar_pago()
    return None


def aplicar_cobro(r, d):
    """Monto total y, si viene, un pago (adelanto o completo). Devuelve error o None."""
    if "monto" in d:
        try:
            nuevo = max(0.0, float(d["monto"])) if d["monto"] not in (None, "") else None
        except (TypeError, ValueError):
            return "Escribe un monto válido."
        if nuevo is not None and nuevo + 0.005 < r.pagado_total:
            return f"El total no puede ser menor a lo ya pagado (S/ {r.pagado_total:,.2f})."
        r.monto = nuevo
    pago = d.get("pago")
    if isinstance(pago, dict) and pago.get("monto") not in (None, "", 0, "0"):
        return registrar_pago(r, pago.get("monto"), pago.get("metodo"))
    if d.get("pagado") is True and r.saldo > 0:      # compatibilidad: "pagado" = paga todo el saldo
        return registrar_pago(r, r.saldo, d.get("metodo"))
    r.sincronizar_pago()
    return None


def leer_datos_reserva(d):
    espacio = db.session.get(Espacio, int(d["espacio_id"]))
    fecha = datetime.strptime(d["fecha"], "%Y-%m-%d").date()
    return espacio, fecha, parse_hora(d["hora_inicio"]), parse_hora(d["hora_fin"])


def acceso_json(r):
    from portal import acceso_estado
    if not r.acceso_token:
        return None
    url = url_for("portal_entrar", token=r.acceso_token, _external=True)
    est = acceso_estado(r)
    tel = r.cliente.telefono if r.cliente else None
    from web import wa_link
    msg = (f"Hola {r.quien.split(' ')[0]} 👋, tu reserva en Nexus Cowork está confirmada: {r.espacio.nombre}, "
           f"{r.fecha:%d/%m/%Y} de {r.hora_inicio:%H:%M} a {r.hora_fin:%H:%M}.\n\n"
           f"Durante tu reserva puedes ver el Wi-Fi y pedirnos bebidas, impresiones o ayuda aquí:\n{url}\n"
           f"Código de acceso: {r.acceso_codigo}")
    return {"url": url, "codigo": r.acceso_codigo, "estado": est[0], "estado_txt": est[1],
            "whatsapp": wa_link(tel, msg) if tel else None, "mensaje": msg}


def reserva_json(r):
    from clientes import cliente_json
    propia = r.usuario_id == g.usuario.id and not r.cliente_id
    admin = g.usuario.es_admin
    ver_todo = propia or admin or r.usuario_id == g.usuario.id
    return {
        "id": r.id, "fecha": r.fecha.isoformat(),
        "inicio": r.hora_inicio.strftime("%H:%M"), "fin": r.hora_fin.strftime("%H:%M"),
        "espacio_id": r.espacio_id, "espacio": r.espacio.nombre, "tipo": r.espacio.tipo,
        "color": COLORES_TIPO.get(r.espacio.tipo, "#5F6368"),
        "cliente": r.quien if ver_todo else None,
        "cliente_data": cliente_json(r.cliente) if (admin and r.cliente) else None,
        "documento": f"{r.cliente.tipo_doc} {r.cliente.ruc}" if (admin and r.cliente) else None,
        "nota": r.nota if ver_todo else None,
        "total": round(r.total, 2) if ver_todo else None,
        "monto": float(r.monto) if (admin and r.monto is not None) else None,
        "pagado": r.pagado if ver_todo else None, "metodo": r.metodo if admin else None,
        "estado_pago": r.estado_pago if admin else None,
        "pagado_total": r.pagado_total if admin else None, "saldo": r.saldo if admin else None,
        "pagos": [{"id": p.id, "monto": float(p.monto), "fecha": p.fecha.strftime("%d/%m/%Y"), "metodo": p.metodo}
                  for p in r.pagos] if admin else None,
        "acceso": acceso_json(r) if admin else None,
        "propia": propia, "editable": ver_todo,
        "titulo": (r.quien if admin and not propia else ("Mi reserva" if ver_todo else "Reservado")),
    }


@app.route("/reservas")
@login_requerido
def reservas():
    espacios = sorted(espacios_reservables(), key=lambda e: (e.alquiler_diario, e.nombre))
    datos_esp = [{"id": e.id, "nombre": e.nombre, "tipo": e.tipo, "capacidad": e.capacidad,
                  "modalidad": "oficina" if e.alquiler_diario else e.modalidad,
                  "precio": float((e.precio_dia if e.alquiler_diario else e.precio_hora) or 0),
                  "color": COLORES_TIPO.get(e.tipo, "#5F6368")} for e in espacios]
    # un espacio con membresía vigente no se puede abrir para reservar, ni con el enlace directo
    pedido = request.args.get("espacio", type=int)
    if pedido and request.args.get("crear") == "1":
        hoy = date.today()
        b = next((b for b in bloqueos_membresia(hoy, hoy) if b["espacio_id"] == pedido), None)
        if b:
            flash("Esa oficina está alquilada por mes y no se puede reservar.", "error")
            return redirect(url_for("espacios"))
    cliente_sel, contacto_sel = None, None
    if g.usuario.es_admin and request.args.get("contacto", type=int):
        from web import ContactoWeb
        from clientes import Empresa, cliente_json
        c = db.session.get(ContactoWeb, request.args.get("contacto", type=int))
        if c:
            dig = re.sub(r"\D", "", c.telefono or "")[-9:]
            existente = next((e for e in Empresa.query.filter(Empresa.telefono.isnot(None)).all()
                              if dig and re.sub(r"\D", "", e.telefono or "").endswith(dig)), None)
            if existente:
                cliente_sel = cliente_json(existente, detalle=True)
            contacto_sel = {"id": c.id, "nombre": c.nombre, "telefono": c.telefono, "empresa": c.empresa,
                            "servicio": c.servicio, "mensaje": c.mensaje}
    if g.usuario.es_admin and request.args.get("cliente", type=int):
        from clientes import Empresa, cliente_json
        cli = db.session.get(Empresa, request.args.get("cliente", type=int))
        cliente_sel = cliente_json(cli, detalle=True) if cli else None
    from web import horario
    h_ini, h_fin, domingo = horario()
    return render_template("calendario.html", espacios=datos_esp, metodos=METODOS_PAGO, cliente_sel=cliente_sel,
                           contacto_sel=contacto_sel,
                           h_ini=h_ini, h_fin=h_fin, domingo=domingo,
                           espacio_sel=request.args.get("espacio", type=int),
                           crear=request.args.get("crear") == "1")


@app.route("/reservas/lista")
@login_requerido
def reservas_lista():
    filtro = request.args.get("ver", "proximas")
    if filtro == "hoy" and g.usuario.es_admin:   # la caja ahora tiene su propia página
        return redirect(url_for("caja", dia=request.args.get("dia") or None))
    q = Reserva.query
    if not g.usuario.es_admin:
        q = q.filter(Reserva.usuario_id == g.usuario.id)
        if filtro == "hoy":
            filtro = "proximas"
    caja, dia = None, date.today()
    if filtro == "hoy":
        try:
            dia = datetime.strptime(request.args.get("dia", ""), "%Y-%m-%d").date()
        except ValueError:
            dia = date.today()
        q = q.filter(Reserva.fecha == dia, Reserva.estado == "confirmada").order_by(Reserva.hora_inicio)
        lista = q.all()
        from membresias import Cuota
        cuotas = Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago == dia).all()
        pagos = ReservaPago.query.filter(ReservaPago.fecha == dia).order_by(ReservaPago.id).all()
        caja = {
            "cobrado": sum(float(p.monto) for p in pagos),
            "por_cobrar": sum(r.saldo for r in lista if r.cliente_id or r.total),
            "membresias": sum(float(c.monto_pagado or c.monto) for c in cuotas),
            "cuotas": cuotas, "pagos": pagos,
        }
        por_metodo = {}
        for p in pagos:
            por_metodo[p.metodo or "Sin indicar"] = por_metodo.get(p.metodo or "Sin indicar", 0) + float(p.monto)
        for c in cuotas:
            por_metodo[c.metodo or "Sin indicar"] = por_metodo.get(c.metodo or "Sin indicar", 0) + float(c.monto_pagado or c.monto)
        caja["por_metodo"] = sorted(por_metodo.items(), key=lambda x: -x[1])
    elif filtro == "proximas":
        lista = q.filter(Reserva.fecha >= date.today(), Reserva.estado == "confirmada") \
            .order_by(Reserva.fecha, Reserva.hora_inicio).limit(300).all()
    else:
        lista = q.order_by(Reserva.fecha.desc(), Reserva.hora_inicio.desc()).limit(300).all()
    return render_template("reservas.html", reservas=lista, filtro=filtro, caja=caja, dia=dia,
                           metodos=METODOS_PAGO, timedelta=timedelta)


@app.route("/api/reservas")
@login_requerido
def api_reservas():
    try:
        desde = datetime.strptime(request.args["desde"], "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args["hasta"], "%Y-%m-%d").date()
    except (KeyError, ValueError):
        return {"error": "Rango de fechas inválido."}, 400
    if (hasta - desde).days > 62:
        return {"error": "Rango demasiado amplio."}, 400
    lista = Reserva.query.filter(Reserva.fecha >= desde, Reserva.fecha <= hasta,
                                 Reserva.estado == "confirmada") \
        .order_by(Reserva.fecha, Reserva.hora_inicio).all()
    return {"reservas": [reserva_json(r) for r in lista], "bloqueos": bloqueos_membresia(desde, hasta)}


def bloqueos_membresia(desde, hasta):
    """Oficinas tomadas por una membresía en el rango: no se pueden alquilar por día."""
    from membresias import Contrato
    q = Contrato.query.filter(Contrato.fecha_inicio <= hasta, Contrato.fecha_fin >= desde,
                              db.or_(Contrato.cancelado.is_(False), Contrato.fecha_cancelacion > desde))
    res = []
    for c in q.all():
        if not c.espacio.alquiler_diario:
            continue
        fin = min(c.fecha_fin, c.fecha_cancelacion - timedelta(days=1)) if c.cancelado and c.fecha_cancelacion else c.fecha_fin
        res.append({"espacio_id": c.espacio_id, "desde": c.fecha_inicio.isoformat(), "hasta": fin.isoformat(),
                    "empresa": c.empresa.razon_social if g.usuario.es_admin else "Membresía",
                    "contrato_id": c.id if g.usuario.es_admin else None})
    return res


@app.route("/api/disponibilidad")
@login_requerido
def api_disponibilidad():
    """Estado de cada espacio para una fecha y horario: libre, ocupado o con membresía."""
    try:
        fecha = datetime.strptime(request.args["fecha"], "%Y-%m-%d").date()
        ini, fin = parse_hora(request.args["inicio"]), parse_hora(request.args["fin"])
    except (KeyError, ValueError):
        return {"error": "Fecha u horario inválido."}, 400
    excluir = request.args.get("excluir", type=int)
    res = {}
    bloq = {b["espacio_id"]: b for b in bloqueos_membresia(fecha, fecha)}
    choques = Reserva.query.filter(Reserva.fecha == fecha, Reserva.estado == "confirmada",
                                   Reserva.hora_inicio < fin, Reserva.hora_fin > ini)
    if excluir:
        choques = choques.filter(Reserva.id != excluir)
    por_espacio = {}
    for r in choques.order_by(Reserva.hora_inicio).all():
        por_espacio.setdefault(r.espacio_id, []).append(r)
    for e in espacios_reservables():
        if e.id in bloq:
            res[e.id] = {"estado": "membresia", "motivo": f"Alquilada por mes{' a ' + bloq[e.id]['empresa'] if g.usuario.es_admin else ''}"}
        elif e.id in por_espacio:
            rs = por_espacio[e.id]
            quien = f" ({rs[0].quien})" if g.usuario.es_admin else ""
            res[e.id] = {"estado": "ocupado",
                         "motivo": f"Ocupado {rs[0].hora_inicio:%H:%M}–{rs[-1].hora_fin:%H:%M}{quien}"}
        else:
            res[e.id] = {"estado": "libre", "motivo": ""}
    return {"espacios": res}


@app.route("/api/reservas", methods=["POST"])
@login_requerido
def api_reserva_crear():
    d = request.get_json(silent=True) or {}
    try:
        espacio, fecha, ini, fin = leer_datos_reserva(d)
    except (KeyError, ValueError, TypeError):
        return {"error": "Completa espacio, fecha y horario."}, 400
    error = validar_reserva(espacio, fecha, ini, fin)
    if error:
        return {"error": error}, 409
    cliente = None
    if g.usuario.es_admin:
        from clientes import obtener_cliente
        cliente, err = obtener_cliente(d, requerido=False)
        if err:
            db.session.rollback()
            return {"error": err}, 400
    r = Reserva(usuario_id=g.usuario.id, espacio_id=espacio.id, fecha=fecha, hora_inicio=ini,
                hora_fin=fin, nota=(d.get("nota") or "").strip()[:255],
                cliente_id=cliente.id if cliente else None)
    db.session.add(r)
    if g.usuario.es_admin:
        err = aplicar_cobro(r, d)
        if err:
            db.session.rollback()
            return {"error": err}, 400
    from portal import asegurar_acceso
    asegurar_acceso(r)
    db.session.commit()
    return {"reserva": reserva_json(r)}, 201


@app.route("/api/reservas/<int:rid>", methods=["POST"])
@login_requerido
def api_reserva_editar(rid):
    r = db.session.get(Reserva, rid)
    if not r or r.estado != "confirmada":
        return {"error": "La reserva no existe."}, 404
    if r.usuario_id != g.usuario.id and not g.usuario.es_admin:
        return {"error": "No puedes modificar esta reserva."}, 403
    d = request.get_json(silent=True) or {}
    base = {"espacio_id": r.espacio_id, "fecha": r.fecha.isoformat(),
            "hora_inicio": r.hora_inicio.strftime("%H:%M"), "hora_fin": r.hora_fin.strftime("%H:%M")}
    base.update({k: d[k] for k in base if d.get(k)})
    try:
        espacio, fecha, ini, fin = leer_datos_reserva(base)
    except (KeyError, ValueError, TypeError):
        return {"error": "Datos inválidos."}, 400
    movio = (espacio.id, fecha, ini, fin) != (r.espacio_id, r.fecha, r.hora_inicio, r.hora_fin)
    # si solo cambian cliente, cobro o nota (p. ej. cobrar una reserva que ya pasó) no se revalida el horario
    error = validar_reserva(espacio, fecha, ini, fin, excluir_id=r.id) if movio else None
    if error:
        return {"error": error}, 409
    # si se cobraba la tarifa normal y cambia la duración o el espacio, el total se recalcula
    # (nunca por debajo de lo ya pagado); los montos puestos a mano se respetan
    if movio and "monto" not in d and r.monto is not None \
            and abs(float(r.monto) - r.espacio.precio_sugerido(r.horas)) < 0.01:
        horas = (datetime.combine(fecha, fin) - datetime.combine(fecha, ini)).seconds / 3600
        r.monto = max(round(espacio.precio_sugerido(horas), 2), r.pagado_total)
    r.espacio_id, r.fecha, r.hora_inicio, r.hora_fin = espacio.id, fecha, ini, fin
    if "nota" in d:
        r.nota = (d.get("nota") or "").strip()[:255]
    if g.usuario.es_admin:
        if d.get("cliente_id") or d.get("cliente_nuevo"):
            from clientes import obtener_cliente
            cliente, err = obtener_cliente(d)
            if err:
                db.session.rollback()
                return {"error": err}, 400
            r.cliente_id = cliente.id
        elif "cliente_id" in d and d["cliente_id"] is None:
            r.cliente_id = None
        err = aplicar_cobro(r, d)
        if err:
            db.session.rollback()
            return {"error": err}, 400
    from portal import asegurar_acceso
    asegurar_acceso(r)
    db.session.commit()
    db.session.refresh(r)
    return {"reserva": reserva_json(r)}


@app.route("/api/reservas/<int:rid>")
@login_requerido
def api_reserva_ver(rid):
    r = db.session.get(Reserva, rid)
    if not r:
        return {"error": "La reserva no existe."}, 404
    if r.usuario_id != g.usuario.id and not g.usuario.es_admin:
        return {"error": "No puedes ver esta reserva."}, 403
    return {"reserva": reserva_json(r)}


@app.route("/api/reservas/<int:rid>/ampliar", methods=["POST"])
@solo_admin
def api_reserva_ampliar(rid):
    """Extiende la hora de fin (aunque la reserva ya haya empezado) y suma el costo extra al total."""
    r = db.session.get(Reserva, rid)
    if not r or r.estado != "confirmada":
        return {"error": "La reserva no existe o está cancelada."}, 404
    if r.fecha < date.today():
        return {"error": "Solo se pueden ampliar reservas de hoy o futuras."}, 409
    d = request.get_json(silent=True) or {}
    try:
        fin = parse_hora(d["hora_fin"])
        extra = round(float(d.get("extra") or 0), 2)
    except (KeyError, ValueError, TypeError):
        return {"error": "Revisa la nueva hora de fin y el costo extra."}, 400
    if not 0 <= extra < 1_000_000:
        return {"error": "Escribe un costo extra válido."}, 400
    if fin <= r.hora_fin:
        return {"error": f"La nueva hora debe ser después de las {r.hora_fin:%H:%M}."}, 400
    error = validar_reserva(r.espacio, r.fecha, r.hora_inicio, fin, excluir_id=r.id, ya_empezo=True)
    if error:
        return {"error": error}, 409
    r.monto = round((r.total or 0) + extra, 2)
    r.hora_fin = fin
    r.sincronizar_pago()
    db.session.commit()
    db.session.refresh(r)
    return {"reserva": reserva_json(r)}


@app.route("/api/reservas/<int:rid>/pagos", methods=["POST"])
@solo_admin
def api_reserva_pago(rid):
    r = db.session.get(Reserva, rid)
    if not r or r.estado != "confirmada":
        return {"error": "La reserva no existe o está cancelada."}, 404
    d = request.get_json(silent=True) or {}
    try:
        fecha = datetime.strptime(d["fecha"], "%Y-%m-%d").date() if d.get("fecha") else date.today()
    except ValueError:
        return {"error": "Fecha de pago inválida."}, 400
    err = registrar_pago(r, d.get("monto"), d.get("metodo"), fecha, d.get("nota"))
    if err:
        db.session.rollback()
        return {"error": err}, 400
    db.session.commit()
    return {"reserva": reserva_json(r)}


@app.route("/api/reservas/<int:rid>/pagos/<int:pid>/anular", methods=["POST"])
@solo_admin
def api_reserva_pago_anular(rid, pid):
    p = db.session.get(ReservaPago, pid)
    if not p or p.reserva_id != rid:
        return {"error": "Ese pago no existe."}, 404
    r = p.reserva
    r.pagos.remove(p)
    r.sincronizar_pago()
    db.session.commit()
    return {"reserva": reserva_json(r)}


@app.route("/api/reservas/<int:rid>/cancelar", methods=["POST"])
@login_requerido
def api_reserva_cancelar(rid):
    r = db.session.get(Reserva, rid)
    if not r:
        return {"error": "La reserva no existe."}, 404
    if r.usuario_id != g.usuario.id and not g.usuario.es_admin:
        return {"error": "No puedes cancelar esta reserva."}, 403
    r.estado = "cancelada"
    db.session.commit()
    return {"ok": True}


@app.route("/reservas/<int:rid>/cancelar", methods=["POST"])
@login_requerido
def reserva_cancelar(rid):
    r = db.session.get(Reserva, rid) or abort(404)
    if r.usuario_id != g.usuario.id and not g.usuario.es_admin:
        abort(403)
    r.estado = "cancelada"
    db.session.commit()
    flash("Reserva cancelada.", "ok")
    return redirect(request.referrer or url_for("reservas_lista"))


# ---------------------------------------------------------------- usuarios
@app.route("/usuarios")
@solo_admin
def usuarios():
    lista = Usuario.query.order_by(Usuario.activo.desc(), Usuario.nombre).all()
    return render_template("usuarios.html", usuarios=lista)


@app.route("/usuarios/guardar", methods=["POST"])
@solo_admin
def usuario_guardar():
    f = request.form
    uid = f.get("id")
    u = db.session.get(Usuario, int(uid)) if uid else Usuario()
    if uid and not u:
        abort(404)
    nombre = f.get("nombre", "").strip()
    usuario = f.get("usuario", "").strip().lower()
    email = f.get("email", "").strip().lower()
    pwd = f.get("password", "")
    rol = f.get("rol") if f.get("rol") in ("admin", "dueno", "miembro") else "miembro"
    if not nombre or not usuario or "@" not in email:
        flash("Nombre, usuario y un correo válido son obligatorios.", "error")
        return redirect(url_for("usuarios"))
    if not uid and len(pwd) < 8:
        flash("La contraseña debe tener al menos 8 caracteres.", "error")
        return redirect(url_for("usuarios"))
    if pwd and len(pwd) < 8:
        flash("La nueva contraseña debe tener al menos 8 caracteres.", "error")
        return redirect(url_for("usuarios"))
    dup = Usuario.query.filter(db.or_(Usuario.usuario == usuario, Usuario.email == email),
                               Usuario.id != (u.id or 0)).first()
    if dup:
        flash("Ya existe otro usuario con ese nombre de usuario o correo.", "error")
        return redirect(url_for("usuarios"))
    if u.id == g.usuario.id and rol != "admin":
        flash("No puedes quitarte a ti mismo el rol de administrador.", "error")
        return redirect(url_for("usuarios"))
    u.nombre, u.usuario, u.email, u.rol = nombre, usuario, email, rol
    if pwd:
        u.set_password(pwd)
    if not uid:
        db.session.add(u)
    db.session.commit()
    flash("Usuario guardado.", "ok")
    return redirect(url_for("usuarios"))


@app.route("/usuarios/<int:uid>/estado", methods=["POST"])
@solo_admin
def usuario_estado(uid):
    u = db.session.get(Usuario, uid) or abort(404)
    if u.id == g.usuario.id:
        flash("No puedes desactivar tu propia cuenta.", "error")
    else:
        u.activo = not u.activo
        db.session.commit()
        flash(f"Usuario {'activado' if u.activo else 'desactivado'}.", "ok")
    return redirect(url_for("usuarios"))


@app.route("/perfil", methods=["GET", "POST"])
@login_requerido
def perfil():
    if request.method == "POST":
        actual = request.form.get("actual", "")
        nueva = request.form.get("nueva", "")
        if not g.usuario.check_password(actual):
            flash("La contraseña actual no es correcta.", "error")
        elif len(nueva) < 8:
            flash("La nueva contraseña debe tener al menos 8 caracteres.", "error")
        elif nueva != request.form.get("repetir", ""):
            flash("Las contraseñas no coinciden.", "error")
        else:
            g.usuario.set_password(nueva)
            db.session.commit()
            flash("Contraseña actualizada.", "ok")
        return redirect(url_for("perfil"))
    return render_template("perfil.html")


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def error(e):
    return render_template("error.html", e=e), e.code


# ---------------------------------------------------------------- arranque
def inicializar():
    with app.app_context():
        db.create_all()
        if db.engine.dialect.name == "postgresql":
            for sql in [
                "ALTER TABLE espacios ADD COLUMN IF NOT EXISTS modalidad VARCHAR(10) NOT NULL DEFAULT 'hora'",
                "ALTER TABLE espacios ADD COLUMN IF NOT EXISTS precio_dia NUMERIC(10,2)",
                "ALTER TABLE empresas ADD COLUMN IF NOT EXISTS tipo_doc VARCHAR(5) NOT NULL DEFAULT 'RUC'",
                "ALTER TABLE empresas ALTER COLUMN ruc TYPE VARCHAR(15)",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES empresas(id)",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS monto NUMERIC(10,2)",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS pagado BOOLEAN NOT NULL DEFAULT false",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS metodo VARCHAR(30)",
                "ALTER TABLE venta_items ADD COLUMN IF NOT EXISTS costo NUMERIC(10,2)",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS acceso_token VARCHAR(48)",
                "ALTER TABLE reservas ADD COLUMN IF NOT EXISTS acceso_codigo VARCHAR(8)",
            ]:
                db.session.execute(db.text(sql))
            db.session.commit()
        # reservas marcadas como pagadas antes de existir los pagos en partes → un pago por el total
        for r in Reserva.query.filter(Reserva.pagado.is_(True)).all():
            if not r.pagos and r.total:
                r.pagos.append(ReservaPago(monto=r.total, metodo=r.metodo, fecha=r.fecha))
        db.session.commit()
        if not Usuario.query.first():
            admin = Usuario(nombre="Administrador",
                            usuario=os.environ.get("ADMIN_USER", "admin"),
                            email=os.environ.get("ADMIN_EMAIL", "admin@nexuscowork.com").lower(),
                            rol="admin")
            admin.set_password(os.environ.get("ADMIN_PASSWORD", "admin12345"))
            db.session.add(admin)
        if not Espacio.query.first():
            db.session.add_all([Espacio(nombre=n, tipo=t, capacidad=c, modalidad=m, descripcion=d)
                                for n, t, c, m, d in ESPACIOS_NEXUS])
        db.session.commit()
        from portal import mantenimiento
        mantenimiento()


import clientes  # noqa: E402,F401  (directorio de clientes)
import membresias  # noqa: E402,F401  (registra rutas y tablas de membresías)
import tienda  # noqa: E402,F401  (productos, stock y ventas)
import caja  # noqa: E402,F401  (caja del día y caja chica)
import cotizaciones  # noqa: E402,F401  (cotizaciones y paquetes a medida)
import web  # noqa: E402,F401  (página pública, ajustes, fotos)
import portal  # noqa: E402,F401  (portal del cliente y solicitudes)
import reportes  # noqa: E402,F401  (reportes para el dueño)

inicializar()

if __name__ == "__main__":
    app.run(debug=True)
