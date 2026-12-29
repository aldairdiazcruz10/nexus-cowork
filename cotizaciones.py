"""Cotizaciones: paquetes a medida (espacios, productos y otros servicios) para enviar al cliente."""
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import render_template, request, redirect, url_for, flash, abort, g

from app import app, db, Espacio, solo_admin

IGV = Decimal("0.18")
ESTADOS = {"borrador": ("Borrador", "gris"), "enviada": ("Enviada", "azul"), "aceptada": ("Aceptada", "ok"),
           "rechazada": ("Rechazada", "no"), "vencida": ("Vencida", "am")}
UNIDADES = ["hora", "día", "mes", "persona", "unidad", "servicio"]
TIPOS_IGV = {"no": "No indicar IGV", "incluido": "Los precios ya incluyen IGV", "mas": "Sumar IGV (18 %)"}
CONDICIONES_DEF = "Precios en soles. Sujeto a disponibilidad al momento de confirmar la reserva."
app.jinja_env.globals["ESTADOS_COT"] = ESTADOS


def dinero(v):
    return Decimal(v or 0).quantize(Decimal("0.01"), ROUND_HALF_UP)


class Cotizacion(db.Model):
    __tablename__ = "cotizaciones"
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(48), unique=True, nullable=False, default=lambda: secrets.token_urlsafe(24))
    cliente_id = db.Column(db.Integer, db.ForeignKey("empresas.id"), index=True)   # opcional: puede ser un interesado
    nombre = db.Column(db.String(160), nullable=False)
    documento = db.Column(db.String(20))
    telefono = db.Column(db.String(40))
    email = db.Column(db.String(160))
    titulo = db.Column(db.String(160))
    fecha = db.Column(db.Date, nullable=False, default=date.today)
    vence = db.Column(db.Date, nullable=False)
    descuento_tipo = db.Column(db.String(5), nullable=False, default="monto")      # monto | porc
    descuento = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    igv = db.Column(db.String(10), nullable=False, default="no")
    condiciones = db.Column(db.String(1000))
    estado_base = db.Column(db.String(12), nullable=False, default="borrador")
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado = db.Column(db.DateTime, default=datetime.now)
    cliente = db.relationship("Empresa", backref="cotizaciones")
    items = db.relationship("CotizacionItem", backref="cotizacion", order_by="CotizacionItem.orden",
                            cascade="all, delete-orphan")

    @property
    def numero(self):
        return f"COT-{self.fecha.year}-{self.id:04d}"

    @property
    def estado(self):
        if self.estado_base in ("borrador", "enviada") and self.vence < date.today():
            return "vencida"
        return self.estado_base

    @property
    def subtotal(self):
        return sum((i.importe for i in self.items), Decimal(0))

    @property
    def descuento_monto(self):
        d = Decimal(self.descuento or 0)
        if self.descuento_tipo == "porc":
            d = self.subtotal * d / 100
        return min(dinero(d), self.subtotal)

    @property
    def igv_monto(self):
        base = self.subtotal - self.descuento_monto
        if self.igv == "mas":
            return dinero(base * IGV)
        if self.igv == "incluido":
            return dinero(base - base / (1 + IGV))
        return Decimal(0)

    @property
    def total(self):
        base = self.subtotal - self.descuento_monto
        return base + self.igv_monto if self.igv == "mas" else base


class CotizacionItem(db.Model):
    __tablename__ = "cotizacion_items"
    id = db.Column(db.Integer, primary_key=True)
    cotizacion_id = db.Column(db.Integer, db.ForeignKey("cotizaciones.id"), nullable=False, index=True)
    orden = db.Column(db.Integer, nullable=False, default=0)
    descripcion = db.Column(db.String(255), nullable=False)
    cantidad = db.Column(db.Numeric(10, 2), nullable=False)
    unidad = db.Column(db.String(12), nullable=False, default="unidad")
    precio = db.Column(db.Numeric(10, 2), nullable=False)

    @property
    def importe(self):
        return dinero(self.cantidad * self.precio)


# ================================================================ apoyo
def catalogo():
    """Lo que se puede agregar con un clic, con el precio que ya está registrado."""
    from tienda import Producto
    res = []
    for e in Espacio.query.filter_by(activo=True).order_by(Espacio.nombre).all():
        base = {"grupo": "Espacios", "nombre": e.nombre}
        if e.alquiler_diario:
            res.append({**base, "unidad": "día", "precio": float(e.precio_dia or 0)})
        res.append({**base, "unidad": {"hora": "hora", "dia": "día"}.get(e.modalidad, "mes"),
                    "precio": float(e.precio_hora or 0)})
    for p in Producto.query.filter_by(activo=True).order_by(Producto.nombre).all():
        res.append({"grupo": "Tienda", "nombre": p.nombre, "unidad": "unidad", "precio": float(p.precio)})
    return res


def numero(v, maximo=Decimal("9999999")):
    try:
        n = Decimal(str(v if v not in (None, "") else 0))
    except InvalidOperation:
        return None
    if not n.is_finite() or not 0 <= n <= maximo:
        return None
    return n.quantize(Decimal("0.01"), ROUND_HALF_UP)


def aplicar_datos(c, d):
    """Copia los datos del formulario. Devuelve un mensaje de error o None."""
    from clientes import Empresa
    txt = lambda k, n: str(d.get(k) or "").strip()[:n] or None   # noqa: E731
    nombre = txt("nombre", 160)
    if not nombre:
        return "Escribe el nombre del cliente o de la empresa."
    try:
        vence = datetime.strptime(d.get("vence") or "", "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return "Elige hasta cuándo vale la cotización."
    if vence < (c.fecha or date.today()):
        return "La fecha de validez no puede ser anterior a la de la cotización."
    tipo = "porc" if d.get("descuento_tipo") == "porc" else "monto"
    desc = numero(d.get("descuento"), Decimal(100) if tipo == "porc" else Decimal("9999999"))
    if desc is None:
        return "El descuento debe estar entre 0 y 100 %." if tipo == "porc" else "Revisa el descuento."
    filas = d.get("items")
    if not isinstance(filas, list) or not filas:
        return "Agrega al menos un espacio o servicio."
    if len(filas) > 60:
        return "La cotización admite hasta 60 líneas."
    items = []
    for n, f in enumerate(filas, 1):
        f = f if isinstance(f, dict) else {}
        desc_item = str(f.get("descripcion") or "").strip()[:255]
        cant, precio = numero(f.get("cantidad"), Decimal(99999)), numero(f.get("precio"))
        if not desc_item:
            return f"Escribe la descripción de la línea {n}."
        if not cant:
            return f"Revisa la cantidad de «{desc_item}»."
        if precio is None:
            return f"Revisa el precio de «{desc_item}»."
        items.append(CotizacionItem(orden=n, descripcion=desc_item, cantidad=cant, precio=precio,
                                    unidad=f.get("unidad") if f.get("unidad") in UNIDADES else "unidad"))
    if tipo == "monto" and desc > sum(i.importe for i in items):
        return "El descuento no puede ser mayor que el subtotal."
    cid = d.get("cliente_id")
    cli = db.session.get(Empresa, int(cid)) if str(cid or "").isdigit() else None
    c.cliente_id = cli.id if cli else None
    c.nombre, c.documento, c.telefono, c.email = nombre, txt("documento", 20), txt("telefono", 40), txt("email", 160)
    c.titulo, c.condiciones, c.vence = txt("titulo", 160), txt("condiciones", 1000), vence
    c.descuento_tipo, c.descuento = tipo, desc
    c.igv = d.get("igv") if d.get("igv") in TIPOS_IGV else "no"
    c.items = items
    return None


def cot_json(c):
    return {"id": c.id, "cliente_id": c.cliente_id, "nombre": c.nombre, "documento": c.documento, "telefono": c.telefono,
            "email": c.email, "titulo": c.titulo, "vence": c.vence.isoformat(), "descuento_tipo": c.descuento_tipo,
            "descuento": float(c.descuento), "igv": c.igv, "condiciones": c.condiciones,
            "items": [{"descripcion": i.descripcion, "cantidad": float(i.cantidad), "unidad": i.unidad,
                       "precio": float(i.precio)} for i in c.items]}


def editor(datos, cot=None):
    return render_template("cotizacion_editar.html", datos=datos, cot=cot, catalogo=catalogo(), unidades=UNIDADES,
                           tipos_igv=TIPOS_IGV)


# ================================================================ páginas
@app.route("/cotizaciones")
@solo_admin
def cotizaciones():
    lista = Cotizacion.query.order_by(Cotizacion.id.desc()).all()
    ver = request.args.get("ver", "todas")
    cuenta = {e: sum(1 for c in lista if c.estado == e) for e in ESTADOS}
    montos = {e: sum((c.total for c in lista if c.estado == e), Decimal(0)) for e in ("enviada", "aceptada")}
    visibles = [c for c in lista if ver not in ESTADOS or c.estado == ver]
    return render_template("cotizaciones.html", lista=visibles, total=len(lista), ver=ver, cuenta=cuenta, montos=montos)


@app.route("/cotizaciones/nueva")
@solo_admin
def cotizacion_nueva():
    datos = {"items": [], "vence": (date.today() + timedelta(days=7)).isoformat(), "condiciones": CONDICIONES_DEF,
             "igv": "no", "descuento": 0, "descuento_tipo": "monto"}
    if request.args.get("copiar", type=int):       # usar otra cotización como plantilla de paquete
        otra = db.session.get(Cotizacion, request.args.get("copiar", type=int)) or abort(404)
        datos.update({k: v for k, v in cot_json(otra).items()
                      if k in ("titulo", "items", "descuento", "descuento_tipo", "igv", "condiciones")})
    if request.args.get("cliente", type=int):
        from clientes import Empresa
        e = db.session.get(Empresa, request.args.get("cliente", type=int))
        if e:
            datos.update(cliente_id=e.id, nombre=e.razon_social, documento=e.ruc, telefono=e.telefono, email=e.email)
    elif request.args.get("contacto", type=int):
        from web import ContactoWeb
        c = db.session.get(ContactoWeb, request.args.get("contacto", type=int))
        if c:
            datos.update(nombre=c.empresa or c.nombre, telefono=c.telefono, titulo=c.servicio,
                         pedido=" · ".join(x for x in (c.nombre, c.servicio, c.fecha, c.mensaje) if x))
    return editor(datos)


@app.route("/cotizaciones/<int:cid>/editar")
@solo_admin
def cotizacion_editar(cid):
    c = db.session.get(Cotizacion, cid) or abort(404)
    if c.estado_base == "aceptada":
        flash("Una cotización aceptada no se edita. Duplícala para hacer una nueva versión.", "error")
        return redirect(url_for("cotizacion_detalle", cid=c.id))
    return editor(cot_json(c), c)


@app.route("/cotizaciones/<int:cid>")
@solo_admin
def cotizacion_detalle(cid):
    from web import wa_link
    c = db.session.get(Cotizacion, cid) or abort(404)
    enlace = url_for("cotizacion_publica", token=c.token, _external=True)
    mensaje = (f"Hola, te saluda Nexus Cowork. Te comparto la cotización {c.numero}"
               f"{' · ' + c.titulo if c.titulo else ''} por S/ {c.total:,.2f}, válida hasta el {c.vence:%d/%m/%Y}.\n{enlace}")
    return render_template("cotizacion_detalle.html", c=c, enlace=enlace,
                           whatsapp=wa_link(c.telefono, mensaje) if c.telefono else None)


@app.route("/cotizacion/<token>")
def cotizacion_publica(token):
    """Lo que ve el cliente con su enlace. Los borradores solo los ve el equipo."""
    c = Cotizacion.query.filter_by(token=token).first() or abort(404)
    if c.estado_base == "borrador" and not (g.usuario and g.usuario.es_admin):
        abort(404)
    r = app.make_response(render_template("cotizacion_publica.html", c=c))
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "no-store"
    return r


# ================================================================ API
@app.route("/api/cotizaciones", methods=["POST"])
@app.route("/api/cotizaciones/<int:cid>", methods=["POST"])
@solo_admin
def api_cotizacion_guardar(cid=None):
    c = db.session.get(Cotizacion, cid) if cid else Cotizacion(fecha=date.today(), usuario_id=g.usuario.id)
    if not c:
        return {"error": "La cotización no existe."}, 404
    if c.estado_base == "aceptada":
        return {"error": "Una cotización aceptada no se puede editar."}, 409
    d = request.get_json(silent=True)
    error = aplicar_datos(c, d if isinstance(d, dict) else {})
    if error:
        db.session.rollback()
        return {"error": error}, 400
    db.session.add(c)
    db.session.commit()
    return {"url": url_for("cotizacion_detalle", cid=c.id)}, 200 if cid else 201


@app.route("/api/cotizaciones/<int:cid>/estado", methods=["POST"])
@solo_admin
def api_cotizacion_estado(cid):
    c = db.session.get(Cotizacion, cid)
    estado = (request.get_json(silent=True) or {}).get("estado")
    if not c or estado not in ("enviada", "aceptada", "rechazada"):
        return {"error": "Datos inválidos."}, 400
    c.estado_base = estado
    db.session.commit()
    return {"ok": True}


@app.route("/cotizaciones/<int:cid>/eliminar", methods=["POST"])
@solo_admin
def cotizacion_eliminar(cid):
    c = db.session.get(Cotizacion, cid) or abort(404)
    if c.estado_base != "borrador":
        flash("Solo se eliminan los borradores.", "error")
        return redirect(url_for("cotizacion_detalle", cid=c.id))
    db.session.delete(c)
    db.session.commit()
    flash("Borrador eliminado.", "ok")
    return redirect(url_for("cotizaciones"))
