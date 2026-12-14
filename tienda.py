"""Tienda y bodega: productos (bebidas, snacks, impresiones…), stock y ventas rápidas."""
from datetime import date, datetime, timedelta

from flask import render_template, request, g

from app import app, db, solo_admin, METODOS_PAGO

CATEGORIAS = ["Bebidas", "Snacks", "Impresiones y copias", "Útiles de oficina", "Otros"]


class Producto(db.Model):
    __tablename__ = "productos"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    categoria = db.Column(db.String(40), nullable=False, default="Otros")
    precio = db.Column(db.Numeric(10, 2), nullable=False, default=0)      # precio de venta
    costo = db.Column(db.Numeric(10, 2))                                   # costo unitario de compra
    controla_stock = db.Column(db.Boolean, nullable=False, default=True)   # las impresiones no llevan stock
    stock = db.Column(db.Integer, nullable=False, default=0)
    stock_minimo = db.Column(db.Integer, nullable=False, default=5)
    activo = db.Column(db.Boolean, nullable=False, default=True)
    creado = db.Column(db.DateTime, default=datetime.now)

    @property
    def nivel(self):
        if not self.controla_stock:
            return "servicio"
        if self.stock <= 0:
            return "agotado"
        return "bajo" if self.stock <= self.stock_minimo else "ok"


class MovStock(db.Model):
    __tablename__ = "mov_stock"
    id = db.Column(db.Integer, primary_key=True)
    producto_id = db.Column(db.Integer, db.ForeignKey("productos.id"), nullable=False, index=True)
    tipo = db.Column(db.String(12), nullable=False)       # entrada | venta | anulacion | ajuste
    cantidad = db.Column(db.Integer, nullable=False)      # + entra, − sale
    costo_unit = db.Column(db.Numeric(10, 2))
    fecha = db.Column(db.Date, nullable=False, default=date.today)
    nota = db.Column(db.String(255))
    venta_id = db.Column(db.Integer, db.ForeignKey("ventas.id"))
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado = db.Column(db.DateTime, default=datetime.now)
    producto = db.relationship("Producto", backref="movimientos")
    venta = db.relationship("Venta", backref="movs_stock")


class Venta(db.Model):
    __tablename__ = "ventas"
    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, default=date.today, index=True)
    creado = db.Column(db.DateTime, default=datetime.now)
    cliente_id = db.Column(db.Integer, db.ForeignKey("empresas.id"))
    total = db.Column(db.Numeric(10, 2), nullable=False)
    metodo = db.Column(db.String(30))
    nota = db.Column(db.String(255))
    anulada = db.Column(db.Boolean, nullable=False, default=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    items = db.relationship("VentaItem", backref="venta", cascade="all, delete-orphan")
    cliente = db.relationship("Empresa")

    @property
    def resumen(self):
        return ", ".join(f"{i.cantidad}× {i.nombre}" for i in self.items)


class VentaItem(db.Model):
    __tablename__ = "venta_items"
    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("ventas.id"), nullable=False, index=True)
    producto_id = db.Column(db.Integer, db.ForeignKey("productos.id"))
    nombre = db.Column(db.String(120), nullable=False)
    precio = db.Column(db.Numeric(10, 2), nullable=False)
    cantidad = db.Column(db.Integer, nullable=False)
    subtotal = db.Column(db.Numeric(10, 2), nullable=False)
    costo = db.Column(db.Numeric(10, 2))     # costo unitario al momento de la venta (para la ganancia)


def producto_json(p):
    return {"id": p.id, "nombre": p.nombre, "categoria": p.categoria, "precio": float(p.precio),
            "costo": float(p.costo) if p.costo is not None else None, "controla_stock": p.controla_stock,
            "stock": p.stock, "stock_minimo": p.stock_minimo, "nivel": p.nivel, "activo": p.activo}


def productos_pos():
    return [producto_json(p) for p in Producto.query.filter_by(activo=True).order_by(Producto.categoria, Producto.nombre).all()]


app.jinja_env.globals.update(productos_pos=productos_pos, CATEGORIAS_TIENDA=CATEGORIAS)


def stock_bajo():
    return Producto.query.filter(Producto.activo.is_(True), Producto.controla_stock.is_(True),
                                 Producto.stock <= Producto.stock_minimo).order_by(Producto.stock).all()


app.jinja_env.globals["stock_bajo"] = stock_bajo


# ================================================================ productos
@app.route("/api/productos", methods=["POST"])
@app.route("/api/productos/<int:pid>", methods=["POST"])
@solo_admin
def api_producto_guardar(pid=None):
    d = request.get_json(silent=True) or {}
    p = db.session.get(Producto, pid) if pid else Producto()
    if pid and not p:
        return {"error": "El producto no existe."}, 404
    nombre = (d.get("nombre") or "").strip()
    if not nombre:
        return {"error": "Escribe el nombre del producto."}, 400
    dup = Producto.query.filter(db.func.lower(Producto.nombre) == nombre.lower(), Producto.id != (p.id or 0)).first()
    if dup:
        return {"error": f"Ya existe un producto llamado {dup.nombre}."}, 400
    try:
        precio = round(float(d.get("precio") or 0), 2)
        costo = round(float(d["costo"]), 2) if d.get("costo") not in (None, "") else None
        minimo = max(0, int(d.get("stock_minimo") or 0))
        inicial = max(0, int(d.get("stock_inicial") or 0)) if not pid else 0
    except (TypeError, ValueError):
        return {"error": "Revisa precio, costo y cantidades."}, 400
    if precio <= 0:
        return {"error": "Escribe el precio de venta."}, 400
    p.nombre, p.precio, p.costo, p.stock_minimo = nombre[:120], precio, costo, minimo
    p.categoria = d.get("categoria") if d.get("categoria") in CATEGORIAS else "Otros"
    p.controla_stock = bool(d.get("controla_stock", True))
    if not pid:
        db.session.add(p)
        db.session.flush()
        if inicial and p.controla_stock:
            p.stock = inicial
            db.session.add(MovStock(producto_id=p.id, tipo="entrada", cantidad=inicial, costo_unit=costo,
                                    nota="Stock inicial", usuario_id=g.usuario.id))
    db.session.commit()
    return {"producto": producto_json(p)}


@app.route("/api/productos/<int:pid>/estado", methods=["POST"])
@solo_admin
def api_producto_estado(pid):
    p = db.session.get(Producto, pid)
    if not p:
        return {"error": "El producto no existe."}, 404
    p.activo = not p.activo
    db.session.commit()
    return {"producto": producto_json(p)}


@app.route("/api/stock", methods=["POST"])
@solo_admin
def api_stock():
    """Entrada de mercadería (reposición) o ajuste (merma, conteo). Puede salir de caja chica."""
    from caja import MovCaja
    d = request.get_json(silent=True) or {}
    p = db.session.get(Producto, int(d.get("producto_id") or 0))
    if not p or not p.controla_stock:
        return {"error": "Elige un producto que lleve stock."}, 400
    tipo = "ajuste" if d.get("tipo") == "ajuste" else "entrada"
    try:
        cant = int(d.get("cantidad") or 0)
        costo = round(float(d["costo_unit"]), 2) if d.get("costo_unit") not in (None, "") else None
    except (TypeError, ValueError):
        return {"error": "Revisa la cantidad y el costo."}, 400
    if tipo == "entrada" and cant <= 0:
        return {"error": "La cantidad que entra debe ser mayor a cero."}, 400
    if tipo == "ajuste" and cant == 0:
        return {"error": "Escribe cuántas unidades sumar o restar."}, 400
    if p.stock + cant < 0:
        return {"error": f"No puedes dejar el stock en negativo (hay {p.stock})."}, 400
    nota = (d.get("nota") or "").strip()[:255] or None
    p.stock += cant
    if tipo == "entrada" and costo is not None:
        p.costo = costo
    db.session.add(MovStock(producto_id=p.id, tipo=tipo, cantidad=cant, costo_unit=costo, nota=nota,
                            usuario_id=g.usuario.id))
    if tipo == "entrada" and d.get("de_caja") and costo:
        db.session.add(MovCaja(tipo="egreso", categoria="Compra de mercadería",
                               concepto=f"Compra: {cant} × {p.nombre}", monto=round(cant * costo, 2),
                               metodo=d.get("metodo") if d.get("metodo") in METODOS_PAGO else "Efectivo",
                               nota=nota, usuario_id=g.usuario.id))
    db.session.commit()
    return {"producto": producto_json(p)}


# ================================================================ ventas
@app.route("/api/ventas", methods=["POST"])
@solo_admin
def api_venta():
    d = request.get_json(silent=True) or {}
    items = d.get("items") or []
    if not items:
        return {"error": "Agrega al menos un producto."}, 400
    v = Venta(metodo=d.get("metodo") if d.get("metodo") in METODOS_PAGO else "Efectivo",
              nota=(d.get("nota") or "").strip()[:255] or None, usuario_id=g.usuario.id, total=0)
    total = 0.0
    for it in items:
        try:
            p = db.session.get(Producto, int(it["producto_id"]))
            cant = int(it["cantidad"])
        except (KeyError, TypeError, ValueError):
            return {"error": "Hay un producto inválido en la venta."}, 400
        if not p or not p.activo or cant <= 0:
            return {"error": "Hay un producto inválido en la venta."}, 400
        if p.controla_stock and p.stock < cant:
            db.session.rollback()
            return {"error": f"No hay stock suficiente de {p.nombre}: quedan {p.stock}."}, 409
        sub = round(float(p.precio) * cant, 2)
        total += sub
        v.items.append(VentaItem(producto_id=p.id, nombre=p.nombre, precio=p.precio, cantidad=cant, subtotal=sub,
                                 costo=p.costo))
        if p.controla_stock:
            p.stock -= cant
            db.session.add(MovStock(producto_id=p.id, tipo="venta", cantidad=-cant, venta=v, usuario_id=g.usuario.id))
    v.total = round(total, 2)
    db.session.add(v)
    db.session.commit()
    return {"venta": {"id": v.id, "total": float(v.total), "resumen": v.resumen}, "productos": productos_pos()}, 201


@app.route("/api/ventas/<int:vid>/anular", methods=["POST"])
@solo_admin
def api_venta_anular(vid):
    v = db.session.get(Venta, vid)
    if not v or v.anulada:
        return {"error": "La venta no existe o ya fue anulada."}, 404
    v.anulada = True
    for it in v.items:
        p = db.session.get(Producto, it.producto_id) if it.producto_id else None
        if p and p.controla_stock:
            p.stock += it.cantidad
            db.session.add(MovStock(producto_id=p.id, tipo="anulacion", cantidad=it.cantidad, venta_id=v.id,
                                    nota=f"Anulación de la venta #{v.id}", usuario_id=g.usuario.id))
    db.session.commit()
    return {"ok": True}


# ================================================================ página
@app.route("/tienda")
@solo_admin
def tienda():
    ver = request.args.get("ver", "productos")
    hoy = date.today()
    productos = Producto.query.order_by(Producto.activo.desc(), Producto.categoria, Producto.nombre).all()
    ventas_hoy = Venta.query.filter(Venta.fecha == hoy, Venta.anulada.is_(False)).all()
    mes_ini = date(hoy.year, hoy.month, 1)
    ventas_mes = Venta.query.filter(Venta.fecha >= mes_ini, Venta.anulada.is_(False)).all()
    kpi = {
        "hoy": sum(float(v.total) for v in ventas_hoy), "hoy_n": len(ventas_hoy),
        "mes": sum(float(v.total) for v in ventas_mes),
        "bajo": sum(1 for p in productos if p.activo and p.nivel in ("bajo", "agotado")),
        "inventario": sum(p.stock * float(p.costo or 0) for p in productos if p.activo and p.controla_stock),
    }
    ventas = movs = []
    if ver == "ventas":
        ventas = Venta.query.order_by(Venta.creado.desc()).limit(200).all()
    elif ver == "movimientos":
        movs = MovStock.query.order_by(MovStock.creado.desc()).limit(300).all()
    # lo más vendido del mes
    top = {}
    for v in ventas_mes:
        for it in v.items:
            top[it.nombre] = top.get(it.nombre, 0) + it.cantidad
    top = sorted(top.items(), key=lambda x: -x[1])[:5]
    return render_template("tienda.html", ver=ver, productos=productos, kpi=kpi, ventas=ventas, movs=movs,
                           top=top, hoy=hoy)
