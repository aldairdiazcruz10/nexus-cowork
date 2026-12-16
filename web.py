"""Página web pública, ajustes del negocio, fotos de espacios y contactos desde la web."""
import io
import re
from datetime import date, datetime
from urllib.parse import quote

from flask import render_template, request, redirect, url_for, flash, abort, g, Response, session

from app import app, db, Espacio, solo_admin, COLORES_TIPO

AJUSTES_DEF = {
    "whatsapp": ("51982170133", "WhatsApp que recibe los contactos (con código de país)"),
    "direccion": ("Av. José Balta 506, Chiclayo 14001", "Dirección"),
    "horario_txt": ("Lunes a sábado · 8:00 a 20:00", "Horario que se muestra en la web"),
    "hora_apertura": ("08:00", "Hora de apertura (reservas)"),
    "hora_cierre": ("20:00", "Hora de cierre (reservas)"),
    "domingo_abierto": ("no", "¿Se atiende los domingos? (si/no)"),
    "wifi_red": ("", "Nombre de la red Wi-Fi para clientes"),
    "wifi_clave": ("", "Clave del Wi-Fi para clientes"),
    "email": ("", "Correo de contacto"),
    "instagram": ("", "Instagram (usuario o enlace)"),
    "facebook": ("", "Facebook (enlace)"),
    "maps": ("https://maps.google.com/?q=Av.+Jos%C3%A9+Balta+506,+Chiclayo", "Enlace de Google Maps"),
}


class Ajuste(db.Model):
    __tablename__ = "ajustes"
    clave = db.Column(db.String(40), primary_key=True)
    valor = db.Column(db.String(500))


def ajustes():
    """Todos los ajustes (con valores por defecto), una sola consulta por pedido."""
    if "_ajustes" not in g:
        vals = {k: v[0] for k, v in AJUSTES_DEF.items()}
        try:
            vals.update({a.clave: a.valor or "" for a in Ajuste.query.all()})
        except Exception:
            db.session.rollback()
        g._ajustes = vals
    return g._ajustes


def horario():
    """(hora de apertura, hora de cierre, ¿abre domingo?) en horas enteras."""
    a = ajustes()
    def h(s, d):
        try:
            return int(s.split(":")[0])
        except (ValueError, AttributeError):
            return d
    ini, fin = h(a["hora_apertura"], 8), h(a["hora_cierre"], 20)
    if fin <= ini:
        ini, fin = 8, 20
    return ini, fin, a["domingo_abierto"].strip().lower() in ("si", "sí", "1", "true")


def wa_link(numero, texto=""):
    n = re.sub(r"\D", "", numero or "")
    if len(n) == 9:
        n = "51" + n
    return f"https://wa.me/{n}" + (f"?text={quote(texto)}" if texto else "")


app.jinja_env.globals.update(ajustes=ajustes, wa_link=wa_link, horario=horario)


# ================================================================ fotos de espacios (en la base de datos)
class EspacioFoto(db.Model):
    __tablename__ = "espacio_fotos"
    id = db.Column(db.Integer, primary_key=True)
    espacio_id = db.Column(db.Integer, db.ForeignKey("espacios.id"), index=True)
    orden = db.Column(db.Integer, nullable=False, default=0)
    mime = db.Column(db.String(30), nullable=False, default="image/jpeg")
    datos = db.Column(db.LargeBinary, nullable=False)
    creado = db.Column(db.DateTime, default=datetime.now)


def fotos_de(espacio_ids):
    if not espacio_ids:
        return {}
    res = {}
    for f in (EspacioFoto.query.with_entities(EspacioFoto.id, EspacioFoto.espacio_id)
              .filter(EspacioFoto.espacio_id.in_(espacio_ids)).order_by(EspacioFoto.orden, EspacioFoto.id).all()):
        res.setdefault(f.espacio_id, []).append(url_for("media_foto", fid=f.id))
    return res


app.jinja_env.globals["fotos_de"] = fotos_de


@app.route("/media/foto/<int:fid>.jpg")
def media_foto(fid):
    f = db.session.get(EspacioFoto, fid) or abort(404)
    r = Response(f.datos, mimetype=f.mime)
    r.headers["Cache-Control"] = "public, max-age=604800"
    return r


def comprimir_imagen(archivo, lado=1600):
    from PIL import Image, ImageOps
    im = Image.open(archivo)
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((lado, lado))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82, optimize=False, progressive=True)
    return buf.getvalue()


@app.route("/api/espacios/<int:eid>/fotos", methods=["POST"])
@solo_admin
def api_foto_subir(eid):
    e = db.session.get(Espacio, eid)
    if not e:
        return {"error": "El espacio no existe."}, 404
    archivos = request.files.getlist("fotos")
    if not archivos:
        return {"error": "Elige al menos una foto."}, 400
    n = EspacioFoto.query.filter_by(espacio_id=eid).count()
    for a in archivos[:10]:
        try:
            datos = comprimir_imagen(a.stream)
        except Exception:
            return {"error": f"No se pudo leer la imagen {a.filename}."}, 400
        n += 1
        db.session.add(EspacioFoto(espacio_id=eid, orden=n, datos=datos))
    db.session.commit()
    return {"fotos": fotos_de([eid]).get(eid, [])}


@app.route("/api/fotos/<int:fid>/eliminar", methods=["POST"])
@solo_admin
def api_foto_eliminar(fid):
    f = db.session.get(EspacioFoto, fid)
    if not f:
        return {"error": "La foto no existe."}, 404
    eid = f.espacio_id
    db.session.delete(f)
    db.session.commit()
    return {"fotos": fotos_de([eid]).get(eid, [])}


# ================================================================ contactos desde la web
class ContactoWeb(db.Model):
    __tablename__ = "contactos_web"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    telefono = db.Column(db.String(40))
    empresa = db.Column(db.String(160))
    servicio = db.Column(db.String(80))
    fecha = db.Column(db.String(40))
    mensaje = db.Column(db.String(1000))
    estado = db.Column(db.String(12), nullable=False, default="nuevo")   # nuevo | contactado | cerrado
    creado = db.Column(db.DateTime, default=datetime.now)


@app.route("/api/contacto", methods=["POST"])
def api_contacto():
    d = request.get_json(silent=True) or {}
    if d.get("web"):                     # campo trampa para bots
        return {"url": wa_link(ajustes()["whatsapp"])}
    nombre = (d.get("nombre") or "").strip()[:120]
    tel = (d.get("telefono") or "").strip()[:40]
    if not nombre or len(re.sub(r"\D", "", tel)) < 6:
        return {"error": "Escribe tu nombre y un teléfono para poder responderte."}, 400
    envios = session.get("contactos", 0)
    if envios >= 6:
        return {"error": "Ya recibimos tus mensajes. Escríbenos directo por WhatsApp."}, 429
    session["contactos"] = envios + 1
    c = ContactoWeb(nombre=nombre, telefono=tel, empresa=(d.get("empresa") or "").strip()[:160] or None,
                    servicio=(d.get("servicio") or "").strip()[:80] or None, fecha=(d.get("fecha") or "").strip()[:40] or None,
                    mensaje=(d.get("mensaje") or "").strip()[:1000] or None)
    db.session.add(c)
    db.session.commit()
    partes = [f"Hola Nexus Cowork 👋, soy {nombre}" + (f" de {c.empresa}" if c.empresa else "") + "."]
    if c.servicio:
        partes.append(f"Me interesa: {c.servicio}.")
    if c.fecha:
        partes.append(f"Fecha tentativa: {c.fecha}.")
    if c.mensaje:
        partes.append(c.mensaje)
    partes.append(f"Mi número: {tel}")
    return {"url": wa_link(ajustes()["whatsapp"], "\n".join(partes))}


# ================================================================ página pública
def oferta_web():
    """Espacios agrupados por tipo para la web, con fotos y precio 'desde'."""
    activos = Espacio.query.filter_by(activo=True).all()
    grupos = {}
    for e in activos:
        grupos.setdefault(e.tipo, []).append(e)
    fotos = fotos_de([e.id for e in activos])
    orden = ["Oficina privada", "Sala de reuniones", "Auditorio", "Escritorio flex", "Espacio flex", "Escritorio fijo",
             "Zona flex taller", "Oficina virtual", "Convenio"]
    lounge = [url_for("static", filename=f"img/web/lounge-{n}.jpg") for n in (0, 3, 6, 9, 14)]
    flex_n = 0   # para que cada tipo «flex» sin fotos propias arranque con una foto de portada distinta
    res = []
    for tipo in sorted(grupos, key=lambda t: orden.index(t) if t in orden else 99):
        es = grupos[tipo]
        imgs = [u for e in es for u in fotos.get(e.id, [])]
        if not imgs and tipo in ("Espacio flex", "Escritorio flex", "Zona flex taller"):
            k = (flex_n * 2) % len(lounge)
            imgs = lounge[k:] + lounge[:k]
            flex_n += 1
        precios = []
        for e in es:
            if e.alquiler_diario and e.precio_dia:
                precios.append((float(e.precio_dia), "día"))
            elif float(e.precio_hora or 0) > 0:
                precios.append((float(e.precio_hora), {"hora": "hora", "dia": "día", "mes": "mes"}[e.modalidad]))
        desde = min(precios) if precios else None
        desc = next((e.descripcion for e in es if e.descripcion), "")
        res.append({"tipo": tipo, "cantidad": len(es), "capacidad": max(e.capacidad for e in es),
                    "fotos": imgs, "desde": desde, "descripcion": desc, "color": COLORES_TIPO.get(tipo, "#5F6368"),
                    "modalidades": sorted({"por mes" if e.modalidad == "mes" else ("por hora" if e.modalidad == "hora" else "por día") for e in es}
                                          | ({"por día"} if any(e.alquiler_diario for e in es) else set()))})
    return res


@app.route("/")
def web():
    return render_template("web.html", oferta=oferta_web(), a=ajustes(),
                           lounge=[url_for("static", filename=f"img/web/lounge-{n}.jpg") for n in (0, 3, 6, 9, 12, 14)])


# ================================================================ ajustes (administración)
@app.route("/ajustes", methods=["GET", "POST"])
@solo_admin
def ajustes_pagina():
    if request.method == "POST":
        for k in AJUSTES_DEF:
            if k in request.form:
                v = request.form.get(k, "").strip()[:500]
                if k in ("hora_apertura", "hora_cierre") and not re.fullmatch(r"\d{1,2}:\d{2}", v):
                    flash("Escribe las horas como 08:00 o 20:00.", "error")
                    return redirect(url_for("ajustes_pagina"))
                a = db.session.get(Ajuste, k) or Ajuste(clave=k)
                a.valor = v
                db.session.add(a)
        db.session.commit()
        g.pop("_ajustes", None)
        flash("Ajustes guardados.", "ok")
        return redirect(url_for("ajustes_pagina"))
    return render_template("ajustes.html", a=ajustes(), defs=AJUSTES_DEF)
