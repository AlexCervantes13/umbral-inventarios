'use strict';

const sections = { resumen: 'Resumen', catalogo: 'Catálogo', movimientos: 'Movimientos', reposicion: 'Reposición' };
const stateLabels = { agotado: 'Agotado', reponer: 'Reponer', estable: 'Estable' };
const page = document.querySelector('#page');
const dialog = document.querySelector('#modal');
const number = new Intl.NumberFormat('es-MX', { maximumFractionDigits: 2 });
const dayFormat = new Intl.DateTimeFormat('es-MX', { day: 'numeric', month: 'short' });
const fullDate = new Intl.DateTimeFormat('es-MX', { day: 'numeric', month: 'long', year: 'numeric' });
const svgNS = 'http://www.w3.org/2000/svg';
const perPage = 12;
let data = null;
let movements = [];
let moveRequest = 0;
let stateRequest = 0;
let toastTimer;
let searchTerm = '';
let category = '';
let stockFilter = '';
let reorderFilter = 'pendientes';
let catalogPage = 0;
let movesPage = 0;
let reorderPage = 0;
let movementFilters = {};
let movementError = '';
let loadingMoves = false;
let previousPage = 'resumen';

function node(tag, cls, ...children) {
  const result = document.createElement(tag);
  if (cls) result.className = cls;
  result.append(...children.filter(value => value !== null && value !== undefined));
  return result;
}

function graphic(tag, attrs) {
  const result = document.createElementNS(svgNS, tag);
  for (const [key, value] of Object.entries(attrs)) result.setAttribute(key, value);
  return result;
}

function icon(name) {
  const result = graphic('svg', { class: 'icon', 'aria-hidden': 'true' });
  result.append(graphic('use', { href: '#i-' + name }));
  return result;
}

function action(label, className, fn, glyph) {
  const result = node('button', className, glyph ? icon(glyph) : null, label);
  result.type = 'button';
  result.addEventListener('click', fn);
  return result;
}

function go(label, target) {
  const result = node('a', 'link-action', label, icon('arrow'));
  result.href = '#' + target;
  return result;
}

function section() {
  const key = location.hash.slice(1);
  return Object.hasOwn(sections, key) ? key : 'resumen';
}

function norm(value) {
  return value.toLocaleLowerCase('es').normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}

function numeric(value) { return number.format(value); }

function dateValue(value) {
  const [y, m, d] = value.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d, 12);
}

function isoDay(date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'), String(date.getDate()).padStart(2, '0')].join('-');
}

function localDate(value) { return dayFormat.format(dateValue(value)); }
function badge(label, type) { return node('span', 'badge ' + type, label); }
function productLabel(p) { return node('div', 'product-info', node('strong', '', p.nombre), node('small', 'mono', p.sku)); }

function toast(message) {
  const el = document.querySelector('#toast');
  clearTimeout(toastTimer);
  el.textContent = message;
  toastTimer = setTimeout(() => { el.textContent = ''; }, 4400);
}

async function api(path, options = {}) {
  let response;
  try { response = await fetch(path, { cache: 'no-store', ...options }); }
  catch { throw new Error('No se pudo conectar con el servidor local de Umbral.'); }
  let content;
  try { content = await response.json(); }
  catch { throw new Error('El servidor devolvió una respuesta ilegible.'); }
  if (!response.ok) throw new Error(content.error || 'No se pudo completar la operación.');
  return content;
}

async function refresh() {
  const request = ++stateRequest;
  try {
    const next = await api('/api/estado');
    if (request !== stateRequest) return;
    data = next;
    document.querySelector('#today').replaceChildren(icon('calendar'), fullDate.format(dateValue(data.fecha)));
    if (section() === 'movimientos') await loadMovements();
    else render();
  } catch (err) {
    if (request !== stateRequest) return;
    page.replaceChildren(node('div','page-head',node('div','',node('h1','','Inventario sin conexión'),node('p','',err.message)),action('Reintentar','btn',refresh,'reload')));
  }
}

function head(title, blurb, btn) {
  return node('header', 'page-head', node('div','',node('h1','',title),node('p','',blurb)),btn);
}

function panelHead(title, description, control) {
  return node('div','panel-head',node('div','',node('h2','',title),description ? node('p','',description) : null),control);
}

function metric(title, value, hint, glyph, style = '') {
  return node('div','metric ' + style,node('div','metric-top',node('span','glyph ' + style,icon(glyph)),title),
    node('strong','',numeric(value)),node('small','',hint));
}

function getPriority() {
  const level = { agotado: 0, reponer: 1, estable: 2 };
  return [...data.productos].sort((a, b) =>
    level[a.analisis.estado] - level[b.analisis.estado] ||
    b.analisis.sugerencia - a.analisis.sugerencia ||
    a.nombre.localeCompare(b.nombre, 'es'));
}

function demandChart() {
  const days = [];
  const date = dateValue(data.fecha);
  date.setDate(date.getDate() - 14);
  for (let i = 0; i < 14; i++) {
    days.push({ date: isoDay(date), value: 0 });
    date.setDate(date.getDate() + 1);
  }
  const slots = new Map(days.map(day => [day.date, day]));
  for (const product of data.productos) {
    for (const point of product.analisis.serie) {
      const slot = slots.get(point.fecha);
      if (slot) slot.value += point.cantidad;
    }
  }
  const peak = Math.max(4, ...days.map(day => day.value));
  const power = Math.pow(10, Math.floor(Math.log10(peak / 4)));
  const step = Math.ceil(peak / 4 / power) * power;
  const limit = step * 4;
  const left = 36, right = 510, top = 10, bottom = 122;
  const svg = graphic('svg', { class:'chart-svg', viewBox:'0 0 522 147', role:'img' });
  svg.setAttribute('aria-label','Salidas diarias en unidades. ' + days.map(d => localDate(d.date) + ', ' + d.value).join('. '));
  for (let i = 0; i <= 4; i++) {
    const y = bottom - (bottom - top) * i / 4;
    svg.append(graphic('line', { x1:left, y1:y, x2:right, y2:y, class:'grid' }));
    const label = graphic('text', { x:left - 8, y:y + 3, 'text-anchor':'end' });
    label.textContent = numeric(step * i);
    svg.append(label);
  }
  const slotWidth = (right - left) / days.length;
  days.forEach((day,i) => {
    const center = left + (i + .5) * slotWidth;
    const h = (bottom - top) * day.value / limit;
    const rect = graphic('rect', { x:center - slotWidth * .31, y:bottom - h, width:slotWidth * .62, height:h, rx:2.5, class: i === days.length - 1 ? 'bar last' : 'bar' });
    const title = graphic('title', {});
    title.textContent = localDate(day.date) + ' · ' + numeric(day.value) + ' unidades';
    rect.append(title);
    svg.append(rect);
    if (i % 3 === 0 || i === 13) {
      const label = graphic('text', { x:center, y:140, 'text-anchor':'middle' });
      label.textContent = day.date.slice(-2);
      svg.append(label);
    }
  });
  return node('section','panel',panelHead('Consumo diario','Unidades de salida por día',node('span','chart-period','14 días completos')),
    node('div','chart-area',svg,node('div','chart-legend',node('span','chart-key'),localDate(days[0].date) + ' – ' + localDate(days.at(-1).date))));
}

function priorityPanel(products) {
  const list = node('div','priority-list');
  for (const p of products.slice(0,3)) {
    list.append(node('div','priority-row',node('div','',action(p.nombre,'',() => openDetail(p.id)),
      node('small','',p.sku + ' · ' + numeric(p.existencias) + ' en almacén')),
      badge(stateLabels[p.analisis.estado], p.analisis.estado)));
  }
  if (!products.length) list.append(node('p','empty','El almacén no tiene pendientes de reposición.'));
  return node('section','panel',panelHead('Prioridades de reposición','Productos que requieren revisión'),list,
    node('div','priority-tail',go('Ver reposición','reposicion')));
}

function table(headers, rows, name) {
  const element = node('table');
  element.setAttribute('aria-label',name);
  const labels = node('tr');
  headers.forEach(head => {
    const cell = node('th',Array.isArray(head) ? head[1] : '',Array.isArray(head) ? head[0] : head);
    cell.scope = 'col';
    labels.append(cell);
  });
  const body = node('tbody');
  for (const cells of rows) {
    const row = node('tr');
    for (const cell of cells) row.append(node('td',Array.isArray(cell) ? cell[1] : '',Array.isArray(cell) ? cell[0] : cell));
    body.append(row);
  }
  element.append(node('thead','',labels),body);
  return node('div','table-wrap',element);
}

function movementTable(items, compact = false) {
  if (!items.length) return node('p','empty',compact ? 'Registra una entrada para iniciar la bitácora.' : 'No se encontraron movimientos para los filtros seleccionados.');
  const headers = compact ? ['Fecha','Producto','Tipo',['Cantidad','number']] : ['Folio','Fecha','Producto','Tipo',['Cantidad','number'],'Nota'];
  return table(headers,items.map(m => {
    const dateCell = node('span','nowrap', localDate(m.fecha) + (compact ? '' : ' ' + m.fecha.slice(0,4)) + ' · ' + m.fecha.slice(11,16));
    const qty = node('strong','nowrap',(m.tipo === 'entrada' ? '+' : '−') + numeric(m.cantidad) + ' ' + m.unidad);
    const cells = [dateCell,productLabel(m),badge(m.tipo === 'entrada' ? 'Entrada' : 'Salida', m.tipo),[qty,'number']];
    if (!compact) {
      cells.unshift([String(m.id).padStart(4,'0'),'mono']);
      cells.push([m.nota || '—','note']);
    }
    return cells;
  }),'Bitácora de movimientos');
}

function overview() {
  const priority = getPriority().filter(p => p.analisis.estado !== 'estable');
  const count = data.productos.length;
  page.replaceChildren(head('Resumen del almacén','Existencias, consumo y prioridades de reposición.',action('Registrar movimiento','btn',() => openMovement(),'add')),
    node('section','metric-grid',
      metric('Existencias totales',data.productos.reduce((sum,p) => sum + p.existencias,0),'unidades registradas','layers','featured'),
      metric('Productos en catálogo',count,'referencias distintas','catalogo'),
      metric('Requieren revisión',priority.length,'agotados o en reorden','alert','alert'),
      metric('Sin existencias',data.productos.filter(p => !p.existencias).length,'productos agotados','circle','danger')),
    node('div','overview',demandChart(),priorityPanel(priority)),
    node('section','panel',panelHead('Últimos movimientos','Operaciones más recientes del almacén',go('Ver bitácora','movimientos')),movementTable(data.movimientos.slice(0,5),true)));
}

function selectOption(value, label) {
  const option = node('option','',label);
  option.value = value;
  return option;
}

function selectControl(name, items, value) {
  const el = node('select');
  el.name = name;
  items.forEach(item => el.append(selectOption(item[0],item[1])));
  el.value = value;
  return el;
}

function inputControl(name, type, val) {
  const el = node('input');
  el.name = name;
  el.type = type;
  el.value = val ?? '';
  return el;
}

function field(label, control, extra = '') {
  return node('label','field ' + extra,node('span','',label),control);
}

function pagination(count, index, setIndex, noun) {
  const pages = Math.max(1, Math.ceil(count / perPage));
  const previous = action('Anterior','btn secondary compact',() => setIndex(index - 1));
  const following = action('Siguiente','btn secondary compact',() => setIndex(index + 1));
  previous.disabled = index === 0;
  following.disabled = index >= pages - 1;
  return node('div','table-foot',node('span','',count ? (index * perPage + 1) + '–' + Math.min((index + 1) * perPage,count) + ' de ' + numeric(count) + ' ' + noun : '0 ' + noun),
    pages > 1 ? node('div','pagination',previous,following) : null);
}

function catalog() {
  const search = inputControl('buscar','search',searchTerm);
  search.placeholder = 'Nombre o SKU';
  const categories = [...new Set(data.productos.map(p => p.categoria))].sort((a,b) => a.localeCompare(b,'es'));
  const categorySelect = selectControl('categoria',[['','Todas las categorías'],...categories.map(x => [x,x])],category);
  const statusSelect = selectControl('estado',[['','Todos los estados'],...Object.entries(stateLabels)],stockFilter);
  const list = node('div');
  const updateList = () => {
    const query = norm(searchTerm.trim());
    const matches = data.productos.filter(p =>
      (!query || norm(p.nombre + ' ' + p.sku).includes(query)) &&
      (!category || p.categoria === category) && (!stockFilter || stockFilter === p.analisis.estado));
    catalogPage = Math.min(catalogPage, Math.max(0,Math.ceil(matches.length / perPage) - 1));
    const rows = matches.slice(catalogPage * perPage,(catalogPage + 1) * perPage).map(p => {
      const edit = action('','icon-btn',() => openProduct(p.id),'edit');
      edit.setAttribute('aria-label','Editar ' + p.nombre);
      edit.title = 'Editar producto';
      return [productLabel(p),p.categoria,p.unidad,[numeric(p.existencias),'number'],[numeric(p.analisis.punto_reorden),'number'],badge(stateLabels[p.analisis.estado],p.analisis.estado),edit];
    });
    list.replaceChildren(matches.length ? table(['Producto','Categoría','Unidad',['Existencias','number'],['Punto de reorden','number'],'Estado','Editar'],rows,'Catálogo de productos') :
      node('p','empty',data.productos.length ? 'No se encontraron productos con estos filtros.' : 'Crea tu primer producto para comenzar.'),
      pagination(matches.length,catalogPage,i => { catalogPage = i; updateList(); },'productos'));
  };
  search.addEventListener('input',() => { searchTerm = search.value; catalogPage = 0; updateList(); });
  categorySelect.addEventListener('change',() => { category = categorySelect.value; catalogPage = 0; updateList(); });
  statusSelect.addEventListener('change',() => { stockFilter = statusSelect.value; catalogPage = 0; updateList(); });
  const searchField = field('Buscar producto',search,'search-wrap');
  searchField.append(icon('search'));
  page.replaceChildren(head('Catálogo de productos','Consulta las existencias y los parámetros de cada producto.',action('Nuevo producto','btn',() => openProduct(),'add')),
    node('section','panel',node('div','toolbar',searchField,field('Categoría',categorySelect),field('Estado',statusSelect)),list));
  updateList();
}

function queryString(filters) {
  const params = new URLSearchParams();
  for (const [key,value] of Object.entries(filters)) if (value) params.set(key,value);
  return params.size ? '?' + params.toString() : '';
}

async function loadMovements() {
  const request = ++moveRequest;
  loadingMoves = true;
  movementError = '';
  if (section() === 'movimientos' && data) render();
  try {
    const answer = await api('/api/movimientos' + queryString(movementFilters));
    if (request !== moveRequest) return;
    movements = answer.movimientos;
  } catch (err) {
    if (request !== moveRequest) return;
    movementError = err.message;
  }
  loadingMoves = false;
  if (section() === 'movimientos') render();
}

function ledger() {
  const product = selectControl('producto_id',[['','Todos los productos'],...data.productos.map(p => [p.id,p.sku + ' · ' + p.nombre])],movementFilters.producto_id || '');
  const type = selectControl('tipo',[['','Todos'],['entrada','Entrada'],['salida','Salida']],movementFilters.tipo || '');
  const from = inputControl('desde','date',movementFilters.desde);
  const to = inputControl('hasta','date',movementFilters.hasta);
  if (from.value) to.min = from.value;
  if (to.value) from.max = to.value;
  const download = node('a','btn secondary',icon('download'),'Exportar CSV');
  download.href = '/api/exportar.csv' + queryString(movementFilters);
  download.download = 'movimientos.csv';
  const filters = node('form','toolbar',field('Producto',product,'filter-product'),field('Tipo',type),field('Desde',from),field('Hasta',to),download);
  filters.addEventListener('submit', ev => ev.preventDefault());
  filters.addEventListener('change', ev => {
    if (!filters.reportValidity()) return;
    movementFilters = Object.fromEntries(new FormData(filters));
    movesPage = 0;
    loadMovements();
  });
  movesPage = Math.min(movesPage, Math.max(0, Math.ceil(movements.length / perPage) - 1));
  const list = loadingMoves ? node('p','empty','Consultando movimientos…') :
    movementError ? node('div','empty',movementError,' ',action('Reintentar','btn secondary compact',loadMovements)) :
    node('div','',movementTable(movements.slice(movesPage * perPage,(movesPage + 1) * perPage)),
      pagination(movements.length,movesPage,i => { movesPage = i; ledger(); },'movimientos'));
  page.replaceChildren(head('Movimientos','Registra entradas y salidas, o consulta la bitácora por fecha y producto.',action('Registrar movimiento','btn',() => openMovement(),'add')), node('section','panel',filters,list));
}

function replenishment() {
  const all = getPriority();
  const selection = all.filter(p => reorderFilter === 'todos' || (reorderFilter === 'pendientes' ? p.analisis.estado !== 'estable' : p.analisis.estado === 'estable'));
  const tabs = node('div','tabs');
  tabs.setAttribute('aria-label','Filtrar recomendaciones');
  for (const [value,label] of [['pendientes','Por revisar'],['estables','Estables'],['todos','Todos']]) {
    const btn = action(label,'tab',() => { reorderFilter = value; reorderPage = 0; replenishment(); });
    btn.setAttribute('aria-pressed',value === reorderFilter);
    tabs.append(btn);
  }
  reorderPage = Math.min(reorderPage,Math.max(0,Math.ceil(selection.length / perPage) - 1));
  const rows = selection.slice(reorderPage * perPage,(reorderPage + 1) * perPage).map(p =>
    [productLabel(p),badge(stateLabels[p.analisis.estado],p.analisis.estado),[numeric(p.existencias),'number'],[numeric(p.analisis.ritmo),'number'],[numeric(p.analisis.punto_reorden),'number'],
      [node('strong','',numeric(p.analisis.sugerencia)),'number'],action('Ver cálculo','link-action',() => openDetail(p.id))]);
  page.replaceChildren(head('Reposición','Revisa el consumo estimado y la cantidad sugerida para cada producto.'),tabs,
    node('section','panel',selection.length ? table(['Producto','Estado',['Existencias','number'],['Unid./día','number'],['Reorden','number'],['Sugerencia','number'],'Detalle'],rows,'Recomendaciones de reposición') :
      node('p','empty','No hay productos en esta selección.'),
      pagination(selection.length,reorderPage,i => { reorderPage = i; replenishment(); },'productos')));
}

function render() {
  const key = section();
  for (const el of document.querySelectorAll('.nav-link')) {
    if (el.hash === '#' + key) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  }
  document.title = sections[key] + ' · Umbral';
  document.querySelector('#crumb-page').textContent = sections[key];
  if (!data) return;
  ({ resumen:overview, catalogo:catalog, movimientos:ledger, reposicion:replenishment })[key]();
}

function modal(title, summary) {
  if (dialog.open) dialog.close();
  const heading = node('h2','',title);
  heading.id = 'modal-title';
  const close = action('','icon-btn',() => dialog.close(),'close');
  close.setAttribute('aria-label','Cerrar');
  const body = node('div','dialog-body');
  dialog.replaceChildren(node('div','dialog-head',node('div','',heading,summary ? node('p','subtext',summary) : null),close),body);
  return body;
}

function showModal(control) {
  dialog.showModal();
  if (control) control.focus();
}

function formButtons(form, label, fields, save) {
  const error = node('p','form-error');
  error.setAttribute('role','alert');
  const submit = node('button','btn',label);
  submit.type = 'submit';
  form.append(fields,error,node('div','dialog-actions',action('Cancelar','btn secondary',() => dialog.close()),submit));
  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (submit.disabled) return;
    error.textContent = '';
    submit.disabled = true;
    try {
      const message = await save();
      dialog.close();
      toast(message);
      await refresh();
    } catch (err) {
      error.textContent = err.message;
    } finally {
      submit.disabled = false;
    }
  });
}

function send(method, payload) {
  return { method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload) };
}

function openProduct(id) {
  const product = data.productos.find(p => p.id === id);
  const body = modal(product ? 'Editar producto' : 'Nuevo producto',product ? product.sku : 'El saldo inicial se registra después mediante una entrada.');
  const form = node('form');
  const textField = (name,value,limit) => {
    const input = inputControl(name,'text',value);
    input.maxLength = limit;
    input.required = true;
    return input;
  };
  const sku = textField('sku',product?.sku,32);
  sku.placeholder = 'PAP-001';
  sku.pattern = '[A-Za-z0-9][A-Za-z0-9._\\-]{0,31}';
  sku.title = 'Usa letras sin acentos, números, punto, guion o guion bajo.';
  sku.disabled = Boolean(product);
  const name = textField('nombre',product?.nombre,100);
  const cat = textField('categoria',product?.categoria,60);
  const unit = textField('unidad',product?.unidad ?? 'pieza',20);
  const lead = inputControl('plazo_dias','number',product?.plazo_dias ?? 3);
  const safety = inputControl('seguridad_dias','number',product?.seguridad_dias ?? 2);
  Object.assign(lead,{min:1,max:180,step:1,required:true});
  Object.assign(safety,{min:0,max:90,step:1,required:true});
  const fields = node('div','form-fields',field('SKU',sku),field('Unidad de medida',unit),field('Nombre del producto',name,'wide'),field('Categoría',cat,'wide'),field('Plazo de entrega (días)',lead),field('Seguridad (días)',safety));
  if (product) fields.append(node('p','help wide','La unidad de medida se conserva cuando el producto ya tiene movimientos.'));
  formButtons(form,product ? 'Guardar cambios' : 'Crear producto',fields,async () => {
    const payload = {sku:sku.value.trim().toUpperCase(),nombre:name.value.trim(),categoria:cat.value.trim(),unidad:unit.value.trim(),plazo_dias:Number(lead.value),seguridad_dias:Number(safety.value)};
    await api('/api/productos' + (product ? '/' + id : ''),send(product ? 'PUT' : 'POST',payload));
    return product ? 'Cambios guardados.' : 'Producto creado. Ya puedes registrar su primera entrada.';
  });
  body.append(form);
  showModal(product ? name : sku);
}

function movementToken() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes,b => b.toString(16).padStart(2,'0')).join('');
}

function openMovement(productId) {
  if (!data.productos.length) {
    const body = modal('Registrar movimiento','Primero agrega un producto al catálogo.');
    body.append(action('Nuevo producto','btn',() => openProduct(),'add'));
    showModal();
    return;
  }
  const body = modal('Registrar movimiento','El movimiento quedará identificado en la bitácora.');
  const form = node('form');
  const products = selectControl('producto_id',[['','Selecciona un producto'],...data.productos.map(p => [p.id,p.sku + ' · ' + p.nombre])],productId ?? '');
  products.required = true;
  const type = selectControl('tipo',[['entrada','Entrada'],['salida','Salida']],'entrada');
  const quantity = inputControl('cantidad','number','');
  Object.assign(quantity,{min:1,max:1000000,step:1,required:true});
  const note = inputControl('nota','text','');
  Object.assign(note,{maxLength:240,placeholder:'Motivo o referencia del movimiento'});
  const availability = node('p','help wide');
  const update = () => {
    const p = data.productos.find(x => x.id === Number(products.value));
    availability.textContent = p ? 'Existencias actuales: ' + numeric(p.existencias) + ' (' + p.unidad + ').' : '';
  };
  products.addEventListener('change',update);
  update();
  const fields = node('div','form-fields',field('Producto',products,'wide'),field('Tipo de movimiento',type),field('Cantidad',quantity),availability,field('Nota (opcional)',note,'wide'));
  let key;
  let lastPayload;
  formButtons(form,'Registrar movimiento',fields,async () => {
    const payload = {producto_id:Number(products.value),tipo:type.value,cantidad:Number(quantity.value),nota:note.value.trim()};
    const signature = JSON.stringify(payload);
    if (lastPayload !== signature) { key = movementToken(); lastPayload = signature; }
    const answer = await api('/api/movimientos',send('POST',{...payload,clave:key}));
    return 'Movimiento registrado · Folio ' + String(answer.id).padStart(4,'0') + '.';
  });
  body.append(form);
  showModal(products);
}

function openDetail(id) {
  const product = data.productos.find(p => p.id === id);
  if (!product) return;
  const analysis = product.analisis;
  const body = modal('Cálculo de reposición',product.sku + ' · ' + product.nombre);
  const pair = (label,value) => node('div','detail-metric',node('small','',label),node('strong','',value));
  const rows = [['Estado',stateLabels[analysis.estado]],['Existencias',numeric(product.existencias) + ' ' + product.unidad],
    ['Método',analysis.modelo],['Historial evaluado',analysis.dias + ' días completos'],['Consumo estimado',numeric(analysis.ritmo) + ' unid./día'],
    ['Plazo de entrega',product.plazo_dias + ' días'],['Margen de seguridad',product.seguridad_dias + ' días']];
  if (analysis.mae_media !== null && analysis.mae_suavizado !== null) {
    rows.push(['Error medio · media móvil',numeric(analysis.mae_media) + ' unid.'],['Error medio · suavizado',numeric(analysis.mae_suavizado) + ' unid.']);
  }
  const list = node('dl','detail-list');
  rows.forEach(([label,value]) => list.append(node('dt','',label),node('dd','',value)));
  body.append(node('div','detail-metrics',pair('Punto de reorden',numeric(analysis.punto_reorden)),pair('Reposición sugerida',numeric(analysis.sugerencia))),list,
    node('p','detail-note',analysis.ritmo === 0 ? 'El historial disponible aún no sustenta una cantidad de compra. Revisa el producto y captura las salidas conforme ocurran.' :
      'El punto de reorden redondea hacia arriba el consumo estimado durante el plazo de entrega y el margen de seguridad. Al alcanzar ese punto, la sugerencia cubre siete días adicionales y descuenta las existencias.'),
    node('div','dialog-actions',action('Cerrar','btn secondary',() => dialog.close()),action('Registrar movimiento','btn',() => openMovement(id),'add')));
  showModal();
}

const navigation = document.querySelector('#navigation');
for (const [key,label] of Object.entries(sections)) {
  const link = node('a','nav-link',icon(key),label);
  link.href = '#' + key;
  navigation.append(link);
}
document.querySelector('.skip').addEventListener('click',event => {
  event.preventDefault();
  document.querySelector('main').focus();
});
window.addEventListener('hashchange',() => {
  const key = section();
  if (key === previousPage) return;
  previousPage = key;
  if (dialog.open) dialog.close();
  if (key === 'movimientos' && data) loadMovements();
  else render();
  window.scrollTo(0,0);
});
dialog.addEventListener('click',event => {
  if (event.target !== dialog) return;
  const rect = dialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
});
previousPage = section();
render();
refresh();
