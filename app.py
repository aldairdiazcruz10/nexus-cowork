import os
import secrets
from datetime import datetime, date, time, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, g)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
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


class Espacio(db.Model):
    __tablename__ = "espacios"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    tipo = db.Column(db.String(40), nullable=False)  # Escritorio | Sala de reuniones | Oficina privada
    capacidad = db.Column(db.Integer, nullable=False, default=1)
    precio_hora = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    descripcion = db.Column(db.String(255))
    activo = db.Column(db.Boolean, nullable=False, default=True)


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
    creado = db.Column(db.DateTime, default=datetime.utcnow)

    usuario = db.relationship("Usuario", backref="reservas")
    espacio = db.relationship("Espacio", backref="reservas")

    @property
    def horas(self):
        ini = datetime.combine(self.fecha, self.hora_inicio)
        fin = datetime.combine(self.fecha, self.hora_fin)
        return (fin - ini).seconds / 3600

    @property
    def total(self):
        return float(self.espacio.precio_hora) * self.horas


TIPOS_ESPACIO = ["Escritorio", "Sala de reuniones", "Oficina privada"]


# ---------------------------------------------------------------- utilidades
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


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
    if request.method == "POST":
        token = request.form.get("_csrf")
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
@app.route("/")
def inicio():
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
                nxt = url_for("panel")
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
    ocupados = {r.espacio_id for r in reservas_hoy.all()}
    espacios = Espacio.query.filter_by(activo=True).order_by(Espacio.tipo, Espacio.nombre).all()
    return render_template("panel.html", proximas=proximas, stats=stats,
                           espacios=espacios, ocupados=ocupados)


# ---------------------------------------------------------------- espacios
@app.route("/espacios")
@login_requerido
def espacios():
    lista = Espacio.query.order_by(Espacio.activo.desc(), Espacio.tipo, Espacio.nombre).all()
    if not g.usuario.es_admin:
        lista = [e for e in lista if e.activo]
    return render_template("espacios.html", espacios=lista, tipos=TIPOS_ESPACIO)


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
@app.route("/reservas")
@login_requerido
def reservas():
    filtro = request.args.get("ver", "proximas")
    q = Reserva.query
    if not g.usuario.es_admin:
        q = q.filter(Reserva.usuario_id == g.usuario.id)
    if filtro == "proximas":
        q = q.filter(Reserva.fecha >= date.today(), Reserva.estado == "confirmada")
        q = q.order_by(Reserva.fecha, Reserva.hora_inicio)
    else:
        q = q.order_by(Reserva.fecha.desc(), Reserva.hora_inicio.desc())
    lista = q.limit(300).all()
    espacios = Espacio.query.filter_by(activo=True).order_by(Espacio.tipo, Espacio.nombre).all()
    usuarios = Usuario.query.filter_by(activo=True).order_by(Usuario.nombre).all() \
        if g.usuario.es_admin else []
    return render_template("reservas.html", reservas=lista, espacios=espacios,
                           usuarios=usuarios, filtro=filtro,
                           espacio_sel=request.args.get("espacio", type=int))


@app.route("/reservas/nueva", methods=["POST"])
@login_requerido
def reserva_nueva():
    f = request.form
    try:
        espacio = db.session.get(Espacio, int(f["espacio_id"]))
        fecha = datetime.strptime(f["fecha"], "%Y-%m-%d").date()
        ini, fin = parse_hora(f["hora_inicio"]), parse_hora(f["hora_fin"])
    except (KeyError, ValueError, TypeError):
        flash("Completa espacio, fecha y horario.", "error")
        return redirect(url_for("reservas"))
    uid = g.usuario.id
    if g.usuario.es_admin and f.get("usuario_id"):
        uid = int(f["usuario_id"])
    if not espacio or not espacio.activo:
        flash("Ese espacio no está disponible.", "error")
    elif fecha < date.today():
        flash("No puedes reservar en una fecha pasada.", "error")
    elif fin <= ini:
        flash("La hora de fin debe ser posterior a la de inicio.", "error")
    elif ini < time(7) or fin > time(22):
        flash("El horario de atención es de 07:00 a 22:00.", "error")
    else:
        choque = Reserva.query.filter(
            Reserva.espacio_id == espacio.id, Reserva.fecha == fecha,
            Reserva.estado == "confirmada",
            Reserva.hora_inicio < fin, Reserva.hora_fin > ini).first()
        if choque:
            flash(f"{espacio.nombre} ya está reservado de "
                  f"{choque.hora_inicio:%H:%M} a {choque.hora_fin:%H:%M} ese día.", "error")
        else:
            db.session.add(Reserva(usuario_id=uid, espacio_id=espacio.id, fecha=fecha,
                                   hora_inicio=ini, hora_fin=fin,
                                   nota=f.get("nota", "").strip()[:255]))
            db.session.commit()
            flash("Reserva confirmada.", "ok")
    return redirect(url_for("reservas"))


@app.route("/reservas/<int:rid>/cancelar", methods=["POST"])
@login_requerido
def reserva_cancelar(rid):
    r = db.session.get(Reserva, rid) or abort(404)
    if r.usuario_id != g.usuario.id and not g.usuario.es_admin:
        abort(403)
    r.estado = "cancelada"
    db.session.commit()
    flash("Reserva cancelada.", "ok")
    return redirect(request.referrer or url_for("reservas"))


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
    rol = "admin" if f.get("rol") == "admin" else "miembro"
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
        if not Usuario.query.first():
            admin = Usuario(nombre="Administrador",
                            usuario=os.environ.get("ADMIN_USER", "admin"),
                            email=os.environ.get("ADMIN_EMAIL", "admin@nexuscowork.com").lower(),
                            rol="admin")
            admin.set_password(os.environ.get("ADMIN_PASSWORD", "admin12345"))
            db.session.add(admin)
        if not Espacio.query.first():
            db.session.add_all([
                Espacio(nombre="Escritorio Flex 01", tipo="Escritorio", capacidad=1, precio_hora=8,
                        descripcion="Zona abierta, junto a la ventana"),
                Espacio(nombre="Escritorio Flex 02", tipo="Escritorio", capacidad=1, precio_hora=8,
                        descripcion="Zona abierta"),
                Espacio(nombre="Sala Conecta", tipo="Sala de reuniones", capacidad=8, precio_hora=45,
                        descripcion="TV 55\", pizarra y videoconferencia"),
                Espacio(nombre="Sala Crece", tipo="Sala de reuniones", capacidad=4, precio_hora=30,
                        descripcion="Ideal para entrevistas y llamadas"),
                Espacio(nombre="Oficina Privada A", tipo="Oficina privada", capacidad=4, precio_hora=60,
                        descripcion="Con llave y almacenamiento"),
            ])
        db.session.commit()


inicializar()

if __name__ == "__main__":
    app.run(debug=True)
