"""Pruebas de aceptación técnica (ejecutar en Sistema: python3 -m unittest -v)."""

import csv
import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Servidor
from inventario import ErrorInventario, conexion, estado, exportar, guardar_producto, iniciar, movimientos, registrar_movimiento
from pronostico import analizar


def alta(sku='PAP-001'):
    return dict(sku=sku, nombre='Resma de papel carta', categoria='Papel', unidad='resma', plazo_dias=4, seguridad_dias=2)


def operacion(pid, tipo, cantidad, clave, nota=''):
    return dict(producto_id=pid, tipo=tipo, cantidad=cantidad, nota=nota, clave=clave)


class PruebasInventario(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.bd = Path(temporal.name) / 'inventario.sqlite3'
        iniciar(self.bd, demo=False)
        self.pid = guardar_producto(self.bd, alta())['id']

    def registrar(self, tipo, cantidad, clave, nota=''):
        return registrar_movimiento(self.bd, operacion(self.pid, tipo, cantidad, clave, nota))

    def saldo(self):
        return estado(self.bd)['productos'][0]['existencias']

    def test_CP_01_alta_y_persistencia(self):
        """Un catálogo nuevo inicia en cero y sobrevive a la reapertura."""
        self.assertEqual(self.saldo(), 0)
        self.registrar('entrada', 10, 'entrada')
        iniciar(self.bd)  # Abrir en modo normal conserva una base que inició vacía.
        productos = estado(self.bd)['productos']
        self.assertEqual([(p['sku'], p['existencias']) for p in productos], [('PAP-001', 10)])

    def test_CP_02_unicidad_sku(self):
        """El SKU es único al normalizar espacios y mayúsculas."""
        with self.assertRaises(ErrorInventario) as error:
            guardar_producto(self.bd, alta(' pap-001 '))
        self.assertEqual(error.exception.estado, 409)
        self.assertEqual(len(estado(self.bd)['productos']), 1)

    def test_CP_03_edicion_trazable(self):
        """Admite nuevos plazos y preserva identidad y unidad histórica."""
        self.registrar('entrada', 1, 'apertura')
        ajustes = dict(alta(), plazo_dias=8, seguridad_dias=3)
        guardar_producto(self.bd, ajustes, self.pid)
        producto = estado(self.bd)['productos'][0]
        self.assertEqual((producto['plazo_dias'], producto['seguridad_dias']), (8, 3))
        for cambio in ({'sku': 'OTRO'}, {'unidad': 'caja'}):
            with self.subTest(cambio=cambio), self.assertRaises(ErrorInventario) as error:
                guardar_producto(self.bd, dict(ajustes, **cambio), self.pid)
            self.assertEqual(error.exception.estado, 409)

    def test_CP_04_entradas_salidas_folios(self):
        """Una entrada de 10 y una salida de 3 dejan 7 y dos folios."""
        entrada = self.registrar('entrada', 10, 'E')
        salida = self.registrar('salida', 3, 'S')
        self.assertEqual(self.saldo(), 7)
        self.assertNotEqual(entrada['id'], salida['id'])
        self.assertEqual([r['id'] for r in movimientos(self.bd, {})], [salida['id'], entrada['id']])

    def test_CP_05_stock_insuficiente(self):
        """Se revierte una salida de 6 cuando quedan 5."""
        self.registrar('entrada', 5, 'E')
        with self.assertRaises(ErrorInventario) as error:
            self.registrar('salida', 6, 'S')
        self.assertEqual(error.exception.estado, 409)
        self.assertEqual(self.saldo(), 5)
        self.assertEqual(len(movimientos(self.bd, {})), 1)

    def test_CP_06_reintento_idempotente(self):
        """Repetir una operación idéntica conserva el folio original."""
        primero = self.registrar('entrada', 5, 'intento-001')
        repetido = self.registrar('entrada', 5, 'intento-001')
        self.assertEqual(repetido, {'id': primero['id'], 'repetido': True})
        self.assertEqual(self.saldo(), 5)
        self.assertEqual(len(movimientos(self.bd, {})), 1)

    def test_CP_07_colision_de_clave(self):
        """Reutilizar una clave con datos distintos informa conflicto."""
        self.registrar('entrada', 5, 'clave')
        with self.assertRaises(ErrorInventario) as error:
            self.registrar('entrada', 7, 'clave')
        self.assertEqual(error.exception.estado, 409)
        self.assertEqual(self.saldo(), 5)

    def test_CP_08_datos_invalidos(self):
        """Rechaza cantidades inválidas, producto ausente y campos inesperados."""
        for cantidad in [False, 0, -1, 1.5, '2', 1_000_001]:
            with self.subTest(cantidad=cantidad), self.assertRaises(ErrorInventario):
                self.registrar('entrada', cantidad, 'prueba')
        with self.assertRaises(ErrorInventario) as error:
            registrar_movimiento(self.bd, operacion(999, 'entrada', 2, 'x'))
        self.assertEqual(error.exception.estado, 404)
        with self.assertRaises(ErrorInventario):
            registrar_movimiento(self.bd, dict(operacion(self.pid, 'entrada', 2, 'x'), fecha='2001-01-01'))
        self.assertEqual(len(movimientos(self.bd, {})), 0)

    def test_CP_09_salidas_concurrentes(self):
        """Dos retiros simultáneos de 4 sobre saldo 5 dejan una unidad."""
        self.registrar('entrada', 5, 'E')
        barrera = threading.Barrier(2)

        def retirar(clave):
            barrera.wait(timeout=5)
            try:
                self.registrar('salida', 4, clave)
                return 201
            except ErrorInventario as exc:
                return exc.estado

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = sorted(pool.map(retirar, ('retiro-A', 'retiro-B')))
        self.assertEqual(resultados, [201, 409])
        self.assertEqual((self.saldo(), len(movimientos(self.bd, {}))), (1, 2))

    def test_CP_10_serie_diaria_cerrada(self):
        """Agrega solo salidas de días cerrados e incluye días en cero."""
        hoy = date(2026, 11, 28)
        with conexion(self.bd, escritura=True) as con:
            con.execute("UPDATE producto SET fecha_alta='2026-10-01' WHERE id=?", (self.pid,))
            for tipo, cantidad, dia, clave in [('entrada', 100, '10-01', 'E'), ('salida', 15, '10-30', 'A'),
                                                ('salida', 6, '11-25', 'B'), ('salida', 2, '11-25', 'C'),
                                                ('salida', 5, '11-28', 'D')]:
                con.execute('INSERT INTO movimiento(producto_id,tipo,cantidad,nota,fecha,clave) VALUES(?,?,?,?,?,?)',
                            (self.pid, tipo, cantidad, '', f'2026-{dia}T09:00:00', clave))
        producto = estado(self.bd, hoy)['productos'][0]
        a = producto['analisis']
        self.assertEqual(producto['existencias'], 72)
        self.assertEqual((a['dias'], a['serie'][0]['fecha'], a['serie'][-1]['fecha']), (28, '2026-10-31', '2026-11-27'))
        self.assertEqual(sum(p['cantidad'] for p in a['serie']), 8)
        self.assertEqual(sum(p['cantidad'] == 0 for p in a['serie']), 27)

    def test_CP_11_inicio_sin_historial(self):
        """En el alta no hay pronóstico y en tres días usa promedio inicial."""
        hoy = date(2026, 11, 28)
        nuevo = analizar('2026-11-28', hoy, {}, 0, 4, 2)
        joven = analizar('2026-11-25', hoy, {'2026-11-26': 6}, 5, 4, 2)
        self.assertEqual((nuevo['dias'], nuevo['modelo'], nuevo['ritmo'], nuevo['sugerencia']), (0, 'Sin historial', 0, 0))
        self.assertEqual((joven['dias'], joven['modelo'], joven['ritmo'], joven['mae_media']), (3, 'Promedio inicial', 2, None))

    def test_CP_12_reposicion_y_empate(self):
        """Cuatro resmas diarias y saldo 12 producen umbral 24 y sugerencia 40."""
        demo = self.bd.parent / 'demo.sqlite3'
        iniciar(demo)
        p = next(p for p in estado(demo)['productos'] if p['sku'] == 'PAP-001')
        a = p['analisis']
        self.assertEqual((p['existencias'], a['dias'], a['ritmo'], a['mae_media'], a['mae_suavizado']), (12,28,4,0,0))
        self.assertEqual((a['modelo'], a['punto_reorden'], a['sugerencia'], a['estado']), ('Media móvil (7 días)',24,40,'reponer'))
        registrar_movimiento(demo, operacion(p['id'], 'entrada', 40, 'recepcion'))
        p = next(p for p in estado(demo)['productos'] if p['sku'] == 'PAP-001')
        self.assertEqual((p['existencias'], p['analisis']['sugerencia'], p['analisis']['estado']), (52,0,'estable'))

    def test_CP_13_seleccion_por_error(self):
        """Tras un salto de consumo gana el suavizado con menor MAE."""
        hoy = date(2026, 11, 28)
        serie = [1]*16 + [3]*7 + [7]*5
        salidas = {(hoy - timedelta(days=28-i)).isoformat(): cant for i, cant in enumerate(serie)}
        a = analizar('2026-10-31', hoy, salidas, 15, 5, 2)
        self.assertLess(a['mae_suavizado'], a['mae_media'])
        self.assertEqual(a['modelo'], 'Suavizado exponencial')
        self.assertAlmostEqual(a['ritmo'], 6.524507731873788)
        self.assertEqual((a['punto_reorden'], a['sugerencia']), (46,77))

    def test_CP_14_filtros_bitacora(self):
        """Combina SKU, tipo y fechas inclusivas y detecta intervalos invertidos."""
        demo = self.bd.parent / 'demo.sqlite3'
        iniciar(demo)
        ayer = (date.today() - timedelta(days=1)).isoformat()
        pid = next(p['id'] for p in estado(demo)['productos'] if p['sku'] == 'PAP-001')
        filas = movimientos(demo, dict(producto_id=str(pid), tipo='salida', desde=ayer, hasta=ayer))
        self.assertEqual([(r['sku'], r['tipo'], r['fecha'][:10], r['cantidad']) for r in filas], [('PAP-001','salida',ayer,4)])
        with self.assertRaises(ErrorInventario):
            movimientos(demo, {'desde': date.today().isoformat(), 'hasta': ayer})

    def test_CP_15_csv_legible(self):
        """El CSV conserva comas y acentos y trata una nota de fórmula como texto."""
        self.registrar('entrada', 5, 'c1', 'Recepción, lote A')
        self.registrar('entrada', 2, 'c2', '=suma')
        contenido = exportar(movimientos(self.bd, {'tipo':'entrada'}))
        self.assertTrue(contenido.startswith(b'\xef\xbb\xbf'))
        filas = list(csv.DictReader(io.StringIO(contenido.decode('utf-8-sig'))))
        self.assertEqual([(r['Cantidad'], r['Nota']) for r in filas], [('2', "'=suma"), ('5','Recepción, lote A')])

    def test_CP_16_servicio_http(self):
        """Prueba la API real, desde el alta hasta la descarga y un rechazo."""
        httpd = Servidor(0, self.bd)
        hilo = threading.Thread(target=httpd.serve_forever, daemon=True)
        hilo.start()
        def cerrar():
            httpd.shutdown()
            httpd.server_close()
            hilo.join(timeout=5)
        self.addCleanup(cerrar)
        base = f'http://127.0.0.1:{httpd.server_port}'

        def llamar(path, datos=None):
            req = Request(base + path, data=json.dumps(datos).encode() if datos is not None else None,
                          headers={'Content-Type': 'application/json'})
            with urlopen(req, timeout=5) as res:
                return res.status, res.read()

        codigo, datos = llamar('/api/productos', alta('PAP-002'))
        self.assertEqual(codigo, 201)
        pid = json.loads(datos)['id']
        entrada = operacion(pid, 'entrada', 9, 'http')
        self.assertEqual(llamar('/api/movimientos', entrada)[0], 201)
        self.assertTrue(json.loads(llamar('/api/movimientos', entrada)[1])['repetido'])
        catalogo = json.loads(llamar('/api/estado')[1])['productos']
        self.assertEqual(next(p['existencias'] for p in catalogo if p['id'] == pid), 9)
        ruta = f'producto_id={pid}&tipo=entrada'
        self.assertEqual(len(json.loads(llamar('/api/movimientos?' + ruta)[1])['movimientos']), 1)
        self.assertIn(b'PAP-002', llamar('/api/exportar.csv?' + ruta)[1])
        with self.assertRaises(HTTPError) as error:
            llamar('/api/movimientos', operacion(pid, 'salida', 10, 'http2'))
        with error.exception as respuesta:
            self.assertEqual(respuesta.code, 409)
            self.assertIn('insuficientes', json.loads(respuesta.read())['error'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
