"""Reportes para el dueño y la administración: alquiler diario, membresías, tienda y gastos."""
import csv
import io
from datetime import date, datetime, timedelta
from functools import wraps

from flask import render_template, request, redirect, url_for, g, Response

from app import app, db, Espacio, Reserva, ReservaPago
from membresias import Contrato, Cuota, MESES, sumar_meses
from tienda import Venta, VentaItem, Producto
from caja import MovCaja


def ve_reportes(f):
    @wraps(f)
    def w(*a, **k):
        if not g.usuario:
            return redirect(url_for("login", next=request.path))
        if not g.usuario.ve_reportes:
            return redirect(url_for("panel"))
        return f(*a, **k)
    return w


# ================================================================ período
def periodo_desde_request():
    hoy = date.today()
    p = request.args.get("p", "mes")
    if p == "hoy":
        d, h = hoy, hoy
    elif p == "semana":
        d = hoy - timedelta(days=hoy.weekday()); h = hoy
    elif p == "mes_ant":
        h = date(hoy.year, hoy.month, 1) - timedelta(days=1); d = date(h.year, h.month, 1)
    elif p == "anio":
        d, h = date(hoy.year, 1, 1), hoy
    elif p == "rango":
        try:
            d = datetime.strptime(request.args["desde"], "%Y-%m-%d").date()
            h = datetime.strptime(request.args["hasta"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            p, d, h = "mes", date(hoy.year, hoy.month, 1), hoy
        if h < d:
            d, h = h, d
        if (h - d).days > 731:
            d = h - timedelta(days=731)
    else:
        p, d, h = "mes", date(hoy.year, hoy.month, 1), hoy
    return p, d, h


def periodo_anterior(d, h):
    dias = (h - d).days + 1
    return d - timedelta(days=dias), d - timedelta(days=1)


def txt_periodo(d, h):
    if d == h:
        return d.strftime("%d/%m/%Y")
    if d.day == 1 and (h + timedelta(days=1)).day == 1 and d.month == h.month:
        return f"{MESES[d.month - 1].capitalize()} {d.year}"
    return f"{d:%d/%m/%Y} – {h:%d/%m/%Y}"


# ================================================================ cálculo
def ingresos(d, h):
    """Dinero que entró en el período, por fuente (según la fecha en que se pagó)."""
    alq = db.session.query(db.func.coalesce(db.func.sum(ReservaPago.monto), 0)).filter(
        ReservaPago.fecha >= d, ReservaPago.fecha <= h).scalar()
    mem = sum(float(q.monto_pagado or q.monto) for q in
              Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago >= d, Cuota.fecha_pago <= h).all())
    tie = db.session.query(db.func.coalesce(db.func.sum(Venta.total), 0)).filter(
        Venta.fecha >= d, Venta.fecha <= h, Venta.anulada.is_(False)).scalar()
    otros = db.session.query(db.func.coalesce(db.func.sum(MovCaja.monto), 0)).filter(
        MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo == "ingreso").scalar()
    gastos = db.session.query(db.func.coalesce(db.func.sum(MovCaja.monto), 0)).filter(
        MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo == "egreso").scalar()
    r = {"alquiler": float(alq), "membresias": float(mem), "tienda": float(tie), "otros": float(otros), "gastos": float(gastos)}
    r["total"] = r["alquiler"] + r["membresias"] + r["tienda"] + r["otros"]
    r["resultado"] = r["total"] - r["gastos"]
    return r


def variacion(actual, anterior):
    if not anterior:
        return None
    return round((actual - anterior) / anterior * 100)


def serie(d, h):
    """Ingresos por día (o por mes si el período es largo) para el gráfico."""
    mensual = (h - d).days > 62
    claves = []
    if mensual:
        c = date(d.year, d.month, 1)
        while c <= h:
            claves.append(c); c = sumar_meses(c, 1)
        clave = lambda f: date(f.year, f.month, 1)
        etiqueta = lambda c: f"{MESES[c.month - 1][:3].capitalize()} {str(c.year)[2:]}"
    else:
        c = d
        while c <= h:
            claves.append(c); c += timedelta(days=1)
        clave = lambda f: f
        etiqueta = lambda c: c.strftime("%d/%m")
    datos = {k: {"alquiler": 0.0, "membresias": 0.0, "tienda": 0.0, "gastos": 0.0} for k in claves}
    for p in ReservaPago.query.filter(ReservaPago.fecha >= d, ReservaPago.fecha <= h).all():
        datos[clave(p.fecha)]["alquiler"] += float(p.monto)
    for q in Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago >= d, Cuota.fecha_pago <= h).all():
        datos[clave(q.fecha_pago)]["membresias"] += float(q.monto_pagado or q.monto)
    for v in Venta.query.filter(Venta.fecha >= d, Venta.fecha <= h, Venta.anulada.is_(False)).all():
        datos[clave(v.fecha)]["tienda"] += float(v.total)
    for m in MovCaja.query.filter(MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo == "egreso").all():
        datos[clave(m.fecha)]["gastos"] += float(m.monto)
    return {"etiquetas": [etiqueta(k) for k in claves],
            **{s: [round(datos[k][s], 2) for k in claves] for s in ("alquiler", "membresias", "tienda", "gastos")},
            "mensual": mensual}


def reporte_alquiler(d, h):
    rs = Reserva.query.filter(Reserva.fecha >= d, Reserva.fecha <= h, Reserva.estado == "confirmada").all()
    rs = [r for r in rs if r.cliente_id or r.total]          # solo alquileres (no uso interno)
    from web import horario
    h_ini, h_fin, domingo = horario()
    H_ATENCION = h_fin - h_ini
    dias = sum(1 for i in range((h - d).days + 1) if domingo or (d.toordinal() + i) % 7 != 0)  # sin domingos si se cierra
    por_esp = {}
    for r in rs:
        e = por_esp.setdefault(r.espacio_id, {"nombre": r.espacio.nombre, "tipo": r.espacio.tipo, "n": 0, "horas": 0.0,
                                               "vendido": 0.0, "dias": set()})
        e["n"] += 1; e["horas"] += r.horas; e["vendido"] += r.total or 0; e["dias"].add(r.fecha)
    for e in por_esp.values():
        e["uso"] = round(e["horas"] / (H_ATENCION * dias) * 100) if dias else 0
        e["dias"] = len(e["dias"])
    por_cli = {}
    for r in rs:
        k = r.cliente_id or 0
        c = por_cli.setdefault(k, {"nombre": r.quien, "n": 0, "vendido": 0.0, "cliente_id": r.cliente_id})
        c["n"] += 1; c["vendido"] += r.total or 0
    vendido = sum(r.total or 0 for r in rs)
    cobrado = sum(r.pagado_total for r in rs)
    return {
        "n": len(rs), "horas": round(sum(r.horas for r in rs), 1), "vendido": vendido, "cobrado": cobrado,
        "por_cobrar": sum(r.saldo for r in rs), "ticket": vendido / len(rs) if rs else 0,
        "espacios": sorted(por_esp.values(), key=lambda x: -x["vendido"]),
        "clientes": sorted(por_cli.values(), key=lambda x: -x["vendido"])[:8],
        "nuevos": sum(1 for r in rs if r.cliente and r.cliente.creado and d <= r.cliente.creado.date() <= h),
    }


def reporte_membresias(d, h):
    hoy = date.today()
    cuotas = Cuota.query.filter(Cuota.vence >= d, Cuota.vence <= h).all()
    cuotas = [q for q in cuotas if q.pagado or not q.contrato.cancelado]
    cobradas = Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago >= d, Cuota.fecha_pago <= h).all()
    contratos = Contrato.query.all()
    vigentes = [c for c in contratos if c.vigente and c.estado != "proximo"]
    atrasadas = [q for c in contratos for q in c.cuotas_atrasadas]
    oficinas = Espacio.query.filter_by(activo=True, tipo="Oficina privada").count()
    ocupadas = len({c.espacio_id for c in vigentes if c.espacio.tipo == "Oficina privada"})
    por_emp = {}
    for q in cuotas:
        e = por_emp.setdefault(q.contrato.empresa_id, {"nombre": q.contrato.empresa.razon_social, "oficinas": set(),
                                                       "esperado": 0.0, "pagado": 0.0, "pendiente": 0.0, "atrasado": 0})
        e["oficinas"].add(q.contrato.espacio.nombre)
        e["esperado"] += float(q.monto)
        if q.pagado:
            e["pagado"] += float(q.monto_pagado or q.monto)
        else:
            e["pendiente"] += float(q.monto)
            if q.estado == "atrasado":
                e["atrasado"] += 1
    for e in por_emp.values():
        e["oficinas"] = ", ".join(sorted(e["oficinas"]))
    esperado = sum(float(q.monto) for q in cuotas)
    pagado_de_esperado = sum(float(q.monto_pagado or q.monto) for q in cuotas if q.pagado)
    return {
        "cobrado": sum(float(q.monto_pagado or q.monto) for q in cobradas), "n_cobradas": len(cobradas),
        "esperado": esperado, "cumplimiento": round(pagado_de_esperado / esperado * 100) if esperado else None,
        "deuda": sum(float(q.monto) for q in atrasadas), "n_atrasadas": len(atrasadas),
        "deudores": len({q.contrato.empresa_id for q in atrasadas}),
        "mensual": sum(float(c.monto_mensual) for c in vigentes), "vigentes": len(vigentes),
        "oficinas": oficinas, "ocupadas": ocupadas,
        "ocupacion": round(ocupadas / oficinas * 100) if oficinas else 0,
        "por_vencer": [c for c in contratos if c.estado == "por_vencer" and not c.renovado],
        "nuevas": sum(1 for c in contratos if d <= c.fecha_inicio <= h and not c.renueva_a_id),
        "renovadas": sum(1 for c in contratos if d <= c.fecha_inicio <= h and c.renueva_a_id),
        "empresas": sorted(por_emp.values(), key=lambda x: (-x["pendiente"], -x["esperado"])),
    }


def reporte_tienda(d, h):
    ventas = Venta.query.filter(Venta.fecha >= d, Venta.fecha <= h, Venta.anulada.is_(False)).all()
    total = sum(float(v.total) for v in ventas)
    prods, cats, metodos = {}, {}, {}
    costo_total, con_costo = 0.0, 0.0
    for v in ventas:
        metodos[v.metodo or "Sin indicar"] = metodos.get(v.metodo or "Sin indicar", 0) + float(v.total)
        for it in v.items:
            p = prods.setdefault(it.nombre, {"nombre": it.nombre, "cant": 0, "monto": 0.0, "ganancia": 0.0, "con_costo": True})
            p["cant"] += it.cantidad; p["monto"] += float(it.subtotal)
            costo = it.costo
            if costo is None and it.producto_id:      # ventas antiguas: costo actual como referencia
                pr = db.session.get(Producto, it.producto_id)
                costo = pr.costo if pr else None
            if costo is not None:
                g_ = float(it.subtotal) - float(costo) * it.cantidad
                p["ganancia"] += g_; costo_total += float(costo) * it.cantidad; con_costo += float(it.subtotal)
            else:
                p["con_costo"] = False
            pr_ = db.session.get(Producto, it.producto_id) if it.producto_id else None
            cat = pr_.categoria if pr_ else "Otros"
            cats[cat] = cats.get(cat, 0) + float(it.subtotal)
    compras = db.session.query(db.func.coalesce(db.func.sum(MovCaja.monto), 0)).filter(
        MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo == "egreso", MovCaja.categoria == "Compra de mercadería").scalar()
    activos = Producto.query.filter_by(activo=True).all()
    return {
        "total": total, "n": len(ventas), "ticket": total / len(ventas) if ventas else 0,
        "ganancia": con_costo - costo_total, "margen": round((con_costo - costo_total) / con_costo * 100) if con_costo else None,
        "sin_costo": total - con_costo,
        "productos": sorted(prods.values(), key=lambda x: -x["monto"])[:10],
        "categorias": sorted(cats.items(), key=lambda x: -x[1]), "metodos": sorted(metodos.items(), key=lambda x: -x[1]),
        "compras": float(compras),
        "inventario": sum(p.stock * float(p.costo or 0) for p in activos if p.controla_stock),
        "stock_bajo": [p for p in activos if p.controla_stock and p.stock <= p.stock_minimo],
    }


def reporte_gastos(d, h):
    movs = MovCaja.query.filter(MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo == "egreso").all()
    cats = {}
    for m in movs:
        cats[m.categoria or "Otros gastos"] = cats.get(m.categoria or "Otros gastos", 0) + float(m.monto)
    return {"total": sum(float(m.monto) for m in movs), "categorias": sorted(cats.items(), key=lambda x: -x[1]),
            "n": len(movs)}


# ================================================================ páginas
@app.route("/reportes")
@ve_reportes
def reportes():
    p, d, h = periodo_desde_request()
    pd_, ph = periodo_anterior(d, h)
    actual, anterior = ingresos(d, h), ingresos(pd_, ph)
    var = {k: variacion(actual[k], anterior[k]) for k in actual}
    return render_template(
        "reportes.html", p=p, desde=d, hasta=h, periodo=txt_periodo(d, h), anterior_txt=txt_periodo(pd_, ph),
        ing=actual, ant=anterior, var=var, serie=serie(d, h),
        alq=reporte_alquiler(d, h), mem=reporte_membresias(d, h), tie=reporte_tienda(d, h), gas=reporte_gastos(d, h),
        generado=datetime.now())


@app.route("/reportes/exportar.csv")
@ve_reportes
def reportes_exportar():
    """Todos los movimientos de dinero del período, para abrir en Excel."""
    _, d, h = periodo_desde_request()
    filas = []
    for p in ReservaPago.query.filter(ReservaPago.fecha >= d, ReservaPago.fecha <= h).all():
        r = p.reserva
        filas.append((p.fecha, "Ingreso", "Alquiler diario", f"{r.espacio.nombre} - {r.quien} (reserva del {r.fecha:%d/%m/%Y})",
                      p.metodo or "", float(p.monto)))
    for q in Cuota.query.filter(Cuota.pagado.is_(True), Cuota.fecha_pago >= d, Cuota.fecha_pago <= h).all():
        filas.append((q.fecha_pago, "Ingreso", "Membresía", f"{q.contrato.empresa.razon_social} - {q.contrato.espacio.nombre} "
                      f"({MESES[q.periodo.month - 1]} {q.periodo.year})", q.metodo or "", float(q.monto_pagado or q.monto)))
    for v in Venta.query.filter(Venta.fecha >= d, Venta.fecha <= h, Venta.anulada.is_(False)).all():
        filas.append((v.fecha, "Ingreso", "Tienda", v.resumen, v.metodo or "", float(v.total)))
    for m in MovCaja.query.filter(MovCaja.fecha >= d, MovCaja.fecha <= h, MovCaja.tipo.in_(["ingreso", "egreso"])).all():
        filas.append((m.fecha, "Ingreso" if m.tipo == "ingreso" else "Gasto", m.categoria or ("Otros ingresos" if m.tipo == "ingreso" else "Otros gastos"),
                      m.concepto, m.metodo or "", float(m.monto) if m.tipo == "ingreso" else -float(m.monto)))
    filas.sort(key=lambda x: x[0])
    buf = io.StringIO()
    buf.write("﻿")   # para que Excel reconozca tildes
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Fecha", "Tipo", "Fuente", "Detalle", "Método", "Monto (S/)"])
    for f in filas:
        w.writerow([f[0].strftime("%d/%m/%Y"), f[1], f[2], f[3], f[4], f"{f[5]:.2f}".replace(".", ",")])
    total_i = sum(f[5] for f in filas if f[5] > 0); total_g = -sum(f[5] for f in filas if f[5] < 0)
    w.writerow([]); w.writerow(["", "", "", "Total ingresos", "", f"{total_i:.2f}".replace(".", ",")])
    w.writerow(["", "", "", "Total gastos", "", f"{-total_g:.2f}".replace(".", ",")])
    w.writerow(["", "", "", "Resultado", "", f"{total_i - total_g:.2f}".replace(".", ",")])
    nombre = f"nexus-reporte-{d:%Y%m%d}-{h:%Y%m%d}.csv"
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={nombre}"})
