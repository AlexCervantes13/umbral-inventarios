"""Guion CAR_01 y EST_01. Ejecutar desde Sistema con python3 -B prueba_carga.py."""
import csv
import io
import math
import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import fmean

from inventario import conexion, exportar, iniciar, movimientos, registrar_movimiento

PRODUCTOS, POR_PRODUCTO = 20, 500
REPETICIONES, TRABAJADORES, OLEADAS = 10, 8, 25
CAMPOS = ['Folio', 'Fecha', 'SKU', 'Producto', 'Unidad', 'Tipo', 'Cantidad', 'Nota']


def exigir(condicion, mensaje):
    if not condicion:
        raise ValueError(mensaje)


def crear_base(ruta):
    iniciar(ruta, demo=False)
    inicio = date.today() - timedelta(days=28)
    esperados = {}
    with conexion(ruta, escritura=True) as con:
        for pid in range(1, PRODUCTOS + 1):
            sku, nombre = f'CAR-{pid:02d}', f'Artículo sintético {pid:02d}'
            con.execute('INSERT INTO producto VALUES(?,?,?,?,?,?,?,?)',
                        (pid, sku, nombre, 'Pruebas', 'pieza', 3, 2, inicio.isoformat()))
            eventos, esperado = [], []
            for i in range(POR_PRODUCTO):
                folio = (pid - 1) * POR_PRODUCTO + i + 1
                tipo, cantidad = ('entrada', 4) if i % 2 == 0 else ('salida', 2)
                dia = inicio + timedelta(days=i // 20)
                fecha = f'{dia.isoformat()}T09:{i % 20:02d}:00'
                nota = f'Línea {i+1}, lote de carga'
                eventos.append((folio, pid, tipo, cantidad, nota, fecha, f'inicial-{folio}'))
                esperado.append([str(folio), fecha, sku, nombre, 'pieza', tipo, str(cantidad), nota])
            con.executemany('INSERT INTO movimiento VALUES(?,?,?,?,?,?,?)', eventos)
            esperados[pid] = list(reversed(esperado))
    return esperados


@dataclass
class Medicion:
    clase: str
    segundos: float
    error: str = ''
    folio: int = 0


def medir(clase, trabajo, verificar):
    inicio = time.perf_counter()
    try:
        resultado = trabajo()
        lapso = time.perf_counter() - inicio
    except Exception as exc:
        return Medicion(clase, time.perf_counter()-inicio, f'{type(exc).__name__}: {exc}')
    try:
        folio = verificar(resultado)
    except Exception as exc:
        return Medicion(clase, lapso, f'{type(exc).__name__}: {exc}')
    return Medicion(clase, lapso, folio=folio or 0)


def resumen(etiqueta, mediciones):
    lapsos = sorted(m.segundos for m in mediciones)
    correctas = sum(not m.error for m in mediciones)
    media, p95 = fmean(lapsos), lapsos[math.ceil(.95*len(lapsos))-1]
    print(f'{etiqueta} | operaciones={len(lapsos)} correctas={correctas} éxito={correctas/len(lapsos):.2%} '
          f'media={media:.4f} s p95={p95:.4f} s máx={max(lapsos):.4f} s')
    for error, veces in Counter(m.error for m in mediciones if m.error).items():
        print(f'  {veces} × {error}')
    return correctas/len(lapsos), media


def probar_carga(ruta, esperados):
    todos = set(range(1, PRODUCTOS*POR_PRODUCTO+1))
    lecturas, exportaciones = [], []
    def comprobar_lista(filas):
        exigir(len(filas) == len(todos) and {f['id'] for f in filas} == todos, 'Faltan o se repiten folios.')
        exigir(sum(f['cantidad'] for f in filas if f['tipo'] == 'entrada') == 20_000, 'Total de entradas inicial inválido.')
        exigir(sum(f['cantidad'] for f in filas if f['tipo'] == 'salida') == 10_000, 'Total de salidas inicial inválido.')

    for i in range(REPETICIONES):
        lecturas.append(medir('bitácora completa', lambda: movimientos(ruta, {}), comprobar_lista))
        pid = 2*i+1
        def comprobar_csv(contenido):
            exigir(contenido.startswith(b'\xef\xbb\xbf'), 'CSV sin marca UTF-8.')
            tabla = list(csv.reader(io.StringIO(contenido.decode('utf-8-sig'))))
            exigir(tabla[0] == CAMPOS and tabla[1:] == esperados[pid],
                   f'CSV del SKU {pid} difiere en encabezado, filas, campo u orden.')
        exportaciones.append(medir('exportación', lambda: exportar(movimientos(ruta, {'producto_id': str(pid)})), comprobar_csv))
    e1, m1 = resumen('CAR_01 / bitácora completa de 10 000 filas', lecturas)
    e2, m2 = resumen('CAR_01 / consulta y exportación de 500 filas', exportaciones)
    print('Controles CAR_01: 10 000 folios únicos, cantidades totales por sentido, encabezado CSV, '
          '500 filas × 8 campos exactos en orden, acentos, comas y UTF-8.')
    return e1 == e2 == 1 and max(m1, m2) < 4


def probar_estres(ruta):
    cerrojo = threading.Lock()
    activos = pico = 0
    def ejecutar(tarea):
        nonlocal activos, pico
        grupo, lugar = tarea
        pid = grupo % PRODUCTOS + 1
        with cerrojo:
            activos += 1
            pico = max(activos, pico)
        try:
            if lugar in (0, 2, 4):
                tipo = 'entrada' if lugar == 2 else 'salida'
                def validar_lectura(filas):
                    exigir(250 <= len(filas) <= 255, 'Cardinalidad de consulta fuera del intervalo posible.')
                    exigir(len({f['id'] for f in filas}) == len(filas), 'Folio duplicado en el resultado.')
                    exigir(all(f['producto_id'] == pid and f['tipo'] == tipo for f in filas), 'Filtro inconsistente.')
                return medir('consulta', lambda: movimientos(ruta, {'producto_id': str(pid), 'tipo': tipo}), validar_lectura)
            tipo, cantidad = ('entrada', 2) if lugar == 1 else ('salida', 1)
            datos = dict(producto_id=pid, tipo=tipo, cantidad=cantidad, clave=f'estres-{grupo}-{lugar}', nota='Lote mixto')
            def validar_alta(res):
                exigir(res['id'] > PRODUCTOS*POR_PRODUCTO and res['repetido'] is False, 'Respuesta de alta inconsistente.')
                return res['id']
            return medir(tipo, lambda: registrar_movimiento(ruta, datos), validar_alta)
        finally:
            with cerrojo:
                activos -= 1

    mediciones = []
    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=TRABAJADORES) as pool:
        for oleada in range(OLEADAS):
            tareas = [(4*oleada+grupo, lugar) for grupo in range(4) for lugar in range(5)]
            mediciones.extend(pool.map(ejecutar, tareas))
    total = time.perf_counter()-inicio
    escritura = [m for m in mediciones if m.clase != 'consulta']
    consulta = [m for m in mediciones if m.clase == 'consulta']
    resumen('EST_01 / consultas filtradas', consulta)
    resumen('EST_01 / altas de movimiento', escritura)
    fraccion, media = resumen('EST_01 / lote completo', mediciones)
    print(f'EST_01 / tiempo total={total:.4f} s; rendimiento={len(mediciones)/total:.2f} operaciones/s; '
          f'máximo observado de tareas activas={pico} (incluye esperas y validación de resultados).')
    folios = [m.folio for m in escritura if not m.error]
    with conexion(ruta) as con:
        filas = con.execute('SELECT id,producto_id,tipo,cantidad,clave FROM movimiento WHERE id>?', (10_000,)).fetchall()
        saldos = dict(con.execute("""SELECT producto_id,SUM(CASE tipo WHEN 'entrada' THEN cantidad ELSE -cantidad END)
                                     FROM movimiento GROUP BY producto_id"""))
        totales = tuple(con.execute('SELECT COUNT(*),COUNT(DISTINCT id) FROM movimiento').fetchone())
        integridad = con.execute('PRAGMA integrity_check').fetchone()[0]
    recibidos = {r['clave']: (r['producto_id'], r['tipo'], r['cantidad']) for r in filas}
    esperados = {f'estres-{g}-{l}': (g % PRODUCTOS+1, tipo, n) for g in range(100)
                 for l, tipo, n in [(1, 'entrada', 2), (3, 'salida', 1)]}
    mismos_folios = len(folios) == len(set(folios)) and set(folios) == {r['id'] for r in filas}
    saldos_ok = saldos == dict.fromkeys(range(1, PRODUCTOS+1),505)
    print(f'EST_01 / folios recibidos={len(folios)}; distintos={len(set(folios))}; filas persistidas en el lote={len(filas)}; '
          f'folios de toda la bitácora={totales[0]} (distintos={totales[1]}).')
    print(f'EST_01 / altas con clave, producto, sentido y cantidad esperados: {recibidos == esperados}; '
          f'folios persistidos y devueltos coincidentes: {mismos_folios}.')
    print(f'EST_01 / saldo inicial=10 000 piezas; objetivo=10 100; observado={sum(saldos.values())}; '
          f'20 SKU con 505 piezas cada uno: {saldos_ok}; PRAGMA integrity_check={integridad}.')
    return (fraccion >= .95 and media < 4 and recibidos == esperados and mismos_folios and saldos_ok
            and totales == (10_200,10_200) and integridad == 'ok')


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    print('UMBRAL | EVIDENCIA DE RENDIMIENTO CAR_01 Y EST_01')
    print('Fecha local:', datetime.now().astimezone().isoformat(timespec='seconds'))
    print(f'Plataforma: {platform.system()} {platform.release()} {platform.machine()}, Python {platform.python_version()}, '
          f'SQLite {sqlite3.sqlite_version}, CPU lógicas detectadas={os.cpu_count()}.')
    print('Comando desde Sistema: python3 -B prueba_carga.py (Windows: py -3 -B prueba_carga.py).')
    print('Capa: funciones de servicio y SQLite local. Una conexión por operación. Sin HTTP ni navegador.')
    print('Base temporal creada para esta corrida; 20 productos × 500 movimientos, 250 entradas de 4 y 250 salidas de 2 por SKU.')
    print('CAR_01: 10 repeticiones secuenciales por operación. Lectura de 10 000 folios; CSV filtrado de 500 filas. '
          'Aceptación: integridad y éxito del 100 %, media <4 s en ambas operaciones.')
    print('EST_01: 25 oleadas de 20 tareas; máximo 8 trabajadores; 300 consultas, 100 entradas de 2 y 100 salidas de 1. '
          'Aceptación: éxito ≥95 %, media <4 s e integridad completa de las 200 escrituras y de los saldos.')
    print('Latencias con perf_counter desde que un trabajador comienza el servicio; incluyen espera de SQLite y excluyen '
          'cola del ejecutor y cotejo posterior. p95 usa rango superior ceil(0.95 × n); los errores se incluyen en la latencia.')
    print('Las 500 operaciones son acumuladas. El pico de tareas activas describe el solapamiento en un proceso, '
          'sin representar 500 usuarios simultáneos.')
    with tempfile.TemporaryDirectory(prefix='umbral-carga-') as carpeta:
        ruta = Path(carpeta)/'temporal.sqlite3'
        esperado = crear_base(ruta)
        with conexion(ruta) as con:
            modo = con.execute('PRAGMA journal_mode').fetchone()[0]
            sincronizacion = con.execute('PRAGMA synchronous').fetchone()[0]
        print(f'Configuración SQLite: journal_mode={modo}, synchronous={sincronizacion}; espera de bloqueo del servicio=10 s.')
        carga_ok = probar_carga(ruta, esperado)
        estres_ok = probar_estres(ruta)
    print('CAR_01:', 'CUMPLE' if carga_ok else 'NO CUMPLE')
    print('EST_01:', 'CUMPLE' if estres_ok else 'NO CUMPLE')
    return 0 if carga_ok and estres_ok else 1


if __name__ == '__main__':
    sys.exit(main())
