/* Calendario de reservas — Nexus Cowork (estilo Google Calendar) */
(() => {
  'use strict';

  // ------------------------------------------------------------ constantes
  const H_INI = CAL.hIni ?? 8, H_FIN = CAL.hFin ?? 20;   // horario de atención (Ajustes)
  const cerrado = d => d.getDay() === 0 && !CAL.domingo;
  const PX_H = 48;                       // alto de una hora
  const PASO = 15;                       // minutos de ajuste
  const DOW = ['DOM', 'LUN', 'MAR', 'MIÉ', 'JUE', 'VIE', 'SÁB'];
  const DOW_1 = ['D', 'L', 'M', 'X', 'J', 'V', 'S'];
  const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto',
                 'septiembre', 'octubre', 'noviembre', 'diciembre'];
  const DIAS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
  const esMovil = () => window.matchMedia('(max-width: 860px)').matches;

  const $ = (s, r = document) => r.querySelector(s);
  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // ------------------------------------------------------------ fechas
  const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const parse = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const addDias = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const inicioSemana = d => addDias(d, -d.getDay());
  const hoy = () => { const n = new Date(); return new Date(n.getFullYear(), n.getMonth(), n.getDate()); };
  const mismoDia = (a, b) => ymd(a) === ymd(b);
  const aMin = s => { const [h, m] = s.split(':').map(Number); return h * 60 + m; };
  const aHora = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
  const ahoraMin = () => { const n = new Date(); return n.getHours() * 60 + n.getMinutes(); };
  const hora12 = m => { const h = Math.floor(m / 60), mm = m % 60; const s = h >= 12 ? 'p. m.' : 'a. m.'; const h12 = h % 12 || 12; return mm ? `${h12}:${String(mm).padStart(2, '0')} ${s}` : `${h12} ${s}`; };
  const fechaLarga = d => `${DIAS[d.getDay()]}, ${d.getDate()} de ${MESES[d.getMonth()]}`;

  // ------------------------------------------------------------ estado
  const guardado = (() => { try { return JSON.parse(localStorage.getItem('nexus-cal') || '{}'); } catch { return {}; } })();
  const params = new URLSearchParams(location.search);
  const st = {
    vista: params.get('vista') || guardado.vista || (esMovil() ? 'dia' : 'semana'),
    fecha: params.get('fecha') ? parse(params.get('fecha')) : hoy(),
    miniMes: null,
    ocultos: new Set(guardado.ocultos || []),
    eventos: [],
    bloqueos: [],
    rango: null,
  };
  const VISTAS = { dia: 'Día', espacios: 'Por espacio', semana: 'Semana', mes: 'Mes' };
  if (!VISTAS[st.vista]) st.vista = 'semana';
  st.miniMes = new Date(st.fecha.getFullYear(), st.fecha.getMonth(), 1);
  const persistir = () => { try { localStorage.setItem('nexus-cal', JSON.stringify({ vista: st.vista, ocultos: [...st.ocultos] })); } catch {} };

  const espacioPorId = id => CAL.espacios.find(e => e.id === id);
  const colorTexto = hex => { const n = parseInt(hex.slice(1), 16); const r = n >> 16, g = (n >> 8) & 255, b = n & 255; return (0.299 * r + 0.587 * g + 0.114 * b) > 165 ? '#1f1f1f' : '#fff'; };

  // ------------------------------------------------------------ color según el estado
  // verde: pagada · amarillo: falta cobrar (aunque ya haya terminado) · gris: cumplida · azul: sin costo
  const ESTADOS = { pagada: ['#2e7d4f', 'Pagada completa'], debe: ['#ffd43b', 'Falta pagar'], cumplida: ['#c4c9d1', 'Cumplida'], libre: ['#5b8def', 'Sin costo'] };
  const terminada = e => { const d = parse(e.fecha); d.setHours(0, aMin(e.fin)); return d <= new Date(); };
  function estadoDe(e) {
    if (CAL.esAdmin && (e.estado_pago === 'pendiente' || e.estado_pago === 'parcial')) return 'debe';
    if (terminada(e)) return 'cumplida';
    if (!CAL.esAdmin) return null;                 // los demás usuarios no ven pagos: queda el color del espacio
    return e.estado_pago === 'pagado' ? 'pagada' : 'libre';
  }
  const colorDe = e => ESTADOS[estadoDe(e)]?.[0] || e.color;

  // ------------------------------------------------------------ API
  async function api(url, datos) {
    const op = datos === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF': CAL.csrf }, body: JSON.stringify(datos) };
    let r;
    try { r = await fetch(url, op); } catch { throw new Error('Sin conexión. Inténtalo de nuevo.'); }
    if (r.redirected && r.url.includes('/login')) { location.href = r.url; throw new Error('Tu sesión expiró.'); }
    let j = {}; try { j = await r.json(); } catch {}
    if (!r.ok) throw new Error(j.error || 'Ocurrió un error. Inténtalo de nuevo.');
    return j;
  }

  function rangoVista() {
    if (st.vista === 'dia' || st.vista === 'espacios') return [st.fecha, st.fecha];
    if (st.vista === 'semana') { const i = inicioSemana(st.fecha); return [i, addDias(i, 6)]; }
    const i = inicioSemana(new Date(st.fecha.getFullYear(), st.fecha.getMonth(), 1));
    return [i, addDias(i, 41)];
  }

  let pedido = 0;
  async function cargar() {
    const [a, b] = rangoVista();
    const n = ++pedido;
    const t = setTimeout(() => { $('#cargando').hidden = false; }, 250);
    try {
      const j = await api(`/api/reservas?desde=${ymd(a)}&hasta=${ymd(b)}`);
      if (n !== pedido) return;
      st.eventos = j.reservas; st.bloqueos = j.bloqueos || [];
      dibujarEspacios();
    } catch (e) { toast(e.message, true); }
    finally { clearTimeout(t); $('#cargando').hidden = true; }
    dibujarVista();
  }

  // ------------------------------------------------------------ render general
  function render() {
    cerrarPop();
    const url = new URL(location.href);
    url.searchParams.set('vista', st.vista); url.searchParams.set('fecha', ymd(st.fecha));
    url.searchParams.delete('crear'); url.searchParams.delete('espacio');
    history.replaceState(null, '', url);
    persistir();
    $('#vistaTxt').textContent = VISTAS[st.vista];
    $('#titulo').textContent = tituloVista();
    dibujarMini();
    dibujarVista();   // dibuja enseguida con lo que hay, luego refresca
    cargar();
  }

  function tituloVista() {
    const f = st.fecha;
    if (st.vista === 'espacios') return `${DIAS[f.getDay()]}, ${f.getDate()} de ${MESES[f.getMonth()]}`;
    if (st.vista === 'dia') return esMovil() ? `${f.getDate()} ${MESES[f.getMonth()].slice(0, 3)}. ${f.getFullYear()}` : `${f.getDate()} de ${MESES[f.getMonth()]} de ${f.getFullYear()}`;
    if (st.vista === 'mes') return `${MESES[f.getMonth()]} de ${f.getFullYear()}`;
    const a = inicioSemana(f), b = addDias(a, 6);
    if (a.getMonth() === b.getMonth()) return `${MESES[a.getMonth()]} de ${a.getFullYear()}`;
    const ab = m => MESES[m].slice(0, 3);
    return a.getFullYear() === b.getFullYear()
      ? `${ab(a.getMonth())} – ${ab(b.getMonth())} de ${b.getFullYear()}`
      : `${ab(a.getMonth())} de ${a.getFullYear()} – ${ab(b.getMonth())} de ${b.getFullYear()}`;
  }

  function mover(dir) {
    if (st.vista === 'dia' || st.vista === 'espacios') st.fecha = addDias(st.fecha, dir);
    else if (st.vista === 'semana') st.fecha = addDias(st.fecha, 7 * dir);
    else st.fecha = new Date(st.fecha.getFullYear(), st.fecha.getMonth() + dir, 1);
    st.miniMes = new Date(st.fecha.getFullYear(), st.fecha.getMonth(), 1);
    render();
  }

  function cambiarVista(v, fecha) {
    st.vista = v; if (fecha) st.fecha = fecha;
    st.miniMes = new Date(st.fecha.getFullYear(), st.fecha.getMonth(), 1);
    render();
  }

  const visibles = () => st.eventos.filter(e => !st.ocultos.has(e.espacio_id));

  function dibujarVista() {
    const v = $('#vista');
    const scroll = v.querySelector('.cg-body')?.scrollTop;
    const scrollX = v.querySelector('.cg-x')?.scrollLeft;
    v.innerHTML = '';
    if (st.vista === 'mes') v.appendChild(vistaMes());
    else if (st.vista === 'espacios') {
      const esp = CAL.espacios.filter(e => !st.ocultos.has(e.id));
      if (!esp.length) { v.appendChild(el('p', 'cal-vacio grande', 'Marca al menos un espacio en la lista de la izquierda.')); return; }
      v.appendChild(vistaTiempo(esp.map(e => ({ fecha: st.fecha, espacio: e })), scroll, scrollX));
    }
    else v.appendChild(vistaTiempo((st.vista === 'dia' ? [st.fecha] : [...Array(7)].map((_, i) => addDias(inicioSemana(st.fecha), i))).map(d => ({ fecha: d })), scroll));
  }

  // ------------------------------------------------------------ mini calendario
  function dibujarMini() {
    const m = st.miniMes;
    $('#miniTitulo').textContent = `${MESES[m.getMonth()][0].toUpperCase() + MESES[m.getMonth()].slice(1)} de ${m.getFullYear()}`;
    const g = $('#miniGrid'); g.innerHTML = '';
    DOW_1.forEach(d => g.appendChild(el('span', 'mini-dow', d)));
    const ini = inicioSemana(m), t = hoy();
    const [ra, rb] = rangoVista();
    for (let i = 0; i < 42; i++) {
      const d = addDias(ini, i);
      const b = el('button', 'mini-dia', d.getDate());
      if (d.getMonth() !== m.getMonth()) b.classList.add('fuera');
      if (mismoDia(d, t)) b.classList.add('hoy');
      if (st.vista !== 'mes' && d >= ra && d <= rb) b.classList.add('sel');
      b.setAttribute('aria-label', fechaLarga(d));
      b.onclick = () => { st.fecha = d; if (d.getMonth() !== m.getMonth()) st.miniMes = new Date(d.getFullYear(), d.getMonth(), 1); render(); if (esMovil()) $('#cal').classList.remove('lado'); };
      g.appendChild(b);
    }
  }

  // ------------------------------------------------------------ lista de espacios (filtros)
  // bloqueada si una membresía la ocupa todos los días que quedan en el rango visible
  function bloqueoEnRango(id) {
    const [a, b] = rangoVista(), t = hoy();
    let ultimo = null;
    for (let d = b >= t && a < t ? t : a; d <= b; d = addDias(d, 1)) {
      ultimo = bloqueoDe(id, ymd(d));
      if (!ultimo) return null;
    }
    return ultimo;
  }
  function dibujarEspacios() {
    const c = $('#listaEspacios'); c.innerHTML = '';
    if (!CAL.espacios.length) { c.innerHTML = '<p class="cal-vacio">No hay espacios reservables.</p>'; return; }
    let grupo = null;
    CAL.espacios.forEach(e => {
      const g = e.modalidad === 'oficina' ? 'Oficinas (alquiler diario)' : 'Salas y zonas';
      if (g !== grupo) { grupo = g; c.appendChild(el('div', 'esp-grupo', g)); }
      const bl = bloqueoEnRango(e.id);
      if (bl) {
        const x = el('div', 'esp-check bloq', `<span class="candado">🔒</span><span class="nom">${esc(e.nombre)}<small>Alquilada por mes</small></span>`);
        x.title = `Alquilada por mes · ${bl.empresa} · hasta ${bl.hasta.split('-').reverse().join('/')}`;
        c.appendChild(x);
        return;
      }
      const l = el('label', 'esp-check');
      l.innerHTML = `<input type="checkbox" ${st.ocultos.has(e.id) ? '' : 'checked'}><span class="caja" style="--c:${e.color}"></span><span class="nom">${esc(e.nombre)}</span>`;
      l.querySelector('input').onchange = ev => { ev.target.checked ? st.ocultos.delete(e.id) : st.ocultos.add(e.id); persistir(); dibujarVista(); };
      c.appendChild(l);
    });
  }

  // ------------------------------------------------------------ vista día / semana
  const bloqueoDe = (espacioId, fecha) => st.bloqueos.find(b => b.espacio_id === espacioId && b.desde <= fecha && b.hasta >= fecha);

  function vistaTiempo(cols, scrollPrev, scrollX) {
    const t = hoy();
    const porEspacio = cols.some(c => c.espacio);
    const raiz = el('div', 'cg' + (porEspacio ? ' por-espacio' : ''));
    raiz.style.setProperty('--n', cols.length);

    const cab = el('div', 'cg-head');
    cab.appendChild(el('div', 'cg-tz', 'GMT-05'));
    cols.forEach(({ fecha: d, espacio: e }) => {
      if (e) {
        const b = bloqueoDe(e.id, ymd(d));
        const h = el('div', 'cg-dh esp' + (b ? ' bloq' : ''));
        h.innerHTML = `<span class="esp-dot" style="background:${e.color}"></span><b>${esc(e.nombre)}</b><small>${b ? 'Membresía' : `${e.capacidad} ${e.capacidad === 1 ? 'pers.' : 'pers.'}`}</small>`;
        h.title = e.nombre;
        cab.appendChild(h);
        return;
      }
      const h = el('div', 'cg-dh' + (mismoDia(d, t) ? ' hoy' : '') + (d < t ? ' pasado' : '') + (cerrado(d) ? ' cerr' : ''));
      h.innerHTML = `<span class="dow">${DOW[d.getDay()]}${cerrado(d) ? ' · cerrado' : ''}</span><button class="dnum" title="Ver el día">${d.getDate()}</button>`;
      h.querySelector('.dnum').onclick = () => cambiarVista('dia', d);
      cab.appendChild(h);
    });
    raiz.appendChild(cab);

    const cuerpo = el('div', 'cg-body');
    const interior = el('div', 'cg-in');
    interior.style.height = (H_FIN - H_INI) * PX_H + 'px';
    const gut = el('div', 'cg-gut');
    for (let h = H_INI + 1; h < H_FIN; h++) {
      const s = el('span', null, hora12(h * 60)); s.style.top = (h - H_INI) * PX_H + 'px'; gut.appendChild(s);
    }
    interior.appendChild(gut);

    const evs = visibles();
    cols.forEach(({ fecha: d, espacio: e }) => {
      const clave = ymd(d);
      const col = el('div', 'cg-col' + (d < t ? ' pasado' : ''));
      col.dataset.fecha = clave;
      if (e) col.dataset.espacio = e.id;
      if (mismoDia(d, t)) {
        const p = Math.min(Math.max(ahoraMin() - H_INI * 60, 0), (H_FIN - H_INI) * 60);
        if (p > 0) { const z = el('div', 'cg-pasado'); z.style.height = p / 60 * PX_H + 'px'; col.appendChild(z); }
      }
      if (cerrado(d)) col.classList.add('cerrado');
      const b = e && bloqueoDe(e.id, clave);
      if (b) {
        col.classList.add('bloqueada');
        const blk = el('div', 'bloqueo-mes', `<b>Alquilada por mes</b><span>${esc(b.empresa)}</span><small>hasta ${b.hasta.split('-').reverse().join('/')}</small>`);
        if (b.contrato_id) { blk.classList.add('link'); blk.onclick = () => { location.href = `/membresias/${b.contrato_id}`; }; }
        col.appendChild(blk);
      }
      colocarEventos(col, evs.filter(x => x.fecha === clave && (!e || x.espacio_id === e.id)));
      if (mismoDia(d, t)) col.appendChild(lineaAhora());
      if (!b && !cerrado(d)) habilitarSeleccion(col);
      interior.appendChild(col);
    });
    cuerpo.appendChild(interior);
    raiz.appendChild(cuerpo);

    let contenedor = raiz;
    if (porEspacio) {
      contenedor = el('div', 'cg-x');
      raiz.style.minWidth = `${64 + cols.length * 128}px`;
      contenedor.appendChild(raiz);
    }
    requestAnimationFrame(() => {
      cuerpo.scrollTop = scrollPrev ?? Math.max(0, ((cols.some(c => mismoDia(c.fecha, t)) ? ahoraMin() / 60 - 1.5 : 8) - H_INI) * PX_H);
      if (porEspacio && scrollX) contenedor.scrollLeft = scrollX;
    });
    return contenedor;
  }

  function lineaAhora() {
    const l = el('div', 'cg-ahora');
    const pos = () => { const m = ahoraMin(); l.hidden = m < H_INI * 60 || m > H_FIN * 60; l.style.top = (m - H_INI * 60) / 60 * PX_H + 'px'; };
    pos(); return l;
  }

  // distribuye eventos que se cruzan en columnas, como Google Calendar
  function colocarEventos(col, lista) {
    const items = lista.map(e => ({ e, a: aMin(e.inicio), b: aMin(e.fin) })).sort((x, y) => x.a - y.a || y.b - x.b);
    let grupo = [], finGrupo = -1;
    const cerrar = () => {
      const cols = [];
      grupo.forEach(it => {
        let i = cols.findIndex(f => f <= it.a);
        if (i === -1) { i = cols.length; cols.push(0); }
        cols[i] = it.b; it.col = i;
      });
      grupo.forEach(it => { it.n = cols.length; col.appendChild(bloqueEvento(it)); });
      grupo = [];
    };
    items.forEach(it => { if (it.a >= finGrupo && grupo.length) cerrar(); grupo.push(it); finGrupo = Math.max(finGrupo, it.b); });
    if (grupo.length) cerrar();
  }

  function bloqueEvento({ e, a, b, col = 0, n = 1 }) {
    const d = el('div', 'ev' + (e.editable ? '' : ' ajena'));
    d.dataset.id = e.id;
    const top = (a - H_INI * 60) / 60 * PX_H, alto = Math.max((b - a) / 60 * PX_H - 2, 18);
    // como Google Calendar: los que se cruzan se superponen en cascada y quedan legibles
    const izq = col / n * 100;
    const ancho = n === 1 ? 100 : (col === n - 1 ? 100 - izq : Math.min(100 / n * 1.7, 100 - izq));
    Object.assign(d.style, { top: top + 'px', height: alto + 'px', left: `calc(${izq}% + 1px)`, width: `calc(${ancho}% - ${col === n - 1 ? 8 : 3}px)`, zIndex: 2 + col });
    if (n > 1 && col > 0) d.classList.add('encima');
    if (e.editable) { const c = colorDe(e); d.style.background = c; d.style.color = colorTexto(c); }
    else d.style.setProperty('--c', e.color);
    const corto = b - a < 45;
    const tit = esc(e.titulo);
    d.innerHTML = corto
      ? `<div class="ev-l1"><b>${tit}</b>, ${aHora(a)}</div>`
      : `<div class="ev-l1"><b>${tit}</b></div><div class="ev-l2">${aHora(a)} – ${aHora(b)}</div><div class="ev-l2">${esc(e.espacio)}</div>`;
    if (CAL.esAdmin && (e.estado_pago === 'pendiente' || e.estado_pago === 'parcial')) d.classList.add(e.estado_pago === 'parcial' ? 'parcial' : 'impago');
    d.title = `${e.titulo} · ${e.espacio} · ${aHora(a)}–${aHora(b)}${CAL.esAdmin && e.estado_pago === 'pendiente' ? ' · sin pagar' : CAL.esAdmin && e.estado_pago === 'parcial' ? ` · falta S/ ${e.saldo.toFixed(2)}` : estadoDe(e) ? ` · ${ESTADOS[estadoDe(e)][1].toLowerCase()}` : ''}`;
    d.tabIndex = 0;
    d.onkeydown = k => { if (k.key === 'Enter') abrirPop(e, d); };
    const futuro = e.editable && !esPasado(e.fecha, e.inicio);
    if (futuro) { d.appendChild(el('div', 'ev-rz')); habilitarArrastre(d, e); }
    else d.addEventListener('click', ev => { ev.stopPropagation(); abrirPop(e, d); });
    return d;
  }

  const esPasado = (fecha, hora) => { const d = parse(fecha); const [h, m] = hora.split(':').map(Number); d.setHours(h, m); return d < new Date(Date.now() - 5 * 60000); };

  const minDesdeY = (col, y, redondeo = Math.round) => {
    const r = col.getBoundingClientRect();
    const m = H_INI * 60 + redondeo(((y - r.top) / PX_H * 60) / PASO) * PASO;
    return Math.min(Math.max(m, H_INI * 60), H_FIN * 60);
  };

  // arrastrar sobre un hueco para crear
  function habilitarSeleccion(col) {
    col.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || ev.target.closest('.ev')) return;
      const fecha = col.dataset.fecha;
      const ini = minDesdeY(col, ev.clientY, Math.floor);
      if (esPasado(fecha, aHora(Math.min(ini + PASO, H_FIN * 60)))) { toast('No puedes reservar en una hora que ya pasó.', true); return; }
      ev.preventDefault();
      col.setPointerCapture(ev.pointerId);
      const sel = el('div', 'ev sel');
      let fin = ini + PASO, movio = false;
      const pintar = () => {
        const a = Math.min(ini, fin), b = Math.max(ini, fin);
        Object.assign(sel.style, { top: (a - H_INI * 60) / 60 * PX_H + 'px', height: Math.max((b - a) / 60 * PX_H - 2, 18) + 'px' });
        sel.innerHTML = `<div class="ev-l1"><b>(Sin título)</b></div><div class="ev-l2">${aHora(a)} – ${aHora(b)}</div>`;
      };
      pintar(); col.appendChild(sel);
      const mov = e => {
        const m = minDesdeY(col, e.clientY, Math.ceil);
        const nuevo = m <= ini ? Math.max(minDesdeY(col, e.clientY, Math.floor), H_INI * 60) : m;
        if (nuevo !== fin) { fin = nuevo === ini ? ini + PASO : nuevo; movio = true; pintar(); }
      };
      const sube = () => {
        col.removeEventListener('pointermove', mov); col.removeEventListener('pointerup', sube); col.removeEventListener('pointercancel', sube);
        let a = Math.min(ini, fin), b = Math.max(ini, fin);
        if (!movio) { a = ini; b = Math.min(ini + 60, H_FIN * 60); if (b - a < 30) a = b - 30; }
        abrirDialogo({ fecha, inicio: aHora(a), fin: aHora(b), espacio_id: col.dataset.espacio ? +col.dataset.espacio : undefined, nuevo: true }, () => sel.remove());
      };
      col.addEventListener('pointermove', mov); col.addEventListener('pointerup', sube); col.addEventListener('pointercancel', sube);
    });
  }

  // mover (arrastrar el bloque) o cambiar duración (borde inferior)
  function habilitarArrastre(d, e) {
    d.addEventListener('pointerdown', ev => {
      if (ev.button !== 0) return;
      ev.stopPropagation(); ev.preventDefault();
      const redim = ev.target.classList.contains('ev-rz');
      const a0 = aMin(e.inicio), b0 = aMin(e.fin), dur = b0 - a0;
      const col0 = d.parentElement;
      const y0 = ev.clientY, x0 = ev.clientX;
      const offMin = minDesdeY(col0, ev.clientY, Math.floor) - a0;
      let a = a0, b = b0, col = col0, activo = false;
      d.setPointerCapture(ev.pointerId);
      const mov = m => {
        if (!activo && Math.abs(m.clientY - y0) < 4 && Math.abs(m.clientX - x0) < 4) return;
        if (!activo) { activo = true; cerrarPop(); d.classList.add('arrastrando'); Object.assign(d.style, { left: '1px', width: 'calc(100% - 8px)', zIndex: 5 }); }
        if (redim) {
          b = Math.max(minDesdeY(col, m.clientY, Math.round), a + PASO);
        } else {
          const bajo = document.elementsFromPoint(m.clientX, m.clientY).find(x => x.classList?.contains('cg-col'));
          if (bajo && bajo !== col) { col = bajo; col.appendChild(d); }
          a = Math.min(Math.max(minDesdeY(col, m.clientY, Math.floor) - offMin, H_INI * 60), H_FIN * 60 - dur);
          a = Math.round(a / PASO) * PASO; b = a + dur;
        }
        d.style.top = (a - H_INI * 60) / 60 * PX_H + 'px';
        d.style.height = Math.max((b - a) / 60 * PX_H - 2, 18) + 'px';
        const l2 = d.querySelector('.ev-l2'); if (l2) l2.textContent = `${aHora(a)} – ${aHora(b)}`;
      };
      const sube = async () => {
        d.removeEventListener('pointermove', mov); d.removeEventListener('pointerup', sube); d.removeEventListener('pointercancel', sube);
        d.classList.remove('arrastrando');
        if (!activo) { abrirPop(e, d); return; }
        const fecha = col.dataset.fecha;
        const espacioId = col.dataset.espacio ? +col.dataset.espacio : e.espacio_id;
        if (fecha === e.fecha && a === a0 && b === b0 && espacioId === e.espacio_id) { dibujarVista(); return; }
        if (col.classList.contains('bloqueada')) { toast('Esa oficina está alquilada por mes ese día.', true); dibujarVista(); return; }
        if (esPasado(fecha, aHora(a))) { toast('No puedes mover una reserva a una hora que ya pasó.', true); dibujarVista(); return; }
        const antes = { ...e };
        Object.assign(e, { fecha, inicio: aHora(a), fin: aHora(b), espacio_id: espacioId });
        dibujarVista();
        try {
          const j = await api(`/api/reservas/${e.id}`, { fecha, hora_inicio: aHora(a), hora_fin: aHora(b), espacio_id: espacioId });
          Object.assign(e, j.reserva);
          toast(redim ? 'Duración actualizada' : 'Reserva movida', false, async () => {
            try { const k = await api(`/api/reservas/${e.id}`, { fecha: antes.fecha, hora_inicio: antes.inicio, hora_fin: antes.fin, espacio_id: antes.espacio_id }); Object.assign(e, k.reserva); dibujarVista(); }
            catch (err) { toast(err.message, true); }
          });
        } catch (err) { Object.assign(e, antes); toast(err.message, true); }
        dibujarVista();
      };
      d.addEventListener('pointermove', mov); d.addEventListener('pointerup', sube); d.addEventListener('pointercancel', sube);
    });
  }

  // ------------------------------------------------------------ vista mes
  function vistaMes() {
    const t = hoy(), m = st.fecha.getMonth();
    const raiz = el('div', 'cm');
    DOW.forEach(d => raiz.appendChild(el('div', 'cm-dow', d)));
    const ini = inicioSemana(new Date(st.fecha.getFullYear(), m, 1));
    const evs = visibles();
    for (let i = 0; i < 42; i++) {
      const d = addDias(ini, i), clave = ymd(d);
      const c = el('div', 'cm-dia' + (d.getMonth() !== m ? ' fuera' : '') + (d < t ? ' pasado' : ''));
      const num = el('button', 'cm-num' + (mismoDia(d, t) ? ' hoy' : ''), d.getDate() === 1 ? `${d.getDate()} ${MESES[d.getMonth()].slice(0, 3)}` : d.getDate());
      num.onclick = ev => { ev.stopPropagation(); cambiarVista('dia', d); };
      c.appendChild(num);
      const delDia = evs.filter(e => e.fecha === clave);
      const max = delDia.length > 3 ? 2 : 3;
      delDia.slice(0, max).forEach(e => {
        const chip = el('button', 'cm-ev' + (e.editable ? '' : ' ajena'));
        chip.innerHTML = `<i style="background:${colorDe(e)}"></i><span class="h">${e.inicio}</span><span class="t">${esc(e.titulo === 'Mi reserva' || e.titulo === 'Reservado' ? e.espacio : e.titulo + ' · ' + e.espacio)}</span>`;
        chip.onclick = ev => { ev.stopPropagation(); abrirPop(e, chip); };
        c.appendChild(chip);
      });
      if (delDia.length > max) {
        const mas = el('button', 'cm-mas', `${delDia.length - max} más`);
        mas.onclick = ev => { ev.stopPropagation(); cambiarVista('dia', d); };
        c.appendChild(mas);
      }
      if (cerrado(d)) c.classList.add('cerrado');
      c.onclick = () => {
        if (d < t) return;
        if (cerrado(d)) { toast('Los domingos el cowork está cerrado.', true); return; }
        const base = mismoDia(d, t) ? Math.max(Math.ceil((ahoraMin() + 1) / 30) * 30, Math.max(9, H_INI) * 60) : Math.max(9, H_INI) * 60;
        if (base + 30 > H_FIN * 60) { toast('Ya no quedan horarios hoy.', true); return; }
        abrirDialogo({ fecha: clave, inicio: aHora(base), fin: aHora(Math.min(base + 60, H_FIN * 60)) });
      };
      raiz.appendChild(c);
    }
    return raiz;
  }

  // ------------------------------------------------------------ ventana de detalle
  const pop = $('#pop');
  function abrirPop(e, ancla) {
    const d = parse(e.fecha);
    const acc = $('#popAcc'); acc.innerHTML = '';
    const futuro = e.editable && !esPasado(e.fecha, e.inicio);
    if (futuro) {
      acc.appendChild(botonIco('Editar', '<path d="M4 20h4L19 9l-4-4L4 16z"/>', () => { cerrarPop(); abrirDialogo(e); }));
      acc.appendChild(botonIco('Cancelar reserva', '<path d="M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13"/>', () => cancelar(e)));
    }
    acc.appendChild(botonIco('Cerrar', '<path d="M6 6l12 12M18 6L6 18"/>', cerrarPop));
    const fila = (ico, html) => `<div class="pop-fila"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">${ico}</svg><div>${html}</div></div>`;
    const esp = espacioPorId(e.espacio_id);
    $('#popCuerpo').innerHTML = `
      <div class="pop-tit"><i style="background:${colorDe(e)}"></i><div><h3>${esc(e.espacio)}</h3>
        <p>${fechaLarga(d)} · ${e.inicio} – ${e.fin}</p></div></div>
      ${e.cliente ? fila('<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>', (e.cliente_data ? `<a class="link-negro" href="/clientes/${e.cliente_data.id}">${esc(e.cliente)}</a>` : esc(e.cliente)) + (e.documento ? `<small class="sub">${esc(e.documento)}${e.cliente_data?.telefono ? ' · ' + esc(e.cliente_data.telefono) : ''}</small>` : '') + (e.propia ? ' <span class="pop-tag">Tú</span>' : '')) : fila('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>', 'Reservado por otro miembro')}
      ${fila('<path d="M3 21V8l9-5 9 5v13M9 21v-6h6v6"/>', `${esc(e.tipo)}${esp ? ` · ${esp.capacidad} ${esp.capacidad === 1 ? 'persona' : 'personas'}` : ''}`)}
      ${e.total ? fila('<path d="M12 3v18M16 7H10a3 3 0 0 0 0 6h4a3 3 0 0 1 0 6H8"/>', `Total: <b>S/ ${e.total.toFixed(2)}</b> ${CAL.esAdmin ? (e.pagado ? `<span class="etq ok">Pagado${e.metodo ? ' · ' + esc(e.metodo) : ''}</span>` : '<span class="etq no">Sin pagar</span>') : ''}`) : ''}
      ${CAL.esAdmin && (e.total || e.cliente_data) ? `<div class="pop-pago ${e.estado_pago}"><div><b>${({ pagado: 'Pagado', parcial: 'Pago parcial', pendiente: 'Sin pagar', sin_costo: 'Sin monto' })[e.estado_pago] || ''}</b>
        <small>${e.estado_pago === 'parcial' ? `Pagó S/ ${e.pagado_total.toFixed(2)} · falta S/ ${e.saldo.toFixed(2)}` : e.estado_pago === 'pagado' ? `${e.pagos.length} ${e.pagos.length === 1 ? 'pago' : 'pagos'}${e.metodo ? ' · ' + esc(e.metodo) : ''}` : e.saldo ? `Falta S/ ${e.saldo.toFixed(2)}` : ''}</small></div>
        <button class="btn chico ${e.saldo ? '' : 'sec'}" id="popPagos">${e.saldo ? 'Registrar pago' : 'Ver pagos'}</button></div>` : ''}`;
    if (CAL.esAdmin && e.fecha >= ymd(hoy()) && aMin(e.fin) < H_FIN * 60) $('#popCuerpo').appendChild(cajaAmpliar(e, esp));
    if (CAL.esAdmin && e.acceso) {
      const ac = e.acceso, box = el('div', 'pop-acceso ' + ac.estado);
      box.innerHTML = `<div class="pa-top"><span>Acceso del cliente</span><em>${esc(ac.estado_txt)}</em></div>
        <div class="pa-cod"><b>${esc(ac.codigo)}</b><small>código para entrar en ${esc(location.host)}/portal</small></div>
        <div class="pa-acc">${ac.whatsapp ? `<a class="btn chico" target="_blank" rel="noopener" href="${esc(ac.whatsapp)}">Enviar por WhatsApp</a>` : '<span class="muted">El cliente no tiene teléfono registrado</span>'}
        <button class="btn sec chico" id="paCopiar">Copiar mensaje</button></div>`;
      box.querySelector('#paCopiar').onclick = ev => navigator.clipboard.writeText(ac.mensaje).then(() => { ev.target.textContent = '✓ Copiado'; });
      $('#popCuerpo').appendChild(box);
    }
    pop.hidden = false;
    const bp = $('#popPagos');
    if (bp) bp.onclick = () => { cerrarPop(); abrirPagoReserva(e.id, r => { if (r) { Object.assign(e, r); dibujarVista(); toast(r.saldo ? `Pago registrado · falta S/ ${r.saldo.toFixed(2)}` : 'Reserva pagada por completo'); } }); };
    // posición junto al bloque
    const r = ancla.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    let x = r.right + 10; if (x + w > innerWidth - 12) x = r.left - w - 10; if (x < 12) x = Math.max(12, (innerWidth - w) / 2);
    let y = Math.min(Math.max(r.top, 12), innerHeight - h - 12);
    if (esMovil()) { x = (innerWidth - w) / 2; y = innerHeight - h - 16; }
    Object.assign(pop.style, { left: x + 'px', top: y + 'px' });
    pop.focus({ preventScroll: true });
  }
  // ampliar horas: suma el costo extra al total, así la reserva vuelve a amarillo hasta que lo paguen
  function cajaAmpliar(e, esp) {
    const box = el('div', 'pop-ampliar', `<button type="button" class="btn sec chico" id="amAbrir">Ampliar horas</button>
      <form id="amForm" hidden><label>Nueva hora de fin<select id="amFin"></select></label>
        <label>Costo extra (S/)<input type="number" id="amExtra" min="0" step="0.01"></label>
        <button class="btn chico">Ampliar</button><p class="am-error" id="amError" hidden></p></form>`);
    const q = s => box.querySelector(s), fin = aMin(e.fin);
    for (let m = fin + PASO; m <= H_FIN * 60; m += PASO) q('#amFin').appendChild(new Option(`${aHora(m)} (+${m - fin < 60 ? m - fin + ' min' : +((m - fin) / 60).toFixed(2) + ' h'})`, aHora(m)));
    q('#amFin').value = aHora(Math.min(fin + 60, H_FIN * 60));
    const precio = () => { q('#amExtra').value = (esp?.modalidad === 'hora' ? esp.precio * (aMin(q('#amFin').value) - fin) / 60 : 0).toFixed(2); };
    precio(); q('#amFin').onchange = precio;
    q('#amAbrir').onclick = () => {
      q('#amAbrir').hidden = true; q('#amForm').hidden = false;
      const r = pop.getBoundingClientRect(); if (r.bottom > innerHeight - 12) pop.style.top = Math.max(12, innerHeight - r.height - 12) + 'px';
      q('#amFin').focus();
    };
    q('#amForm').onsubmit = async ev => {
      ev.preventDefault();
      const b = q('#amForm button'); b.disabled = true;
      try {
        const j = await api(`/api/reservas/${e.id}/ampliar`, { hora_fin: q('#amFin').value, extra: q('#amExtra').value });
        cerrarPop(); toast(`Ampliada hasta las ${j.reserva.fin}` + (j.reserva.saldo ? ` · falta S/ ${j.reserva.saldo.toFixed(2)}` : ''));
        cargar();
      } catch (err) { q('#amError').textContent = err.message; q('#amError').hidden = false; b.disabled = false; }
    };
    return box;
  }
  function botonIco(t, path, fn) {
    const b = el('button', 'ico-btn', `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`);
    b.title = t; b.setAttribute('aria-label', t); b.onclick = fn; return b;
  }
  function cerrarPop() { pop.hidden = true; }
  document.addEventListener('pointerdown', ev => { if (!pop.hidden && !pop.contains(ev.target) && !ev.target.closest('.ev, .cm-ev')) cerrarPop(); });

  async function cancelar(e) {
    if (!confirm(`¿Cancelar la reserva de ${e.espacio} el ${fechaLarga(parse(e.fecha))} de ${e.inicio} a ${e.fin}?`)) return;
    try {
      await api(`/api/reservas/${e.id}/cancelar`, {});
      cerrarPop();
      st.eventos = st.eventos.filter(x => x.id !== e.id);
      dibujarVista(); toast('Reserva cancelada');
    } catch (err) { toast(err.message, true); }
  }

  // ------------------------------------------------------------ diálogo crear / editar
  const dlg = $('#dlgReserva');
  let editando = null, alCerrar = null;
  const opcionesHora = (sel, desde, hasta) => {
    sel.innerHTML = '';
    for (let m = desde; m <= hasta; m += PASO) sel.appendChild(new Option(aHora(m), aHora(m)));
  };
  opcionesHora($('#fIni'), H_INI * 60, H_FIN * 60 - PASO);
  opcionesHora($('#fFin'), H_INI * 60 + PASO, H_FIN * 60);
  const selEsp = $('#fEspacio');
  const vacia = new Option('Elige un espacio', ''); vacia.disabled = vacia.hidden = true; selEsp.appendChild(vacia);
  const opcEsp = () => [...selEsp.options].filter(o => o.value);
  CAL.espacios.forEach(e => selEsp.appendChild(new Option(`${e.nombre} · ${e.capacidad} ${e.capacidad === 1 ? 'persona' : 'personas'}`, e.id)));
  const pickerEl = $('#rCliente');
  const picker = pickerEl ? new ClientePicker(pickerEl) : null;
  const fMonto = $('#fMonto'), fAcuenta = $('#fAcuenta'), fMetodo = $('#fMetodo');
  let montoManual = false;
  if (fMonto) {
    fMonto.addEventListener('input', () => { montoManual = true; });
    $('#fTodo').onclick = () => { fAcuenta.value = fMonto.value || ''; fAcuenta.focus(); };
    $('#fMitad').onclick = () => { const v = parseFloat(fMonto.value) || 0; fAcuenta.value = v ? (Math.round(v / 2 * 100) / 100).toFixed(2) : ''; fAcuenta.focus(); };
    $('#fPagos').onclick = () => { if (editando) { const id = editando.id; alCerrar = null; dlg.close(); abrirPagoReserva(id, () => cargar()); } };
  }
  const soles = v => 'S/ ' + (+v || 0).toFixed(2);

  // ---------- disponibilidad: los espacios ocupados se bloquean en la lista
  const etiquetaBase = {};
  opcEsp().forEach(o => { etiquetaBase[o.value] = o.textContent; });
  let pedidoDisp = 0, dispActual = {};
  async function verDisponibilidad() {
    const fecha = $('#fFecha').value, ini = $('#fIni').value, fin = $('#fFin').value;
    if (!fecha || aMin(fin) <= aMin(ini)) return;
    const n = ++pedidoDisp;
    try {
      const j = await api(`/api/disponibilidad?fecha=${fecha}&inicio=${ini}&fin=${fin}${editando ? '&excluir=' + editando.id : ''}`);
      if (n !== pedidoDisp) return;
      dispActual = j.espacios || {};
    } catch { dispActual = {}; }
    let libres = 0;
    opcEsp().forEach(o => {
      const d = dispActual[o.value];
      const ocupado = d && d.estado !== 'libre';
      o.disabled = ocupado; if (!ocupado) libres++;
      o.textContent = etiquetaBase[o.value] + (ocupado ? `  —  🔒 ${d.motivo}` : '');
    });
    mostrarDisp(libres);
    // una oficina con membresía no queda elegida: hay que escoger otro espacio
    if (!editando && dispActual[selEsp.value]?.estado === 'membresia') { selEsp.value = ''; actualizarPrecio(); }
  }
  function mostrarDisp(libres) {
    const d = dispActual[selEsp.value], box = $('#fDisp'), btn = $('#fGuardar');
    if (d && d.estado !== 'libre') {
      box.innerHTML = `<b>${esc(espacioPorId(+selEsp.value)?.nombre || 'Este espacio')} no está disponible:</b> ${esc(d.motivo)}. ${libres ? 'Elige otro espacio u horario.' : 'No hay espacios libres en ese horario.'}`;
      box.hidden = false; btn.disabled = true;
    } else { box.hidden = true; btn.disabled = !selEsp.value; }
  }
  $('#fFecha').min = ymd(hoy());

  function abrirDialogo(datos, cerrarCb) {
    if (!CAL.espacios.length) { toast('No hay espacios disponibles para reservar.', true); cerrarCb?.(); return; }
    cerrarPop();
    editando = datos.id ? datos : null;
    alCerrar = cerrarCb || null;
    $('#dlgTitulo').textContent = editando ? 'Editar reserva' : 'Nueva reserva';
    const primero = CAL.espacios.find(e => !st.ocultos.has(e.id)) || CAL.espacios[0];
    selEsp.value = datos.espacio_id || CAL.espacioSel || primero.id;
    if (!selEsp.value) selEsp.value = CAL.espacios[0].id;
    if (picker) picker.poner(datos.cliente_data || (editando ? null : CAL.clienteSel) || null);
    const ct = !editando && CAL.contactoSel;
    if (picker && ct && !CAL.clienteSel) {          // viene de un contacto de la web: cliente nuevo con sus datos
      picker.abrirNuevo(ct.empresa || ct.nombre);
      picker.campo('telefono').value = ct.telefono || '';
      if (ct.empresa) { pickerEl.querySelector('.cp-tipo input[value="RUC"]').checked = true; picker.ajustarTipo(); picker.campo('representante').value = ct.nombre; }
    }

    if (fMonto) {
      // si se cobró la tarifa normal, el total sigue a las horas; un monto puesto a mano se respeta
      const es = espacioPorId(datos.espacio_id), tarifa = es && es.precio * (es.modalidad === 'hora' ? (aMin(datos.fin) - aMin(datos.inicio)) / 60 : 1);
      montoManual = !!editando && datos.monto != null && !(tarifa > 0 && Math.abs(datos.monto - tarifa) < 0.01);
      fMonto.value = editando && datos.monto != null ? datos.monto : '';
      fAcuenta.value = ''; fMetodo.value = fMetodo.options[0].value;
      $('#cobroNuevo').hidden = !!editando; $('#cobroEdit').hidden = !editando;
      if (editando) {
        const ep = datos.estado_pago;
        $('#cobroEstado').innerHTML = ep === 'pagado' ? `<span class="etq ok">Pagado</span> ${soles(datos.pagado_total)}`
          : ep === 'parcial' ? `<span class="etq am">Pago parcial</span> pagó ${soles(datos.pagado_total)} · falta <b>${soles(datos.saldo)}</b>`
          : ep === 'sin_costo' ? '<span class="etq gris">Sin monto</span>' : `<span class="etq no">Sin pagar</span> falta <b>${soles(datos.saldo)}</b>`;
      }
    }
    $('#fFecha').value = datos.fecha;
    $('#fIni').value = datos.inicio; $('#fFin').value = datos.fin;
    $('#fNota').value = datos.nota || '';
    if (ct && !datos.nota) $('#fNota').value = [ct.servicio, ct.mensaje].filter(Boolean).join(' · ').slice(0, 255);
    $('#fError').hidden = true;
    actualizarPrecio();
    dispActual = {}; opcEsp().forEach(o => { o.disabled = false; o.textContent = etiquetaBase[o.value]; });
    $('#fDisp').hidden = true; $('#fGuardar').disabled = false;
    verDisponibilidad();
    dlg.showModal();
    setTimeout(() => (picker && !picker.cliente && !editando ? pickerEl.querySelector('.cp-input') : selEsp).focus(), 30);
  }
  function cerrarDialogo() { dlg.close(); }
  dlg.addEventListener('close', () => { alCerrar?.(); alCerrar = null; });
  dlg.querySelectorAll('[data-cerrar]').forEach(b => b.onclick = cerrarDialogo);
  dlg.addEventListener('click', ev => { if (ev.target === dlg) cerrarDialogo(); });

  function actualizarPrecio() {
    const e = espacioPorId(+selEsp.value);
    const a = aMin($('#fIni').value), b = aMin($('#fFin').value);
    const p = $('#fPrecio');
    if (!e) { p.textContent = ''; return; }
    p.style.setProperty('--c', e.color);
    if (b <= a) { p.innerHTML = '<span class="aviso">La hora de fin debe ser posterior a la de inicio.</span>'; return; }
    const horas = (b - a) / 60;
    const dur = horas >= 1 ? `${+horas.toFixed(2)} h` : `${b - a} min`;
    if (!e.precio) {
      p.innerHTML = `<i></i>${dur} · <span class="muted">${fMonto ? 'Sin tarifa: escribe el monto a cobrar' : 'Precio por definir'}</span>`;
      if (fMonto && !montoManual) fMonto.value = '';
      return;
    }
    const total = e.modalidad === 'hora' ? e.precio * horas : e.precio;
    const unidad = e.modalidad === 'hora' ? 'hora' : 'día';
    p.innerHTML = `<i></i>${dur} · <b>S/ ${total.toFixed(2)}</b> <span class="muted">(S/ ${e.precio.toFixed(2)} por ${unidad}${e.modalidad === 'oficina' ? ', alquiler diario' : ''})</span>`;
    if (fMonto && !montoManual) fMonto.value = total.toFixed(2);
  }
  [selEsp, $('#fIni'), $('#fFin')].forEach(x => x.addEventListener('change', actualizarPrecio));
  [$('#fFecha'), $('#fIni'), $('#fFin')].forEach(x => x.addEventListener('change', verDisponibilidad));
  selEsp.addEventListener('change', () => mostrarDisp(opcEsp().filter(o => !o.disabled).length));
  $('#fIni').addEventListener('change', () => {
    const a = aMin($('#fIni').value), b = aMin($('#fFin').value);
    if (b <= a) $('#fFin').value = aHora(Math.min(a + 60, H_FIN * 60));
    actualizarPrecio();
  });

  $('#formReserva').addEventListener('submit', async ev => {
    ev.preventDefault();
    const datos = {
      espacio_id: +selEsp.value, fecha: $('#fFecha').value,
      hora_inicio: $('#fIni').value, hora_fin: $('#fFin').value, nota: $('#fNota').value,
    };
    const err = $('#fError');
    if (!datos.fecha) { err.textContent = 'Elige una fecha.'; err.hidden = false; return; }
    if (picker) {
      const cli = picker.valor(false);
      if (cli.error) { err.textContent = cli.error; err.hidden = false; return; }
      Object.assign(datos, cli);
      if (editando && !cli.cliente_id && !cli.cliente_nuevo) datos.cliente_id = null;
      const esp = espacioPorId(datos.espacio_id);
      if (!cli.cliente_id && !cli.cliente_nuevo && esp?.modalidad === 'oficina') {
        err.textContent = 'Para alquilar una oficina por día, busca al cliente por DNI o RUC (o regístralo).'; err.hidden = false; return;
      }
    }
    if (fMonto) {
      datos.monto = fMonto.value;
      if (!editando && parseFloat(fAcuenta.value) > 0) {
        if (parseFloat(fAcuenta.value) > (parseFloat(fMonto.value) || 0) + 0.005) { err.textContent = 'Lo que paga ahora no puede ser mayor que el total.'; err.hidden = false; return; }
        datos.pago = { monto: fAcuenta.value, metodo: fMetodo.value };
      }
    }
    const btn = $('#fGuardar'); btn.disabled = true; btn.textContent = 'Guardando…';
    try {
      const j = editando ? await api(`/api/reservas/${editando.id}`, datos) : await api('/api/reservas', datos);
      alCerrar = null; cerrarDialogo();
      const f = parse(j.reserva.fecha);
      toast(editando ? 'Reserva actualizada' : `Reserva creada · ${fechaLarga(f)}, ${j.reserva.inicio}`);
      if (!editando && CAL.contactoSel) {
        try { await api(`/api/contactos/${CAL.contactoSel.id}`, { estado: 'cerrado' }); } catch {}
        CAL.contactoSel = null;
        setTimeout(() => { const ev = document.querySelector(`.ev[data-id="${j.reserva.id}"]`); if (ev) abrirPop(st.eventos.find(x => x.id === j.reserva.id) || j.reserva, ev); }, 700);
      }
      st.ocultos.delete(j.reserva.espacio_id); dibujarEspacios();
      const [ra, rb] = rangoVista();
      if (f < ra || f > rb) { st.fecha = f; st.miniMes = new Date(f.getFullYear(), f.getMonth(), 1); render(); }
      else { await cargar(); }
    } catch (e) { err.textContent = e.message; err.hidden = false; }
    finally { btn.disabled = false; btn.textContent = 'Guardar'; }
  });

  function crearRapido() {
    const t = hoy();
    const f = st.fecha < t ? t : st.fecha;
    let a = mismoDia(f, t) ? Math.ceil((ahoraMin() + 1) / 30) * 30 : Math.max(9, H_INI) * 60;
    let fecha = f;
    if (a < H_INI * 60) a = H_INI * 60;
    if (a + 30 > H_FIN * 60) { fecha = addDias(fecha, 1); a = Math.max(9, H_INI) * 60; }
    while (cerrado(fecha)) { fecha = addDias(fecha, 1); a = Math.max(9, H_INI) * 60; }
    abrirDialogo({ fecha: ymd(fecha), inicio: aHora(a), fin: aHora(Math.min(a + 60, H_FIN * 60)) });
  }

  // ------------------------------------------------------------ aviso inferior
  let tt;
  function toast(msg, error = false, deshacer = null) {
    const t = $('#toast');
    t.className = 'toast' + (error ? ' error' : '');
    t.innerHTML = `<span>${esc(msg)}</span>`;
    if (deshacer) { const b = el('button', null, 'Deshacer'); b.onclick = () => { t.hidden = true; deshacer(); }; t.appendChild(b); }
    t.hidden = false;
    clearTimeout(tt); tt = setTimeout(() => { t.hidden = true; }, error ? 5000 : 4000);
  }

  // ------------------------------------------------------------ controles
  $('#btnHoy').onclick = () => { st.fecha = hoy(); st.miniMes = new Date(st.fecha.getFullYear(), st.fecha.getMonth(), 1); render(); };
  $('#btnPrev').onclick = () => mover(-1);
  $('#btnNext').onclick = () => mover(1);
  $('#btnCrear').onclick = crearRapido;
  $('#miniPrev').onclick = () => { st.miniMes = new Date(st.miniMes.getFullYear(), st.miniMes.getMonth() - 1, 1); dibujarMini(); };
  $('#miniNext').onclick = () => { st.miniMes = new Date(st.miniMes.getFullYear(), st.miniMes.getMonth() + 1, 1); dibujarMini(); };
  $('#btnLado').onclick = () => $('#cal').classList.toggle('lado');
  const menu = $('#menuVista');
  $('#btnVista').onclick = ev => { ev.stopPropagation(); menu.hidden = !menu.hidden; };
  menu.querySelectorAll('button').forEach(b => b.onclick = () => { menu.hidden = true; cambiarVista(b.dataset.v); });
  document.addEventListener('click', () => { menu.hidden = true; });

  document.addEventListener('keydown', ev => {
    if (dlg.open || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName)) return;
    const k = ev.key.toLowerCase();
    const acc = { t: () => $('#btnHoy').click(), d: () => cambiarVista('dia'), e: () => cambiarVista('espacios'), w: () => cambiarVista('semana'), m: () => cambiarVista('mes'),
      j: () => mover(1), n: () => mover(1), arrowright: () => mover(1), k: () => mover(-1), p: () => mover(-1), arrowleft: () => mover(-1),
      c: crearRapido, escape: cerrarPop }[k];
    if (acc) { ev.preventDefault(); acc(); }
  });

  // línea roja y franja pasada se actualizan cada minuto
  setInterval(() => { if (st.vista !== 'mes' && !document.querySelector('.ev.arrastrando, .ev.sel')) dibujarVista(); }, 60000);
  // al volver a la pestaña, refresca reservas de otros
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !dlg.open) cargar(); });

  // ------------------------------------------------------------ inicio
  dibujarEspacios();
  render();
  if (CAL.crear) {
    if (CAL.espacioSel) st.ocultos.delete(CAL.espacioSel);
    setTimeout(crearRapido, 50);
  }
})();
