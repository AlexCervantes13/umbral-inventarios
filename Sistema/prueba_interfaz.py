"""Pruebas de usuario en Chrome o Chromium. Ejecutar como usuario normal.

Requiere Python con websockets y un navegador instalado. Ejemplo:
  python3 -B prueba_interfaz.py --capturas capturas --evidencia resultado.txt
Genera una base demo y un perfil de navegador en un directorio temporal propio.
"""

import argparse
import asyncio
import base64
import csv
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.request import urlopen

from app import Servidor
from inventario import iniciar


def exigir(condicion, mensaje):
    if not condicion:
        raise AssertionError(mensaje)


class Navegador:
    """Interactúa con los controles de la aplicación mediante Chrome DevTools."""

    def __init__(self, websocket, capturas):
        self.ws = websocket
        self.capturas = capturas
        self.secuencia = 0
        self.errores = []

    async def cdp(self, metodo, **parametros):
        self.secuencia += 1
        solicitud = {'id': self.secuencia, 'method': metodo, 'params': parametros}
        await self.ws.send(json.dumps(solicitud))
        while True:
            respuesta = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=12))
            if respuesta.get('method') == 'Runtime.exceptionThrown':
                self.errores.append(respuesta['params']['exceptionDetails'])
            if respuesta.get('id') == self.secuencia:
                if 'error' in respuesta:
                    raise RuntimeError(f"{metodo}: {respuesta['error']}")
                return respuesta['result']

    async def js(self, expresion):
        salida = await self.cdp('Runtime.evaluate', expression=expresion,
                                returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in salida:
            raise AssertionError(salida['exceptionDetails'])
        return salida['result'].get('value')

    async def esperar(self, condicion):
        fin = time.monotonic() + 10
        while time.monotonic() < fin:
            if await self.js('Boolean(' + condicion + ')'):
                return
            await asyncio.sleep(.06)
        vista = await self.js('document.body.innerText.slice(-600)')
        raise AssertionError(f'No se cumplió {condicion}. Pantalla: {vista}')

    async def clic(self, selector):
        elemento = 'document.querySelector(' + json.dumps(selector) + ')'
        await self.esperar(elemento)
        await self.js(elemento + '.click()')

    async def boton(self, titulo, selector='#page button'):
        expresion = 'Array.from(document.querySelectorAll(%s)).find(b=>b.textContent.trim()=== %s)' % (
            json.dumps(selector), json.dumps(titulo))
        await self.esperar(expresion)
        await self.js(expresion + '.click()')

    async def ir(self, seccion, titulo):
        await self.clic('.nav-link[href="#' + seccion + '"]')
        await self.esperar('document.querySelector("h1")?.textContent === ' + json.dumps(titulo))

    async def escribir(self, selector, valor, evento='input'):
        await self.js("""(() => {
            const campo = document.querySelector(%s);
            campo.value = %s;
            campo.dispatchEvent(new Event(%s, {bubbles:true}));
        })()""" % (json.dumps(selector), json.dumps(str(valor)), json.dumps(evento)))

    async def guardar(self):
        await self.clic('#modal button[type=submit]')

    async def foto(self, nombre):
        if self.capturas is not None:
            salida = await self.cdp('Page.captureScreenshot', format='png', captureBeyondViewport=False)
            (self.capturas / (nombre + '.png')).write_bytes(base64.b64decode(salida['data']))

    async def filas(self):
        return await self.js("Array.from(document.querySelectorAll('#page tbody tr'),"
                             "f=>Array.from(f.cells,c=>c.innerText.trim()))")

    async def buscar(self, consulta, sku):
        await self.escribir('[type=search]', consulta)
        await self.esperar("document.querySelectorAll('tbody tr').length === 1 && "
                           "document.querySelector('tbody .mono')?.textContent === " + json.dumps(sku))

    async def datos_calculo(self):
        return await self.js("""Object.fromEntries([
           ...Array.from(document.querySelectorAll('#modal .detail-metric'),
                         x=>[x.querySelector('small').textContent,x.querySelector('strong').textContent]),
           ...Array.from(document.querySelectorAll('#modal dt'),x=>[x.textContent,x.nextElementSibling.textContent])
        ])""")


async def solicitar_movimiento(b, tipo, cantidad):
    await b.boton('Registrar movimiento', '#modal button')
    await b.escribir('#modal [name=tipo]', tipo, 'change')
    await b.escribir('#modal [name=cantidad]', cantidad)
    await b.escribir('#modal [name=nota]', 'Recepción de prueba' if tipo == 'entrada' else 'Validación de saldo')
    await b.guardar()


async def detalle_papel(b):
    await b.ir('reposicion', 'Reposición')
    await b.boton('Todos')
    fila = "Array.from(document.querySelectorAll('#page tbody tr')).find(f=>f.innerText.includes('PAP-001'))"
    await b.esperar(fila)
    await b.js(fila + ".querySelector('button').click()")
    await b.esperar("document.querySelector('#modal[open] dt')")
    return await b.datos_calculo()


async def aceptacion(b, descargas, registrar):
    await b.esperar("document.querySelector('.metric strong')")
    metricas = await b.js("Array.from(document.querySelectorAll('.metric strong'),x=>x.textContent)")
    exigir(metricas[1:4] == ['12', '4', '1'], f'Indicadores de demostración: {metricas}')
    registrar('PA_01', f'Resumen inicial: {metricas[1]} referencias, {metricas[2]} por revisar, {metricas[3]} agotada.')
    d = await detalle_papel(b)
    exigir((d['Existencias'], d['Consumo estimado'], d['Punto de reorden'], d['Reposición sugerida']) ==
           ('12 resma', '4 unid./día', '24', '40'), str(d))
    await b.foto('pa_02_calculo')
    registrar('PA_02', 'PAP-001: 12 resmas, ritmo 4 al día, punto de reorden 24, sugerencia 40.')
    await solicitar_movimiento(b, 'entrada', 40)
    await b.esperar("!document.querySelector('dialog').open && document.querySelector('#toast').textContent.includes('Folio')")
    folio = int((await b.js("document.querySelector('#toast').textContent")).rstrip('.').split()[-1])
    d = await detalle_papel(b)
    exigir((d['Existencias'], d['Estado'], d['Reposición sugerida']) == ('52 resma', 'Estable', '0'), str(d))
    await b.foto('pa_03_estable')
    registrar('PA_03', f'Entrada de 40 con folio {folio}; saldo 52, estado Estable, sugerencia 0.')
    await b.boton('Cerrar', '.dialog-actions button')
    await b.ir('movimientos', 'Movimientos')
    await b.esperar("document.querySelector('tbody tr')")
    producto = await b.js("Array.from(document.querySelector('.toolbar [name=producto_id]').options)"
                          ".find(o=>o.textContent.includes('PAP-001')).value")
    for campo, valor in [('producto_id', producto), ('tipo', 'entrada'),
                         ('desde', date.today().isoformat()), ('hasta', date.today().isoformat())]:
        await b.escribir('.toolbar [name=' + campo + ']', valor, 'change')
        await b.esperar("document.querySelector('tbody tr')")
    filas = await b.filas()
    exigir(len(filas) == 1 and int(filas[0][0]) == folio and '+40 resma' == filas[0][4], str(filas))
    await b.foto('pa_04_bitacora')
    await b.clic('a[download]')
    fin = time.monotonic() + 10
    archivo = None
    while time.monotonic() < fin:
        archivo = next(descargas.glob('*.csv'), None)
        if archivo and archivo.stat().st_size:
            break
        await asyncio.sleep(.07)
    exigir(archivo is not None, 'La descarga CSV no apareció.')
    with archivo.open(encoding='utf-8-sig', newline='') as f:
        registros = list(csv.DictReader(f))
    exigir(len(registros) == 1, f'Filas del CSV: {len(registros)}')
    r = registros[0]
    exigir((int(r['Folio']), r['SKU'], r['Tipo'], r['Cantidad'], r['Unidad']) ==
           (folio, 'PAP-001', 'entrada', '40', 'resma'), str(r))
    registrar('PA_04', f'Bitácora y CSV descargado: un registro de entrada de hoy, folio {folio}, PAP-001, 40 resmas.')
    await detalle_papel(b)
    await solicitar_movimiento(b, 'salida', 53)
    await b.esperar("document.querySelector('.form-error')?.textContent.includes('insuficientes')")
    mensaje = await b.js("document.querySelector('.form-error').textContent")
    await b.foto('pa_05_rechazo')
    await b.boton('Cancelar', '#modal button')
    await b.ir('catalogo', 'Catálogo de productos')
    await b.buscar('PAP-001', 'PAP-001')
    filas = await b.filas()
    exigir(filas[0][3] == '52', str(filas))
    registrar('PA_05', f'Salida de 53: «{mensaje}»; el catálogo conserva 52.')


async def auto_01(b, registrar):
    await b.ir('catalogo', 'Catálogo de productos')
    await b.boton('Nuevo producto')
    await b.escribir('#modal [name=sku]', 'UIF-050')
    await b.escribir('#modal [name=categoria]', 'Archivo')
    await b.guardar()
    await b.esperar("document.querySelector('#modal[open] [name=nombre]')?.validity.valueMissing && "
                    "document.activeElement?.name === 'nombre'")
    await b.foto('auto_01_obligatorio')
    # Al cancelar y buscar se comprueba que el intento incompleto no creó una ficha.
    await b.boton('Cancelar', '#modal button')
    await b.escribir('[type=search]', 'UIF-050')
    await b.esperar("document.querySelector('#page .empty')?.textContent.includes('No se encontraron')")
    await b.boton('Nuevo producto')
    for campo, valor in [('sku', 'UIF-050'), ('nombre', 'Carpeta de verificación'), ('categoria', 'Archivo')]:
        await b.escribir('#modal [name=' + campo + ']', valor)
    await b.guardar()
    await b.esperar("document.querySelector('#toast')?.textContent.includes('Producto creado') && !document.querySelector('dialog').open")
    await b.esperar("document.querySelector('tbody .mono')?.textContent === 'UIF-050'")
    for consulta in ['uif-050', 'carpeta de verificacion']:
        await b.buscar(consulta, 'UIF-050')
        fila = (await b.filas())[0]
        exigir(fila[0].startswith('Carpeta de verificación') and fila[3] == '0', str(fila))
    await b.foto('auto_01_busqueda')
    registrar('AUTO_01', 'Nombre vacío: validación nativa valueMissing, foco en nombre, 0 coincidencias tras cancelar. '
              'Alta de UIF-050 correcta. Búsqueda por «uif-050» y por «carpeta de verificacion»: '
              'una ficha «Carpeta de verificación», saldo 0.')


async def auto_02(b, registrar):
    # Usa una referencia de la base demo y es independiente del alta de AUTO_01.
    await b.ir('catalogo', 'Catálogo de productos')
    await b.buscar('PAP-002', 'PAP-002')
    await b.clic('tbody .icon-btn')
    valores = "Array.from(['plazo_dias','seguridad_dias'],k=>document.querySelector('#modal [name='+k+']').value)"
    exigir(await b.js(valores) == ['3','2'], 'La línea base de PAP-002 debe ser plazo 3 y seguridad 2.')
    await b.escribir('#modal [name=plazo_dias]', '8')
    await b.escribir('#modal [name=seguridad_dias]', '4')
    await b.guardar()
    await b.esperar("document.querySelector('#toast')?.textContent.includes('Cambios guardados') && !document.querySelector('dialog').open")
    await b.cdp('Page.reload', ignoreCache=True)
    await b.esperar("document.querySelector('tbody .icon-btn') && document.querySelector('[type=search]')?.value === ''")
    await b.buscar('PAP-002', 'PAP-002')
    await b.clic('tbody .icon-btn')
    resultado = await b.js(valores)
    exigir(resultado == ['8','4'], f'Valores después de recargar: {resultado}')
    exigir(await b.js("document.querySelector('#modal [name=sku]').value === 'PAP-002'"), 'Cambió el SKU')
    await b.foto('auto_02_persistencia')
    registrar('AUTO_02', 'Edición de PAP-002 (Cartulina blanca): plazo 3 → 8 y seguridad 2 → 4. '
              'Tras recarga sin caché y nueva búsqueda, la ficha muestra plazo 8, seguridad 4 y el mismo SKU.')


@contextmanager
def chrome(ejecutable, temporal):
    perfil = temporal / 'perfil'
    comando = [ejecutable, '--headless=new', '--disable-gpu', '--disable-dev-shm-usage',
               '--disable-background-networking', '--disable-sync', '--disable-extensions',
               '--no-first-run', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
               '--user-data-dir=' + str(perfil), 'about:blank']
    proceso = subprocess.Popen(comando, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        puerto = perfil / 'DevToolsActivePort'
        fin = time.monotonic() + 15
        while time.monotonic() < fin and not puerto.exists() and proceso.poll() is None:
            time.sleep(.05)
        if not puerto.exists():
            raise RuntimeError('No arrancó Chrome. Ejecútalo desde una sesión normal de usuario con sandbox del navegador disponible.')
        direccion = 'http://127.0.0.1:' + puerto.read_text().splitlines()[0] + '/json/list'
        with urlopen(direccion, timeout=5) as respuesta:
            pestañas = json.load(respuesta)
        yield next(p['webSocketDebuggerUrl'] for p in pestañas if p['type'] == 'page')
    finally:
        if proceso.poll() is None:
            proceso.terminate()
            try:
                proceso.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proceso.kill()
                proceso.wait()


async def pruebas(ws_url, url, descargas, capturas, registrar, navegador):
    async with navegador.connect(ws_url, max_size=12 * 1024 * 1024) as socket:
        b = Navegador(socket, capturas)
        await b.cdp('Runtime.enable')
        await b.cdp('Page.enable')
        version = (await b.cdp('Browser.getVersion'))['product']
        registrar('Navegador', version, estado='')
        await b.cdp('Emulation.setDeviceMetricsOverride', width=1440, height=900, deviceScaleFactor=1, mobile=False)
        await b.cdp('Browser.setDownloadBehavior', behavior='allow', downloadPath=str(descargas))
        await b.cdp('Page.navigate', url=url)
        await aceptacion(b, descargas, registrar)
        await auto_01(b, registrar)
        await auto_02(b, registrar)
        exigir(not b.errores, f'Excepciones de JavaScript: {b.errores}')


def main():
    parser = argparse.ArgumentParser(description='Umbral · pruebas automatizadas en navegador local.')
    parser.add_argument('--chrome', help='Ruta a Chrome/Chromium cuando no está en PATH.')
    parser.add_argument('--capturas', type=Path, help='Directorio para siete capturas PNG.')
    parser.add_argument('--evidencia', type=Path, help='Archivo de texto para guardar el resultado.')
    args = parser.parse_args()
    log = []
    def registrar(caso, detalle, estado='APROBADA'):
        linea = ' | '.join(s for s in (caso, estado, detalle) if s)
        print(linea, flush=True)
        log.append(linea)
    codigo = 0
    try:
        import websockets
        ejecutable = args.chrome or next((shutil.which(x) for x in ('google-chrome','chromium','chrome') if shutil.which(x)), None)
        if not ejecutable:
            raise RuntimeError('Indica la ruta al navegador con --chrome.')
        if args.capturas:
            args.capturas.mkdir(parents=True,exist_ok=True)
        registrar('Inicio', datetime.now().astimezone().isoformat(timespec='seconds'), estado='')
        registrar('Entorno', f'{platform.system()} {platform.machine()}, Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}, websockets {websockets.__version__}. Base y perfil temporales.', estado='')
        with tempfile.TemporaryDirectory(prefix='umbral-ui-') as carpeta:
            temporal = Path(carpeta)
            descargas = temporal / 'descargas'
            descargas.mkdir()
            bd = temporal / 'demo.sqlite3'
            iniciar(bd)
            with Servidor(0,bd) as servidor:
                host, puerto = servidor.socket.getsockname()[:2]
                exigir(host == '127.0.0.1', f'Escucha inesperada: {host}')
                registrar('CONTROL_LOCAL', 'Dirección real de escucha del servidor: ' + host + ' (interfaz de bucle local).')
                hilo = threading.Thread(target=servidor.serve_forever,daemon=True)
                hilo.start()
                try:
                    with chrome(ejecutable,temporal) as ws_url:
                        asyncio.run(pruebas(ws_url,f'http://{host}:{puerto}/',descargas,args.capturas,registrar,websockets))
                finally:
                    servidor.shutdown()
                    hilo.join(timeout=5)
        registrar('Resultado', '2 automatizadas, 5 de aceptación y 1 control local completados.', estado='')
    except Exception as exc:
        registrar('Resultado', f'{type(exc).__name__}: {exc}', estado='FALLÓ')
        codigo = 1
    finally:
        if args.evidencia:
            args.evidencia.parent.mkdir(parents=True,exist_ok=True)
            args.evidencia.write_text('\n'.join(log) + '\n',encoding='utf-8')
    return codigo


if __name__ == '__main__':
    raise SystemExit(main())
