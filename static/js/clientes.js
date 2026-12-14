/* Clientes: buscador por DNI/RUC/nombre con registro en el mismo lugar, y ventana de alta/edición. */
(() => {
  'use strict';
  const CSRF = document.querySelector('meta[name=csrf]')?.content;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const LARGO = { RUC: 11, DNI: 8 };

  async function postJSON(url, datos) {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF': CSRF }, body: JSON.stringify(datos) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || 'No se pudo guardar.');
    return j;
  }

  // ------------------------------------------------------------ buscador
  class ClientePicker {
    constructor(root, opciones = {}) {
      this.root = root; this.op = opciones;
      this.soloEmpresas = root.dataset.soloEmpresas === '1';
      this.input = root.querySelector('.cp-input');
      this.sug = root.querySelector('.cp-sug');
      this.boxBuscar = root.querySelector('.cp-buscar');
      this.boxSel = root.querySelector('.cp-sel');
      this.boxNuevo = root.querySelector('.cp-nuevo');
      this.cliente = null; this.nuevo = false; this.items = []; this.idx = -1; this.t = null; this.pedido = 0;
      this.input.addEventListener('input', () => { clearTimeout(this.t); this.t = setTimeout(() => this.buscar(), 180); });
      this.input.addEventListener('keydown', e => this.teclas(e));
      this.input.addEventListener('focus', () => { if (this.items.length || this.input.value.trim().length >= 2) this.buscar(); });
      document.addEventListener('pointerdown', e => { if (!this.root.contains(e.target)) this.sug.hidden = true; });
      root.querySelector('.cp-cambiar').onclick = () => { this.limpiar(); this.input.focus(); };
      root.querySelector('.cp-cancelar').onclick = () => { this.limpiar(); this.input.focus(); };
      root.querySelectorAll('.cp-tipo input').forEach(r => r.addEventListener('change', () => this.ajustarTipo()));
      const docInput = this.campo('documento');
      docInput.addEventListener('input', () => {
        const t = this.tipo(); if (t !== 'CE') docInput.value = docInput.value.replace(/\D/g, '');
      });
    }
    campo(k) { return this.boxNuevo.querySelector(`[data-k="${k}"]`); }
    tipo() { return this.root.querySelector('.cp-tipo input:checked')?.value || 'DNI'; }

    async buscar() {
      const q = this.input.value.trim();
      if (q.length < 2) { this.items = []; this.pintarSug(q); return; }
      const n = ++this.pedido;
      try {
        const r = await fetch('/api/clientes?q=' + encodeURIComponent(q));
        const j = await r.json();
        if (n !== this.pedido) return;
        this.items = (j.clientes || []).filter(c => !this.soloEmpresas || c.tipo_doc === 'RUC');
      } catch { this.items = []; }
      this.pintarSug(q);
    }
    pintarSug(q) {
      const s = this.sug; s.innerHTML = ''; this.idx = -1;
      if (q.length < 2) { s.hidden = true; return; }
      const digitos = q.replace(/\D/g, '');
      const exacto = this.items.find(c => c.documento === digitos);
      this.items.forEach((c, i) => {
        const b = document.createElement('button'); b.type = 'button'; b.className = 'cp-item'; b.setAttribute('role', 'option');
        b.innerHTML = `<span class="cp-av">${esc(c.iniciales)}</span><span class="cp-info"><b>${esc(c.nombre)}</b><small>${esc(c.tipo_doc)} ${esc(c.documento || '')}${c.visitas ? ` · ${c.visitas} ${c.visitas === 1 ? 'visita' : 'visitas'}` : ''}</small></span>${c.fijo ? '<span class="etq am">Membresía</span>' : ''}`;
        b.onclick = () => this.elegir(c);
        s.appendChild(b);
      });
      if (!exacto) {
        const b = document.createElement('button'); b.type = 'button'; b.className = 'cp-item cp-crear';
        const esDoc = /^\d{8}$|^\d{11}$/.test(q.replace(/\s/g, ''));
        b.innerHTML = `<span class="cp-av mas">+</span><span class="cp-info"><b>Registrar cliente nuevo</b><small>${esDoc ? `con documento ${esc(q)}` : `“${esc(q)}”`}</small></span>`;
        b.onclick = () => this.abrirNuevo(q);
        s.appendChild(b);
      }
      s.hidden = false;
    }
    teclas(e) {
      const opciones = [...this.sug.querySelectorAll('.cp-item')];
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!opciones.length) return; e.preventDefault();
        this.idx = (this.idx + (e.key === 'ArrowDown' ? 1 : -1) + opciones.length) % opciones.length;
        opciones.forEach((o, i) => o.classList.toggle('activo', i === this.idx));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (this.idx >= 0 && opciones[this.idx]) opciones[this.idx].click();
        else {
          const dig = this.input.value.replace(/\D/g, '');
          const ex = this.items.find(c => c.documento === dig) || (this.items.length === 1 ? this.items[0] : null);
          if (ex) this.elegir(ex); else if (this.input.value.trim().length >= 2) this.abrirNuevo(this.input.value.trim());
        }
      } else if (e.key === 'Escape') { if (!this.sug.hidden) { e.stopPropagation(); e.preventDefault(); this.sug.hidden = true; } }
    }
    elegir(c) {
      this.cliente = c; this.nuevo = false;
      this.sug.hidden = true; this.boxBuscar.hidden = true; this.boxNuevo.hidden = true; this.boxSel.hidden = false;
      this.boxSel.querySelector('.cp-av').textContent = c.iniciales;
      this.boxSel.querySelector('.cp-nom').textContent = c.nombre;
      const extra = [c.telefono, c.email].filter(Boolean).join(' · ');
      this.boxSel.querySelector('.cp-doc').textContent = `${c.tipo_doc} ${c.documento || ''}${extra ? ' · ' + extra : ''}`;
      const tags = [];
      if (c.fijo) tags.push('<span class="etq am">Membresía</span>');
      if (c.visitas) tags.push(`<span class="etq gris">${c.visitas} ${c.visitas === 1 ? 'visita' : 'visitas'}</span>`);
      else if (c.visitas === 0) tags.push('<span class="etq azul">Primera vez</span>');
      this.boxSel.querySelector('.cp-tags').innerHTML = tags.join('');
      this.op.onChange?.(c);
    }
    abrirNuevo(q) {
      this.cliente = null; this.nuevo = true;
      this.sug.hidden = true; this.boxBuscar.hidden = true; this.boxSel.hidden = true; this.boxNuevo.hidden = false;
      this.boxNuevo.querySelectorAll('[data-k]').forEach(i => { i.value = i.tagName === 'SELECT' ? i.options[0].value : ''; });
      const dig = q.replace(/\s/g, '');
      let tipo = this.soloEmpresas ? 'RUC' : 'DNI';
      if (/^\d+$/.test(dig)) {
        if (dig.length === 11) tipo = 'RUC'; else if (dig.length === 8 && !this.soloEmpresas) tipo = 'DNI';
        this.campo('documento').value = dig;
      } else this.campo('nombre').value = q;
      const r = this.root.querySelector(`.cp-tipo input[value="${tipo}"]`); if (r) r.checked = true;
      this.ajustarTipo();
      (this.campo('documento').value ? this.campo('nombre') : this.campo('documento')).focus();
      this.op.onChange?.(null);
    }
    ajustarTipo() {
      const t = this.tipo(), ruc = t === 'RUC';
      this.root.querySelector('.cp-lbl-doc').textContent = { RUC: 'RUC (11 dígitos)', DNI: 'DNI (8 dígitos)', CE: 'N.° de carné' }[t];
      this.root.querySelector('.cp-lbl-nom').textContent = ruc ? 'Razón social' : 'Nombre completo';
      this.campo('documento').maxLength = LARGO[t] || 12;
      this.campo('documento').inputMode = t === 'CE' ? 'text' : 'numeric';
      this.root.querySelectorAll('.solo-ruc').forEach(x => x.hidden = !ruc);
    }
    limpiar() {
      this.cliente = null; this.nuevo = false; this.items = [];
      this.input.value = ''; this.sug.hidden = true;
      this.boxBuscar.hidden = false; this.boxSel.hidden = true; this.boxNuevo.hidden = true;
      this.op.onChange?.(null);
    }
    poner(c) { if (c) this.elegir(c); else this.limpiar(); }
    /** Datos para enviar al servidor, o un mensaje de error. */
    valor(requerido = true) {
      if (this.cliente) return { cliente_id: this.cliente.id };
      if (this.nuevo) {
        const d = { tipo_doc: this.tipo() };
        this.boxNuevo.querySelectorAll('[data-k]').forEach(i => { d[i.dataset.k] = i.value.trim(); });
        if (!d.documento) return { error: `Escribe el número de ${d.tipo_doc}.` };
        if (LARGO[d.tipo_doc] && d.documento.length !== LARGO[d.tipo_doc]) return { error: `El ${d.tipo_doc} debe tener ${LARGO[d.tipo_doc]} dígitos.` };
        if (!d.nombre) return { error: d.tipo_doc === 'RUC' ? 'Escribe la razón social.' : 'Escribe el nombre del cliente.' };
        return { cliente_nuevo: d };
      }
      return requerido ? { error: 'Busca al cliente por DNI, RUC o nombre, o regístralo.' } : {};
    }
  }

  // ------------------------------------------------------------ ventana de alta / edición
  function abrirCliente(c, alGuardar) {
    const dlg = document.getElementById('dlgCliente'); if (!dlg) return;
    const $ = id => document.getElementById(id);
    $('cliTitulo').textContent = c ? 'Editar cliente' : 'Nuevo cliente';
    const tipo = c?.tipo_doc || 'RUC';
    dlg.querySelector(`#cliTipo input[value="${tipo}"]`).checked = true;
    $('cliDoc').value = c?.documento || ''; $('cliNom').value = c?.nombre || ''; $('cliRep').value = c?.representante || '';
    $('cliTel').value = c?.telefono || ''; $('cliEmail').value = c?.email || ''; $('cliSunat').value = c?.direccion_sunat || 'otra';
    $('cliNotas').value = c?.notas || ''; $('cliError').hidden = true;
    const ajustar = () => {
      const t = dlg.querySelector('#cliTipo input:checked').value, ruc = t === 'RUC';
      $('cliLblDoc').textContent = { RUC: 'RUC', DNI: 'DNI', CE: 'N.° de carné' }[t];
      $('cliLblNom').textContent = ruc ? 'Razón social' : 'Nombre completo';
      $('cliDoc').maxLength = LARGO[t] || 12;
      dlg.querySelectorAll('.cli-ruc').forEach(x => x.hidden = !ruc);
    };
    dlg.querySelectorAll('#cliTipo input').forEach(r => r.onchange = ajustar);
    ajustar();
    $('fCliente').onsubmit = async e => {
      e.preventDefault();
      const datos = { tipo_doc: dlg.querySelector('#cliTipo input:checked').value, documento: $('cliDoc').value, nombre: $('cliNom').value,
        representante: $('cliRep').value, telefono: $('cliTel').value, email: $('cliEmail').value, direccion_sunat: $('cliSunat').value, notas: $('cliNotas').value };
      const btn = $('cliGuardar'); btn.disabled = true;
      try {
        const j = await postJSON(c ? `/api/clientes/${c.id}` : '/api/clientes', datos);
        dlg.close(); alGuardar ? alGuardar(j.cliente) : location.reload();
      } catch (err) { $('cliError').textContent = err.message; $('cliError').hidden = false; }
      finally { btn.disabled = false; }
    };
    dlg.showModal(); setTimeout(() => $('cliDoc').focus(), 30);
  }

  window.ClientePicker = ClientePicker;
  window.abrirCliente = abrirCliente;
  window.postJSON = postJSON;
})();
