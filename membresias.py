"""Membresías: control de oficinas alquiladas por mes a empresas (reemplaza el Excel)."""
import calendar
import re
from datetime import date, datetime, timedelta

from flask import render_template, request, redirect, url_for, flash, abort, g, jsonify

from app import app, db, Espacio, solo_admin
from clientes import Empresa, obtener_cliente, cliente_json

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
METODOS = ["Transferencia", "Depósito", "Yape / Plin", "Efectivo", "Tarjeta"]
PLAZOS = [1, 2, 3, 4, 6, 12, 18, 24]
DIAS_AVISO = 30  # un contrato está "por vencer" cuando le quedan estos días o menos


# ================================================================ utilidades
def sumar_meses(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def fin_por_plazo(inicio, meses):
    return sumar_meses(inicio, meses) - timedelta(days=1)


def soles(v):
    return f"S/ {float(v or 0):,.2f}"


app.jinja_env.filters["soles"] = soles
app.jinja_env.filters["f"] = lambda d: d.strftime("%d/%m/%Y") if d else "—"
app.jinja_env.filters["mes"] = lambda d: f"{MESES[d.month - 1]} {d.year}"
app.jinja_env.filters["ofi_corta"] = lambda e: str(numero_oficina(e)) if numero_oficina(e) else e.nombre
app.jinja_env.globals["siguiente_oficina"] = lambda ofis: (max([numero_oficina(e) for e in ofis if numero_oficina(e)] or [0]) + 1) or ""
app.jinja_env.filters["mes_corto"] = lambda d: MESES[d.month - 1][:3]


# ================================================================ modelos
class Contrato(db.Model):
    __tablename__ = "contratos"
    id = db.Column(db.Integer, primary_key=True)
    empresa_id = db.Column(db.Integer, db.ForeignKey("empresas.id"), nullable=False)
    espacio_id = db.Column(db.Integer, db.ForeignKey("espacios.id"), nullable=False)
    aforo = db.Column(db.Integer, nullable=False, default=1)
    fecha_inicio = db.Column(db.Date, nullable=False)
    fecha_fin = db.Column(db.Date, nullable=False)
    plazo_meses = db.Column(db.Integer, nullable=False, default=1)
    monto_mensual = db.Column(db.Numeric(10, 2), nullable=False)
    detraccion = db.Column(db.Boolean, nullable=False, default=False)
    dia_pago = db.Column(db.Integer, nullable=False, default=1)
    horas_sala = db.Column(db.Integer, nullable=False, default=0)
    horas_oficina = db.Column(db.Integer, nullable=False, default=0)
    impresiones = db.Column(db.Integer, nullable=False, default=0)
    cancelado = db.Column(db.Boolean, nullable=False, default=False)
    fecha_cancelacion = db.Column(db.Date)
    renueva_a_id = db.Column(db.Integer, db.ForeignKey("contratos.id"))
    notas = db.Column(db.String(500))
    creado = db.Column(db.DateTime, default=datetime.utcnow)

    empresa = db.relationship("Empresa", backref=db.backref("contratos", order_by="Contrato.fecha_inicio.desc()"))
    espacio = db.relationship("Espacio")
    cuotas = db.relationship("Cuota", backref="contrato", order_by="Cuota.periodo",
                             cascade="all, delete-orphan")

    # ---------- estado calculado (ya no se escribe a mano)
    @property
    def estado(self):
        hoy = date.today()
        if self.cancelado:
            return "cancelado"
        if self.fecha_fin < hoy:
            return "vencido"
        if self.fecha_inicio > hoy:
            return "proximo"
        if (self.fecha_fin - hoy).days <= DIAS_AVISO:
            return "por_vencer"
        return "en_curso"

    @property
    def vigente(self):
        return self.estado in ("en_curso", "por_vencer", "proximo")

    @property
    def dias_restantes(self):
        return (self.fecha_fin - date.today()).days

    @property
    def progreso(self):
        total = (self.fecha_fin - self.fecha_inicio).days or 1
        pasado = (date.today() - self.fecha_inicio).days
        return max(0, min(100, round(pasado / total * 100)))

    @property
    def cuotas_atrasadas(self):
        return [c for c in self.cuotas if c.estado == "atrasado"]

    @property
    def deuda(self):
        return sum(float(c.monto) for c in self.cuotas_atrasadas)

    @property
    def proxima_cuota(self):
        return next((c for c in self.cuotas if not c.pagado), None)

    @property
    def renovado(self):
        return Contrato.query.filter_by(renueva_a_id=self.id, cancelado=False).first()


class Cuota(db.Model):
    __tablename__ = "cuotas"
    id = db.Column(db.Integer, primary_key=True)
    contrato_id = db.Column(db.Integer, db.ForeignKey("contratos.id"), nullable=False)
    periodo = db.Column(db.Date, nullable=False)      # inicio del mes de servicio que cubre
    vence = db.Column(db.Date, nullable=False)
    monto = db.Column(db.Numeric(10, 2), nullable=False)
    pagado = db.Column(db.Boolean, nullable=False, default=False)
    monto_pagado = db.Column(db.Numeric(10, 2))
    fecha_pago = db.Column(db.Date)
    metodo = db.Column(db.String(30))
    operacion = db.Column(db.String(60))
    nota = db.Column(db.String(255))
    __table_args__ = (db.UniqueConstraint("contrato_id", "periodo"),)

    @property
    def estado(self):
        if self.pagado:
            return "pagado"
        hoy = date.today()
        if self.vence < hoy:
            return "atrasado"
        if (self.vence - hoy).days <= 7:
            return "por_pagar"
        return "pendiente"

    @property
    def dias_atraso(self):
        return (date.today() - self.vence).days


ESTADOS_CONTRATO = {
    "en_curso": ("En curso", "ok"), "por_vencer": ("Por vencer", "am"),
    "proximo": ("Por iniciar", "azul"), "vencido": ("Vencido", "no"), "cancelado": ("Cancelado", "gris"),
}
ESTADOS_CUOTA = {
    "pagado": ("Pagado", "ok"), "atrasado": ("Atrasado", "no"),
    "por_pagar": ("Vence pronto", "am"), "pendiente": ("Pendiente", "gris"),
}
app.jinja_env.globals.update(ESTADOS_CONTRATO=ESTADOS_CONTRATO, ESTADOS_CUOTA=ESTADOS_CUOTA)


# ================================================================ lógica
def regenerar_cuotas(c):
    """Crea una cuota por cada mes del contrato. Conserva las pagadas; ajusta las pendientes."""
    periodos = []
    i = 0
    while True:
        ini = sumar_meses(c.fecha_inicio, i)
        if ini > c.fecha_fin or i > 120:
            break
        ult = calendar.monthrange(ini.year, ini.month)[1]
        vence = date(ini.year, ini.month, min(c.dia_pago, ult))
        if vence < ini:
            if i == 0:  # primera cuota: se paga al empezar
                vence = ini
            else:       # el día de pago ya pasó ese mes → vence el mes siguiente
                sig = sumar_meses(date(ini.year, ini.month, 1), 1)
                vence = date(sig.year, sig.month, min(c.dia_pago, calendar.monthrange(sig.year, sig.month)[1]))
        periodos.append((ini, vence))
        i += 1
    # Hay una cuota por mes: se emparejan por año y mes, no por día exacto. Así, al corregir
    # la fecha de inicio (06/01 → 16/01) se mueve la cuota que ya existe en vez de duplicarla.
    por_mes = {}
    for q in c.cuotas:
        por_mes.setdefault((q.periodo.year, q.periodo.month), []).append(q)
    elegidas = []
    for p, vence in periodos:
        candidatas = por_mes.pop((p.year, p.month), [])
        # primero la pagada; si hay varias, la que ya tiene la fecha correcta
        candidatas.sort(key=lambda q: (not q.pagado, q.periodo != p))
        elegidas.append((p, vence, candidatas[0] if candidatas else None))
        por_mes[(p.year, p.month)] = candidatas[1:]
    for sobrantes in por_mes.values():
        for q in sobrantes:
            if not q.pagado:  # un pago registrado nunca se borra
                c.cuotas.remove(q)
    db.session.flush()  # borra las sobrantes antes de mover fechas (contrato + periodo es único)
    for p, vence, q in elegidas:
        if q is None:
            c.cuotas.append(Cuota(periodo=p, vence=vence, monto=c.monto_mensual))
            continue
        if q.periodo != p or not q.pagado:  # cambiar solo el día de pago no toca lo ya pagado
            q.periodo, q.vence = p, vence
        if not q.pagado:
            q.monto = c.monto_mensual


def es_oficina_exclusiva(espacio):
    return espacio.tipo == "Oficina privada"


def choque_oficina(espacio, ini, fin, excluir_id=None):
    if not es_oficina_exclusiva(espacio):
        return None
    q = Contrato.query.filter(Contrato.espacio_id == espacio.id, Contrato.cancelado.is_(False),
                              Contrato.fecha_inicio <= fin, Contrato.fecha_fin >= ini)
    if excluir_id:
        q = q.filter(Contrato.id != excluir_id)
    return q.first()


def espacios_mensuales():
    lista = Espacio.query.filter_by(activo=True, modalidad="mes").all()
    return sorted(lista, key=lambda e: (e.tipo != "Oficina privada", numero_oficina(e) or 9999, e.nombre))


def numero_oficina(e):
    m = re.search(r"(\d{3,4})", e.nombre)
    return int(m.group(1)) if m else None


# ================================================================ resumen
@app.route("/membresias")
@solo_admin
def membresias():
    hoy = date.today()
    contratos = Contrato.query.order_by(Contrato.fecha_fin.desc()).all()
    # para el listado: el contrato más reciente de cada empresa+espacio, salvo que se pida el historial
    vigentes = [c for c in contratos if c.vigente]
    ini_mes = date(hoy.year, hoy.month, 1)
    fin_mes = sumar_meses(ini_mes, 1) - timedelta(days=1)
    # cuotas del mes de servicio actual (igual que la grilla de pagos)
    cuotas_mes = Cuota.query.filter(Cuota.periodo >= ini_mes, Cuota.periodo <= fin_mes).all()
    cuotas_mes = [q for q in cuotas_mes if not q.contrato.cancelado or q.pagado]
    atrasadas = [q for c in contratos for q in c.cuotas_atrasadas]

    oficinas = [e for e in Espacio.query.filter_by(activo=True, tipo="Oficina privada").all()]
    oficinas.sort(key=lambda e: (numero_oficina(e) or 9999, e.nombre))
    ocupacion = {}
    for c in vigentes:
        if c.espacio.tipo == "Oficina privada":
            actual = ocupacion.get(c.espacio_id)
            if not actual or (c.estado != "proximo" and actual.estado == "proximo"):
                ocupacion[c.espacio_id] = c
    pisos = {}
    for e in oficinas:
        n = numero_oficina(e)
        pisos.setdefault(f"Piso {n // 100}" if n else "Otras", []).append(e)

    kpi = {
        "ocupadas": sum(1 for e in oficinas if e.id in ocupacion and ocupacion[e.id].estado != "proximo"),
        "oficinas": len(oficinas),
        "ingreso": sum(float(c.monto_mensual) for c in vigentes if c.estado != "proximo"),
        "esperado_mes": sum(float(q.monto) for q in cuotas_mes),
        "cobrado_mes": sum(float(q.monto_pagado or q.monto) for q in cuotas_mes if q.pagado),
        "deuda": sum(float(q.monto) for q in atrasadas),
        "deudores": len({q.contrato.empresa_id for q in atrasadas}),
        "por_vencer": sum(1 for c in contratos if c.estado == "por_vencer" and not c.renovado),
    }
    pref = None
    if request.args.get("nueva"):
        pref = {"espacio_id": request.args.get("espacio", type=int)}
        cli = db.session.get(Empresa, request.args.get("cliente", type=int) or 0)
        if cli:
            pref["cliente"] = cliente_json(cli)
    inactivas = Espacio.query.filter_by(activo=False, tipo="Oficina privada").order_by(Espacio.nombre).all()
    return render_template("membresias.html", contratos=contratos, kpi=kpi, pisos=pisos,
                           ocupacion=ocupacion, hoy=hoy, pref=pref, inactivas=inactivas)


# ================================================================ crear / editar (ventana emergente)
def contrato_pref(c, renovar=False):
    """Datos para precargar la ventana de membresía."""
    d = {"id": None if renovar else c.id, "cliente": cliente_json(c.empresa), "espacio_id": c.espacio_id,
         "aforo": c.aforo, "plazo_meses": c.plazo_meses, "monto_mensual": float(c.monto_mensual),
         "detraccion": c.detraccion, "dia_pago": c.dia_pago, "horas_sala": c.horas_sala,
         "horas_oficina": c.horas_oficina, "impresiones": c.impresiones, "notas": c.notas or "",
         "fecha_inicio": c.fecha_inicio.isoformat(), "fecha_fin": c.fecha_fin.isoformat()}
    if renovar:
        ini = c.fecha_fin + timedelta(days=1)
        d.update(fecha_inicio=ini.isoformat(), fecha_fin=fin_por_plazo(ini, c.plazo_meses).isoformat(),
                 renueva_a_id=c.id, notas="", titulo="Renovar membresía")
    else:
        d["titulo"] = "Editar membresía"
    return d


def mem_espacios():
    return [{"id": e.id, "nombre": e.nombre, "tipo": e.tipo, "capacidad": e.capacidad}
            for e in espacios_mensuales()]


app.jinja_env.globals.update(mem_espacios=mem_espacios, PLAZOS=PLAZOS)


@app.route("/api/membresias", methods=["POST"])
@app.route("/api/membresias/<int:cid>", methods=["POST"])
@solo_admin
def api_membresia_guardar(cid=None):
    c = db.session.get(Contrato, cid) if cid else None
    if cid and not c:
        return {"error": "La membresía no existe."}, 404
    d = request.get_json(silent=True) or {}
    try:
        espacio = db.session.get(Espacio, int(d["espacio_id"]))
        ini = datetime.strptime(d["fecha_inicio"], "%Y-%m-%d").date()
        plazo = max(1, int(d.get("plazo_meses") or 1))
        fin = datetime.strptime(d["fecha_fin"], "%Y-%m-%d").date() if d.get("fecha_fin") else fin_por_plazo(ini, plazo)
        monto = float(d.get("monto_mensual") or 0)
        dia = int(d.get("dia_pago") or 1)
        aforo = max(1, int(d.get("aforo") or 1))
        horas_sala = max(0, int(d.get("horas_sala") or 0))
        horas_oficina = max(0, int(d.get("horas_oficina") or 0))
        impresiones = max(0, int(d.get("impresiones") or 0))
    except (KeyError, ValueError, TypeError):
        return {"error": "Revisa oficina, fechas y montos."}, 400
    if not espacio:
        return {"error": "Elige la oficina o plan."}, 400
    if fin <= ini:
        return {"error": "La fecha de fin debe ser posterior a la de inicio."}, 400
    if monto <= 0:
        return {"error": "Escribe el costo mensual."}, 400
    if not 1 <= dia <= 31:
        return {"error": "El día de pago debe estar entre 1 y 31."}, 400
    choque = choque_oficina(espacio, ini, fin, excluir_id=c.id if c else None)
    if choque:
        return {"error": f"{espacio.nombre} ya está alquilada a {choque.empresa.razon_social} del "
                         f"{choque.fecha_inicio:%d/%m/%Y} al {choque.fecha_fin:%d/%m/%Y}."}, 409
    cliente, err = obtener_cliente(d)
    if err:
        db.session.rollback()
        return {"error": err}, 400
    nuevo = c is None
    if nuevo:
        c = Contrato(renueva_a_id=d.get("renueva_a_id") or None)
        db.session.add(c)
    c.empresa = cliente
    c.espacio_id, c.aforo, c.fecha_inicio, c.fecha_fin, c.plazo_meses = espacio.id, aforo, ini, fin, plazo
    c.monto_mensual, c.detraccion, c.dia_pago = monto, bool(d.get("detraccion")), dia
    c.horas_sala, c.horas_oficina, c.impresiones = horas_sala, horas_oficina, impresiones
    c.notas = (d.get("notas") or "").strip()[:500] or None
    db.session.flush()
    regenerar_cuotas(c)
    db.session.commit()
    flash("Membresía creada." if nuevo else "Membresía actualizada.", "ok")
    return {"url": url_for("membresia_detalle", cid=c.id)}


# enlaces antiguos → abren la ventana correspondiente
@app.route("/membresias/nueva")
@solo_admin
def membresia_form():
    return redirect(url_for("membresias", nueva=1, espacio=request.args.get("espacio"), cliente=request.args.get("cliente")))


@app.route("/membresias/<int:cid>/editar")
@solo_admin
def membresia_editar(cid):
    return redirect(url_for("membresia_detalle", cid=cid, editar=1))


# ================================================================ oficinas (desde el mapa)
@app.route("/api/oficinas", methods=["POST"])
@app.route("/api/oficinas/<int:eid>", methods=["POST"])
@solo_admin
def api_oficina_guardar(eid=None):
    d = request.get_json(silent=True) or {}
    e = db.session.get(Espacio, eid) if eid else Espacio(tipo="Oficina privada", modalidad="mes", activo=True)
    if eid and (not e or e.tipo != "Oficina privada"):
        return {"error": "Esa oficina no existe."}, 404
    nombre = (d.get("nombre") or "").strip()
    if re.fullmatch(r"\d{2,4}", nombre):          # si escriben solo "206" → "Oficina 206"
        nombre = f"Oficina {nombre}"
    if not nombre:
        return {"error": "Escribe el número o nombre de la oficina."}, 400
    dup = Espacio.query.filter(db.func.lower(Espacio.nombre) == nombre.lower(), Espacio.id != (e.id or 0)).first()
    if dup:
        return {"error": f"Ya existe un espacio llamado {dup.nombre}."}, 400
    try:
        e.capacidad = max(1, int(d.get("capacidad") or 1))
        e.precio_dia = max(0.0, float(d["precio_dia"])) if d.get("precio_dia") not in (None, "") else None
        e.precio_hora = max(0.0, float(d.get("precio_mes") or 0))   # en oficinas mensuales es el precio de referencia por mes
    except (TypeError, ValueError):
        return {"error": "Revisa capacidad y precios."}, 400
    e.nombre = nombre[:120]
    e.descripcion = (d.get("descripcion") or "").strip()[:255] or None
    if not eid:
        db.session.add(e)
    db.session.commit()
    flash(f"{e.nombre} {'actualizada' if eid else 'agregada'}.", "ok")
    return {"ok": True}


@app.route("/api/oficinas/<int:eid>/estado", methods=["POST"])
@solo_admin
def api_oficina_estado(eid):
    e = db.session.get(Espacio, eid)
    if not e or e.tipo != "Oficina privada":
        return {"error": "Esa oficina no existe."}, 404
    if e.activo:
        vigente = next((c for c in Contrato.query.filter_by(espacio_id=e.id, cancelado=False).all() if c.vigente), None)
        if vigente:
            return {"error": f"No se puede desactivar: {e.nombre} tiene membresía con {vigente.empresa.razon_social} "
                             f"hasta el {vigente.fecha_fin:%d/%m/%Y}."}, 409
    e.activo = not e.activo
    db.session.commit()
    flash(f"{e.nombre} {'activada' if e.activo else 'desactivada: ya no aparece en el mapa ni en reservas'}.", "ok")
    return {"ok": True}


# ================================================================ ficha
@app.route("/membresias/<int:cid>")
@solo_admin
def membresia_detalle(cid):
    c = db.session.get(Contrato, cid) or abort(404)
    otros = [x for x in c.empresa.contratos if x.id != c.id]
    return render_template("membresia_detalle.html", c=c, otros=otros, metodos=METODOS, hoy=date.today(),
                           pref_editar=contrato_pref(c), pref_renovar=contrato_pref(c, renovar=True),
                           abrir=("editar" if request.args.get("editar") else "renovar" if request.args.get("renovar") else None))


@app.route("/membresias/<int:cid>/cancelar", methods=["POST"])
@solo_admin
def membresia_cancelar(cid):
    c = db.session.get(Contrato, cid) or abort(404)
    try:
        cuando = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
    except ValueError:
        cuando = date.today()
    c.cancelado, c.fecha_cancelacion = True, cuando
    # se quitan las cuotas aún no pagadas de los meses posteriores a la cancelación
    for q in list(c.cuotas):
        if not q.pagado and q.periodo > cuando:
            c.cuotas.remove(q)
    db.session.commit()
    flash(f"Membresía cancelada desde el {cuando:%d/%m/%Y}.", "ok")
    return redirect(url_for("membresia_detalle", cid=c.id))


@app.route("/membresias/<int:cid>/reactivar", methods=["POST"])
@solo_admin
def membresia_reactivar(cid):
    c = db.session.get(Contrato, cid) or abort(404)
    choque = choque_oficina(c.espacio, c.fecha_inicio, c.fecha_fin, excluir_id=c.id)
    if choque:
        flash(f"No se puede reactivar: {c.espacio.nombre} ya está alquilada a {choque.empresa.razon_social}.", "error")
    else:
        c.cancelado, c.fecha_cancelacion = False, None
        regenerar_cuotas(c)
        db.session.commit()
        flash("Membresía reactivada.", "ok")
    return redirect(url_for("membresia_detalle", cid=c.id))


# ================================================================ pagos
@app.route("/cuotas/<int:qid>/pagar", methods=["POST"])
@solo_admin
def cuota_pagar(qid):
    q = db.session.get(Cuota, qid) or abort(404)
    f = request.form
    try:
        q.fecha_pago = datetime.strptime(f.get("fecha_pago", ""), "%Y-%m-%d").date()
        q.monto_pagado = float(f.get("monto") or q.monto)
    except ValueError:
        flash("Revisa la fecha y el monto del pago.", "error")
        return redirect(request.referrer or url_for("membresias"))
    editado, q.pagado = q.pagado, True
    q.metodo = f.get("metodo") if f.get("metodo") in METODOS else None
    q.operacion = f.get("operacion", "").strip()[:60] or None
    q.nota = f.get("nota", "").strip()[:255] or None
    db.session.commit()
    flash(f"Pago de {q.contrato.empresa.razon_social} ({MESES[q.periodo.month - 1]}) {'actualizado' if editado else 'registrado'}.", "ok")
    return redirect(request.referrer or url_for("membresia_detalle", cid=q.contrato_id))


@app.route("/membresias/<int:cid>/fechas-pago", methods=["POST"])
@solo_admin
def membresia_fechas_pago(cid):
    """Corrige de una vez la fecha en que se pagó cada cuota ya pagada."""
    c = db.session.get(Contrato, cid) or abort(404)
    cambios = 0
    try:
        for q in c.cuotas:
            valor = request.form.get(f"fecha_{q.id}")
            if not q.pagado or valor is None:
                continue
            nueva = datetime.strptime(valor, "%Y-%m-%d").date()
            if nueva != q.fecha_pago:
                q.fecha_pago = nueva
                cambios += 1
    except ValueError:
        db.session.rollback()
        flash("Revisa las fechas: hay una vacía o inválida. No se guardó ningún cambio.", "error")
        return redirect(url_for("membresia_detalle", cid=cid))
    db.session.commit()
    flash(f"Fechas de pago actualizadas: {cambios}." if cambios else "No había fechas por cambiar.", "ok")
    return redirect(url_for("membresia_detalle", cid=cid))


@app.route("/cuotas/<int:qid>/anular", methods=["POST"])
@solo_admin
def cuota_anular(qid):
    q = db.session.get(Cuota, qid) or abort(404)
    q.pagado, q.fecha_pago, q.monto_pagado, q.metodo, q.operacion = False, None, None, None, None
    db.session.commit()
    flash("Se deshizo el pago; la cuota vuelve a quedar pendiente.", "ok")
    return redirect(request.referrer or url_for("membresia_detalle", cid=q.contrato_id))


@app.route("/membresias/pagos")
@solo_admin
def membresias_pagos():
    anio = request.args.get("anio", type=int) or date.today().year
    ini, fin = date(anio, 1, 1), date(anio, 12, 31)
    contratos = Contrato.query.filter(Contrato.fecha_inicio <= fin, Contrato.fecha_fin >= ini) \
        .order_by(Contrato.fecha_inicio).all()
    filas = []
    for c in contratos:
        por_mes = {}
        for q in c.cuotas:
            if q.periodo.year == anio:
                por_mes[q.periodo.month] = q
        if por_mes or not c.cancelado:
            filas.append((c, por_mes))
    filas.sort(key=lambda x: (x[0].empresa.razon_social.lower(), x[0].fecha_inicio))
    totales = [{"esperado": 0.0, "cobrado": 0.0} for _ in range(12)]
    for _, por_mes in filas:
        for m, q in por_mes.items():
            totales[m - 1]["esperado"] += float(q.monto)
            if q.pagado:
                totales[m - 1]["cobrado"] += float(q.monto_pagado or q.monto)
    return render_template("membresias_pagos.html", anio=anio, filas=filas, totales=totales,
                           metodos=METODOS, meses=MESES, hoy=date.today())


# ================================================================ avisos para el panel
def avisos_membresias():
    contratos = Contrato.query.filter(Contrato.cancelado.is_(False)).all()
    atrasadas = [q for c in contratos for q in c.cuotas_atrasadas]
    por_vencer = [c for c in contratos if c.estado == "por_vencer" and not c.renovado]
    return {"atrasadas": len(atrasadas), "deuda": sum(float(q.monto) for q in atrasadas),
            "por_vencer": len(por_vencer)}


app.jinja_env.globals["avisos_membresias"] = avisos_membresias
