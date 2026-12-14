"""Clientes: directorio único de empresas (RUC) y personas (DNI/CE).
Lo usan Membresías (empresas fijas) y Reservas (alquiler diario)."""
import re
from datetime import date, datetime

from flask import render_template, request, abort, g

from app import app, db, solo_admin

TIPOS_DOC = {"RUC": 11, "DNI": 8, "CE": None}


class Empresa(db.Model):
    """Cliente. La tabla se llama 'empresas' por compatibilidad, pero guarda empresas y personas."""
    __tablename__ = "empresas"
    id = db.Column(db.Integer, primary_key=True)
    tipo_doc = db.Column(db.String(5), nullable=False, default="RUC")   # RUC | DNI | CE
    ruc = db.Column(db.String(15))                                      # número de documento
    razon_social = db.Column(db.String(160), nullable=False)            # razón social o nombre completo
    representante = db.Column(db.String(160))
    email = db.Column(db.String(160))
    telefono = db.Column(db.String(40))
    direccion_sunat = db.Column(db.String(10), nullable=False, default="otra")  # nexus | otra
    notas = db.Column(db.String(500))
    creado = db.Column(db.DateTime, default=datetime.now)  # hora local (TZ=America/Lima)

    @property
    def nombre(self):
        return self.razon_social

    @property
    def documento(self):
        return self.ruc

    @property
    def es_empresa(self):
        return self.tipo_doc == "RUC"

    @property
    def membresias_vigentes(self):
        return [c for c in getattr(self, "contratos", []) if c.vigente]

    @property
    def es_fijo(self):
        return bool(self.membresias_vigentes)

    @property
    def iniciales(self):
        partes = [p for p in re.split(r"\s+", self.razon_social or "") if p[:1].isalnum()]
        return "".join(p[0] for p in partes[:2]).upper() or "?"


Cliente = Empresa


# ================================================================ validación
def limpiar_doc(tipo, numero):
    numero = (numero or "").strip().upper()
    return re.sub(r"\D", "", numero) if tipo in ("RUC", "DNI") else re.sub(r"[^0-9A-Z]", "", numero)


def aplicar_datos_cliente(d, cli=None):
    """Valida y copia los datos de un dict al cliente. Devuelve (cliente, lista_de_errores)."""
    errores = []
    tipo = d.get("tipo_doc") if d.get("tipo_doc") in TIPOS_DOC else "DNI"
    doc = limpiar_doc(tipo, d.get("documento"))
    nombre = (d.get("nombre") or "").strip()
    if not nombre:
        errores.append("Escribe la razón social." if tipo == "RUC" else "Escribe el nombre completo.")
    if not doc:
        errores.append(f"Escribe el número de {tipo}.")
    elif TIPOS_DOC[tipo] and len(doc) != TIPOS_DOC[tipo]:
        errores.append(f"El {tipo} debe tener {TIPOS_DOC[tipo]} dígitos.")
    elif tipo == "CE" and not 8 <= len(doc) <= 12:
        errores.append("El carné de extranjería debe tener entre 8 y 12 caracteres.")
    email = (d.get("email") or "").strip()
    if email and "@" not in email:
        errores.append("El correo no es válido.")
    if doc and not errores:
        dup = Empresa.query.filter(Empresa.ruc == doc, Empresa.id != (cli.id if cli and cli.id else 0)).first()
        if dup:
            errores.append(f"Ya existe un cliente con el {tipo} {doc}: {dup.razon_social}.")
    if errores:
        return cli, errores
    cli = cli or Empresa()
    cli.tipo_doc, cli.ruc, cli.razon_social = tipo, doc, nombre[:160]
    cli.representante = ((d.get("representante") or "").strip()[:160] or None) if tipo == "RUC" else None
    cli.email = email[:160] or None
    cli.telefono = (d.get("telefono") or "").strip()[:40] or None
    cli.direccion_sunat = "nexus" if (tipo == "RUC" and d.get("direccion_sunat") == "nexus") else "otra"
    if "notas" in d:
        cli.notas = (d.get("notas") or "").strip()[:500] or None
    return cli, []


def obtener_cliente(d, requerido=True):
    """Desde un pedido con cliente_id o cliente_nuevo={...}. Devuelve (cliente|None, error|None)."""
    if d.get("cliente_id"):
        cli = db.session.get(Empresa, int(d["cliente_id"]))
        return (cli, None) if cli else (None, "Ese cliente no existe.")
    if isinstance(d.get("cliente_nuevo"), dict):
        cli, errores = aplicar_datos_cliente(d["cliente_nuevo"])
        if errores:
            return None, errores[0]
        db.session.add(cli)
        db.session.flush()
        return cli, None
    return (None, "Elige o registra al cliente.") if requerido else (None, None)


def cliente_json(c, detalle=False):
    from app import Reserva
    j = {"id": c.id, "tipo_doc": c.tipo_doc, "documento": c.ruc, "nombre": c.razon_social,
         "representante": c.representante, "email": c.email, "telefono": c.telefono,
         "direccion_sunat": c.direccion_sunat, "notas": c.notas, "iniciales": c.iniciales,
         "fijo": c.es_fijo}
    if detalle:
        q = Reserva.query.filter_by(cliente_id=c.id, estado="confirmada")
        j["visitas"] = q.count()
        ultima = q.order_by(Reserva.fecha.desc()).first()
        j["ultima_visita"] = ultima.fecha.strftime("%d/%m/%Y") if ultima else None
    return j


# ================================================================ API (para los modales)
@app.route("/api/clientes")
@solo_admin
def api_clientes():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return {"clientes": []}
    solo_num = re.sub(r"\D", "", q)
    filtro = Empresa.razon_social.ilike(f"%{q}%")
    if solo_num and len(solo_num) >= 3:
        filtro = db.or_(filtro, Empresa.ruc.like(f"{solo_num}%"))
    lista = Empresa.query.filter(filtro).order_by(Empresa.razon_social).limit(8).all()
    exacto = next((c for c in lista if c.ruc == solo_num), None) if solo_num else None
    if exacto:
        lista = [exacto] + [c for c in lista if c is not exacto]
    return {"clientes": [cliente_json(c, detalle=True) for c in lista]}


@app.route("/api/clientes", methods=["POST"])
@app.route("/api/clientes/<int:cid>", methods=["POST"])
@solo_admin
def api_cliente_guardar(cid=None):
    cli = None
    if cid:
        cli = db.session.get(Empresa, cid)
        if not cli:
            return {"error": "Ese cliente no existe."}, 404
    cli, errores = aplicar_datos_cliente(request.get_json(silent=True) or {}, cli)
    if errores:
        return {"error": errores[0]}, 400
    if not cid:
        db.session.add(cli)
    db.session.commit()
    return {"cliente": cliente_json(cli, detalle=True)}, 200 if cid else 201


# ================================================================ páginas
@app.route("/clientes")
@solo_admin
def clientes():
    from app import Reserva
    lista = Empresa.query.order_by(Empresa.razon_social).all()
    visitas = dict(db.session.query(Reserva.cliente_id, db.func.count(Reserva.id))
                   .filter(Reserva.estado == "confirmada", Reserva.cliente_id.isnot(None))
                   .group_by(Reserva.cliente_id).all())
    ultimas = dict(db.session.query(Reserva.cliente_id, db.func.max(Reserva.fecha))
                   .filter(Reserva.estado == "confirmada", Reserva.cliente_id.isnot(None))
                   .group_by(Reserva.cliente_id).all())
    return render_template("clientes.html", clientes=lista, visitas=visitas, ultimas=ultimas)


@app.route("/clientes/<int:cid>")
@solo_admin
def cliente_ficha(cid):
    from app import Reserva
    c = db.session.get(Empresa, cid) or abort(404)
    reservas = Reserva.query.filter_by(cliente_id=c.id).order_by(Reserva.fecha.desc(), Reserva.hora_inicio.desc()).limit(100).all()
    activas = [r for r in reservas if r.estado == "confirmada"]
    resumen = {
        "visitas": len(activas),
        "gastado": sum(float(r.monto or 0) for r in activas if r.pagado),
        "por_cobrar": sum(float(r.total or 0) for r in activas if not r.pagado and r.fecha <= date.today()),
        "membresias": sum(float(q.monto_pagado or q.monto) for con in c.contratos for q in con.cuotas if q.pagado),
    }
    return render_template("cliente_ficha.html", c=c, reservas=reservas, resumen=resumen,
                           cliente_data=cliente_json(c, detalle=True), hoy=date.today())
