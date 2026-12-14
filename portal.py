"""Portal del cliente con acceso temporal por reserva, y bandeja de solicitudes del equipo."""
import json
import re
import secrets
from datetime import date, datetime, timedelta

from flask import render_template, request, redirect, url_for, session, abort, g, Response

from app import app, db, Reserva, solo_admin

MARGEN = timedelta(minutes=30)          # el acceso se activa 30 min antes y dura 30 min después
TIPOS = {"pedido": "Pedido de tienda", "impresion": "Impresión", "incidencia": "Incidencia", "otro": "Otra solicitud"}
ESTADOS = {"nueva": ("Nueva", "no"), "en_proceso": ("En camino", "am"), "atendida": ("Atendida", "ok"),
           "cancelada": ("Cancelada", "gris")}
INCIDENCIAS = ["Internet / Wi-Fi", "Aire acondicionado", "Limpieza", "Ruido", "Mobiliario", "Luz / enchufes", "Otro"]
MAX_ARCHIVO = 15 * 1024 * 1024
app.jinja_env.globals.update(TIPOS_SOL=TIPOS, ESTADOS_SOL=ESTADOS, INCIDENCIAS=INCIDENCIAS)


def producto_impresion(color):
    """Producto de la tienda que corresponde a una impresión (color o blanco y negro)."""
    from tienda import Producto
    imp = Producto.query.filter_by(activo=True, categoria="Impresiones y copias").all()
    con_color = [p for p in imp if "color" in p.nombre.lower()]
    sin_color = [p for p in imp if "color" not in p.nombre.lower()]
    elegido = (con_color or imp) if color else (sin_color or imp)
    return elegido[0].id if elegido else None


app.jinja_env.globals["producto_impresion"] = producto_impresion


class Solicitud(db.Model):
    __tablename__ = "solicitudes"
    id = db.Column(db.Integer, primary_key=True)
    reserva_id = db.Column(db.Integer, db.ForeignKey("reservas.id"), nullable=False, index=True)
    tipo = db.Column(db.String(12), nullable=False)
    detalle = db.Column(db.String(1000))
    items = db.Column(db.Text)               # JSON: [{producto_id, nombre, precio, cantidad}]
    copias = db.Column(db.Integer)
    color = db.Column(db.Boolean)
    estado = db.Column(db.String(12), nullable=False, default="nueva")
    venta_id = db.Column(db.Integer, db.ForeignKey("ventas.id"))
    atendido_por = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado = db.Column(db.DateTime, default=datetime.now)
    actualizado = db.Column(db.DateTime, default=datetime.now)
    reserva = db.relationship("Reserva", backref="solicitudes")
    archivo = db.relationship("SolicitudArchivo", uselist=False, backref="solicitud", cascade="all, delete-orphan")

    @property
    def items_lista(self):
        try:
            return json.loads(self.items or "[]")
        except ValueError:
            return []

    @property
    def total_estimado(self):
        return sum(i["precio"] * i["cantidad"] for i in self.items_lista)


class SolicitudArchivo(db.Model):
    __tablename__ = "solicitud_archivos"
    id = db.Column(db.Integer, primary_key=True)
    solicitud_id = db.Column(db.Integer, db.ForeignKey("solicitudes.id"), nullable=False, index=True)
    nombre = db.Column(db.String(200), nullable=False)
    mime = db.Column(db.String(100))
    tamano = db.Column(db.Integer)
    datos = db.Column(db.LargeBinary)        # se borra a los 7 días


# ================================================================ acceso temporal
def asegurar_acceso(r):
    """Toda reserva con cliente recibe un enlace y un código para su portal."""
    if r.cliente_id and not r.acceso_token:
        r.acceso_token = secrets.token_urlsafe(24)
        alfabeto = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sin letras que se confunden (O/0, I/1)
        r.acceso_codigo = "".join(secrets.choice(alfabeto) for _ in range(6))


def ventana(r):
    return (datetime.combine(r.fecha, r.hora_inicio) - MARGEN, datetime.combine(r.fecha, r.hora_fin) + MARGEN)


def acceso_estado(r):
    if r.estado != "confirmada":
        return ("cancelada", "Reserva cancelada")
    ini, fin = ventana(r)
    ahora = datetime.now()
    if ahora < ini:
        return ("pronto", f"Se activa el {ini:%d/%m} a las {ini:%H:%M}")
    if ahora > fin:
        return ("vencido", "Acceso vencido")
    return ("activo", f"Activo hasta las {fin:%H:%M}")


def reserva_portal():
    rid = session.get("portal_rid")
    r = db.session.get(Reserva, rid) if rid else None
    if r and r.acceso_token and session.get("portal_tok") == r.acceso_token:
        return r
    session.pop("portal_rid", None)
    return None


@app.route("/p/<token>")
def portal_entrar(token):
    r = Reserva.query.filter_by(acceso_token=token).first()
    if not r:
        return render_template("portal_login.html", error="Este enlace no es válido. Pide uno nuevo en recepción.")
    session["portal_rid"], session["portal_tok"] = r.id, r.acceso_token
    return redirect(url_for("portal_inicio"))


@app.route("/portal", methods=["GET", "POST"])
def portal_login():
    if request.method == "GET":
        if reserva_portal():
            return redirect(url_for("portal_inicio"))
        return render_template("portal_login.html")
    intentos = session.get("portal_intentos", 0)
    if intentos >= 12:
        return render_template("portal_login.html", error="Demasiados intentos. Pide ayuda en recepción.")
    codigo = re.sub(r"[^A-Z0-9]", "", (request.form.get("codigo") or "").upper())
    candidatos = Reserva.query.filter(Reserva.acceso_codigo == codigo, Reserva.estado == "confirmada",
                                      Reserva.fecha >= date.today() - timedelta(days=1)).order_by(Reserva.fecha).all() if codigo else []
    if not candidatos:
        session["portal_intentos"] = intentos + 1
        return render_template("portal_login.html", error="No encontramos una reserva con ese código.", codigo=codigo)
    r = next((x for x in candidatos if acceso_estado(x)[0] == "activo"), candidatos[0])
    session["portal_rid"], session["portal_tok"] = r.id, r.acceso_token
    session.pop("portal_intentos", None)
    return redirect(url_for("portal_inicio"))


@app.route("/portal/salir")
def portal_salir():
    session.pop("portal_rid", None)
    session.pop("portal_tok", None)
    return redirect(url_for("portal_login"))


@app.route("/portal/inicio")
def portal_inicio():
    r = reserva_portal()
    if not r:
        return redirect(url_for("portal_login"))
    from tienda import Producto
    productos = [p for p in Producto.query.filter_by(activo=True).order_by(Producto.categoria, Producto.nombre).all()
                 if p.categoria != "Impresiones y copias" and (not p.controla_stock or p.stock > 0)]
    impresiones = Producto.query.filter_by(activo=True, categoria="Impresiones y copias").all()
    estado = acceso_estado(r)
    return render_template("portal.html", r=r, estado=estado, productos=productos, impresiones=impresiones,
                           fin_acceso=ventana(r)[1])


def solicitud_json(s):
    return {"id": s.id, "tipo": s.tipo, "tipo_txt": TIPOS[s.tipo], "detalle": s.detalle, "items": s.items_lista,
            "estado": s.estado, "estado_txt": ESTADOS[s.estado][0], "hora": s.creado.strftime("%H:%M"),
            "archivo": s.archivo.nombre if s.archivo else None, "copias": s.copias, "color": s.color}


@app.route("/api/portal/solicitudes")
def portal_solicitudes():
    r = reserva_portal()
    if not r:
        return {"error": "Tu sesión terminó."}, 401
    return {"solicitudes": [solicitud_json(s) for s in sorted(r.solicitudes, key=lambda x: -x.id)],
            "estado": acceso_estado(r)[0]}


@app.route("/api/portal/solicitudes", methods=["POST"])
def portal_solicitud_crear():
    r = reserva_portal()
    if not r:
        return {"error": "Tu sesión terminó. Vuelve a entrar con tu código."}, 401
    if acceso_estado(r)[0] != "activo":
        return {"error": "Tu acceso no está activo en este momento."}, 403
    if Solicitud.query.filter(Solicitud.reserva_id == r.id, Solicitud.creado > datetime.now() - timedelta(minutes=10)).count() >= 8:
        return {"error": "Enviaste muchas solicitudes seguidas. Espera un momento o acércate a recepción."}, 429
    es_form = request.content_type and request.content_type.startswith("multipart/")
    d = request.form if es_form else (request.get_json(silent=True) or {})
    tipo = d.get("tipo")
    if tipo not in TIPOS:
        return {"error": "Tipo de solicitud inválido."}, 400
    s = Solicitud(reserva_id=r.id, tipo=tipo, detalle=(d.get("detalle") or "").strip()[:1000] or None)
    if tipo == "pedido":
        from tienda import Producto
        items = []
        for it in (d.get("items") or []):
            try:
                p = db.session.get(Producto, int(it["producto_id"])); cant = int(it["cantidad"])
            except (KeyError, TypeError, ValueError):
                continue
            if p and p.activo and 0 < cant <= 20:
                if p.controla_stock and p.stock < cant:
                    return {"error": f"Solo quedan {p.stock} de {p.nombre}."}, 409
                items.append({"producto_id": p.id, "nombre": p.nombre, "precio": float(p.precio), "cantidad": cant})
        if not items:
            return {"error": "Elige al menos un producto."}, 400
        s.items = json.dumps(items, ensure_ascii=False)
    elif tipo == "impresion":
        f = request.files.get("archivo") if es_form else None
        try:
            s.copias = max(1, min(200, int(d.get("copias") or 1)))
        except ValueError:
            s.copias = 1
        s.color = d.get("color") in ("1", "true", "on", True)
        if not f and not s.detalle:
            return {"error": "Adjunta el archivo o explica qué necesitas imprimir."}, 400
        if f:
            datos = f.read(MAX_ARCHIVO + 1)
            if len(datos) > MAX_ARCHIVO:
                return {"error": "El archivo pesa más de 15 MB. Envíalo por WhatsApp o en una USB."}, 400
            s.archivo = SolicitudArchivo(nombre=(f.filename or "archivo")[:200], mime=f.mimetype, tamano=len(datos), datos=datos)
    elif not s.detalle:
        return {"error": "Cuéntanos qué necesitas."}, 400
    if tipo == "incidencia" and d.get("categoria") in INCIDENCIAS:
        s.detalle = f"[{d.get('categoria')}] {s.detalle or ''}".strip()
    db.session.add(s)
    db.session.commit()
    return {"solicitud": solicitud_json(s)}, 201


@app.route("/api/portal/solicitudes/<int:sid>/cancelar", methods=["POST"])
def portal_solicitud_cancelar(sid):
    r = reserva_portal()
    s = db.session.get(Solicitud, sid)
    if not r or not s or s.reserva_id != r.id:
        return {"error": "No encontrada."}, 404
    if s.estado != "nueva":
        return {"error": "Ya estamos atendiendo esta solicitud."}, 409
    s.estado, s.actualizado = "cancelada", datetime.now()
    db.session.commit()
    return {"ok": True}


# ================================================================ bandeja del equipo
def pendientes():
    from web import ContactoWeb
    return {"solicitudes": Solicitud.query.filter(Solicitud.estado.in_(["nueva", "en_proceso"])).count(),
            "nuevas": Solicitud.query.filter_by(estado="nueva").count(),
            "contactos": ContactoWeb.query.filter_by(estado="nuevo").count(),
            "ultima": db.session.query(db.func.max(Solicitud.id)).scalar() or 0}


app.jinja_env.globals["pendientes_bandeja"] = pendientes


@app.route("/api/bandeja/pendientes")
@solo_admin
def api_pendientes():
    p = pendientes()
    ult = Solicitud.query.order_by(Solicitud.id.desc()).first()
    if ult:
        p["ultima_txt"] = f"{TIPOS[ult.tipo]} · {ult.reserva.quien} ({ult.reserva.espacio.nombre})"
    return p


@app.route("/solicitudes")
@solo_admin
def bandeja():
    from web import ContactoWeb
    ver = request.args.get("ver", "solicitudes")
    abiertas = Solicitud.query.filter(Solicitud.estado.in_(["nueva", "en_proceso"])).order_by(Solicitud.id).all()
    cerradas = Solicitud.query.filter(Solicitud.estado.in_(["atendida", "cancelada"])).order_by(Solicitud.actualizado.desc()).limit(40).all()
    contactos = ContactoWeb.query.order_by(ContactoWeb.id.desc()).limit(200).all()
    return render_template("bandeja.html", ver=ver, abiertas=abiertas, cerradas=cerradas, contactos=contactos)


@app.route("/api/solicitudes/<int:sid>", methods=["POST"])
@solo_admin
def api_solicitud_estado(sid):
    s = db.session.get(Solicitud, sid)
    if not s:
        return {"error": "No encontrada."}, 404
    d = request.get_json(silent=True) or {}
    if d.get("estado") not in ESTADOS:
        return {"error": "Estado inválido."}, 400
    s.estado, s.actualizado, s.atendido_por = d["estado"], datetime.now(), g.usuario.id
    if d.get("venta_id"):
        s.venta_id = int(d["venta_id"])
    db.session.commit()
    return {"ok": True}


@app.route("/solicitudes/<int:sid>/archivo")
@solo_admin
def solicitud_archivo(sid):
    s = db.session.get(Solicitud, sid)
    if not s or not s.archivo or not s.archivo.datos:
        abort(404)
    a = s.archivo
    nombre = re.sub(r'[^\w.\- ]', '_', a.nombre)
    return Response(a.datos, mimetype=a.mime or "application/octet-stream",
                    headers={"Content-Disposition": f'inline; filename="{nombre}"'})


@app.route("/api/contactos/<int:cid>", methods=["POST"])
@solo_admin
def api_contacto_estado(cid):
    from web import ContactoWeb
    c = db.session.get(ContactoWeb, cid)
    estado = (request.get_json(silent=True) or {}).get("estado")
    if not c or estado not in ("nuevo", "contactado", "cerrado"):
        return {"error": "Datos inválidos."}, 400
    c.estado = estado
    db.session.commit()
    return {"ok": True}


def mantenimiento():
    """Da acceso a reservas con cliente que aún no lo tienen y borra archivos de más de 7 días."""
    for r in Reserva.query.filter(Reserva.cliente_id.isnot(None), Reserva.acceso_token.is_(None)).all():
        asegurar_acceso(r)
    viejos = SolicitudArchivo.query.join(Solicitud).filter(Solicitud.creado < datetime.now() - timedelta(days=7),
                                                         SolicitudArchivo.datos.isnot(None)).all()
    for a in viejos:
        a.datos = None
    db.session.commit()
