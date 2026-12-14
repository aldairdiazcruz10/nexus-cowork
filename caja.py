"""Caja del día: junta todo el dinero que entra (alquileres, membresías, tienda, otros)
y lo que sale de caja chica (compras de mercadería, gastos)."""
from datetime import date, datetime, timedelta

from flask import render_template, request, redirect, url_for, g

from app import app, db, solo_admin, METODOS_PAGO

CATEGORIAS_EGRESO = ["Compra de mercadería", "Limpieza", "Útiles y mantenimiento", "Servicios", "Movilidad", "Otros gastos"]
CATEGORIAS_INGRESO = ["Otros ingresos", "Depósito a caja"]


class MovCaja(db.Model):
    """Movimiento manual de caja chica."""
    __tablename__ = "mov_caja"
    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, default=date.today, index=True)
    tipo = db.Column(db.String(10), nullable=False)          # ingreso | egreso | apertura
    categoria = db.Column(db.String(40))
    concepto = db.Column(db.String(160), nullable=False)
    monto = db.Column(db.Numeric(10, 2), nullable=False)
    metodo = db.Column(db.String(30), default="Efectivo")
    nota = db.Column(db.String(255))
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado = db.Column(db.DateTime, default=datetime.now)


app.jinja_env.globals.update(CATEGORIAS_EGRESO=CATEGORIAS_EGRESO, CATEGORIAS_INGRESO=CATEGORIAS_INGRESO)


def movimientos_del_dia(dia):
    """Lista unificada de entradas y salidas de dinero de un día."""
    from app import Reserva, ReservaPago
    from membresias import Cuota
    from tienda import Venta
    movs = []
    for p in ReservaPago.query.filter(ReservaPago.fecha == dia).all():
        r = p.reserva
        movs.append({"hora": p.creado, "origen": "Alquiler", "tipo": "ingreso", "monto": float(p.monto), "metodo": p.metodo,
                     "concepto": f"{r.espacio.nombre} · {r.quien}", "detalle": ("Adelanto de reserva del " + r.fecha.strftime("%d/%m")) if r.fecha > dia else None,
                     "reserva_id": r.id})
    for q in Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago == dia).all():
        movs.append({"hora": None, "origen": "Membresía", "tipo": "ingreso", "monto": float(q.monto_pagado or q.monto),
                     "metodo": q.metodo, "concepto": f"{q.contrato.empresa.razon_social} · {q.contrato.espacio.nombre}",
                     "detalle": f"Mes de {q.periodo.strftime('%m/%Y')}", "contrato_id": q.contrato_id})
    for v in Venta.query.filter(Venta.fecha == dia).all():
        movs.append({"hora": v.creado, "origen": "Tienda", "tipo": "ingreso", "monto": float(v.total), "metodo": v.metodo,
                     "concepto": v.resumen, "detalle": v.nota, "venta_id": v.id, "anulada": v.anulada})
    for m in MovCaja.query.filter(MovCaja.fecha == dia).all():
        movs.append({"hora": m.creado, "origen": {"egreso": "Gasto", "apertura": "Fondo inicial"}.get(m.tipo, "Otro ingreso"),
                     "tipo": m.tipo, "monto": float(m.monto), "metodo": m.metodo, "concepto": m.concepto,
                     "detalle": " · ".join(x for x in [m.categoria, m.nota] if x), "mov_id": m.id})
    movs.sort(key=lambda x: x["hora"] or datetime.combine(dia, datetime.min.time()), reverse=True)
    return movs


def resumen_caja(movs):
    validos = [m for m in movs if not m.get("anulada")]
    ing = [m for m in validos if m["tipo"] == "ingreso"]
    egr = [m for m in validos if m["tipo"] == "egreso"]
    fondo = sum(m["monto"] for m in validos if m["tipo"] == "apertura")
    por_origen = {}
    for m in ing:
        por_origen[m["origen"]] = por_origen.get(m["origen"], 0) + m["monto"]
    metodos = {}
    for m in validos:
        if m["tipo"] == "apertura":      # el fondo inicial no es ingreso: se suma aparte
            continue
        k = m["metodo"] or "Sin indicar"
        e = metodos.setdefault(k, {"ingresos": 0.0, "egresos": 0.0})
        if m["tipo"] == "egreso":
            e["egresos"] += m["monto"]
        else:
            e["ingresos"] += m["monto"]
    ef = metodos.get("Efectivo", {"ingresos": 0.0, "egresos": 0.0})
    return {"ingresos": sum(m["monto"] for m in ing), "egresos": sum(m["monto"] for m in egr), "fondo": fondo,
            "por_origen": por_origen, "metodos": sorted(metodos.items(), key=lambda x: -(x[1]["ingresos"])),
            "efectivo": ef["ingresos"] - ef["egresos"]}


@app.route("/caja")
@solo_admin
def caja():
    from app import Reserva
    try:
        dia = datetime.strptime(request.args.get("dia", ""), "%Y-%m-%d").date()
    except ValueError:
        dia = date.today()
    movs = movimientos_del_dia(dia)
    res = resumen_caja(movs)
    por_cobrar = [r for r in Reserva.query.filter(Reserva.fecha == dia, Reserva.estado == "confirmada")
                  .order_by(Reserva.hora_inicio).all() if r.saldo > 0]
    return render_template("caja.html", dia=dia, movs=movs, res=res, por_cobrar=por_cobrar,
                           timedelta=timedelta, metodos=METODOS_PAGO)


@app.route("/api/caja", methods=["POST"])
@solo_admin
def api_caja_mov():
    d = request.get_json(silent=True) or {}
    tipo = d.get("tipo") if d.get("tipo") in ("ingreso", "egreso", "apertura") else None
    if not tipo:
        return {"error": "Tipo de movimiento inválido."}, 400
    try:
        monto = round(float(d.get("monto") or 0), 2)
        fecha = datetime.strptime(d["fecha"], "%Y-%m-%d").date() if d.get("fecha") else date.today()
    except (TypeError, ValueError):
        return {"error": "Revisa el monto y la fecha."}, 400
    if monto <= 0:
        return {"error": "El monto debe ser mayor a cero."}, 400
    concepto = (d.get("concepto") or "").strip()
    if tipo == "apertura":
        concepto = concepto or "Fondo inicial de caja"
    if not concepto:
        return {"error": "Escribe el concepto (ej.: compra de papel higiénico)."}, 400
    cats = CATEGORIAS_EGRESO if tipo == "egreso" else CATEGORIAS_INGRESO
    db.session.add(MovCaja(tipo=tipo, fecha=fecha, concepto=concepto[:160], monto=monto,
                           categoria=d.get("categoria") if d.get("categoria") in cats else None,
                           metodo=d.get("metodo") if d.get("metodo") in METODOS_PAGO else "Efectivo",
                           nota=(d.get("nota") or "").strip()[:255] or None, usuario_id=g.usuario.id))
    db.session.commit()
    return {"ok": True}, 201


@app.route("/api/caja/<int:mid>/eliminar", methods=["POST"])
@solo_admin
def api_caja_eliminar(mid):
    m = db.session.get(MovCaja, mid)
    if not m:
        return {"error": "Ese movimiento no existe."}, 404
    db.session.delete(m)
    db.session.commit()
    return {"ok": True}
