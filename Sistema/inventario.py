"""Persistencia, validación y consultas del inventario Umbral."""

import csv
import io
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from pronostico import VENTANA, analizar

ESQUEMA = (
    """CREATE TABLE IF NOT EXISTS producto (
        id INTEGER PRIMARY KEY,
        sku TEXT NOT NULL UNIQUE COLLATE NOCASE,
        nombre TEXT NOT NULL, categoria TEXT NOT NULL, unidad TEXT NOT NULL,
        plazo_dias INTEGER NOT NULL CHECK(plazo_dias BETWEEN 1 AND 180),
        seguridad_dias INTEGER NOT NULL CHECK(seguridad_dias BETWEEN 0 AND 90),
        fecha_alta TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS movimiento (
        id INTEGER PRIMARY KEY,
        producto_id INTEGER NOT NULL REFERENCES producto(id),
        tipo TEXT NOT NULL CHECK(tipo IN ('entrada', 'salida')),
        cantidad INTEGER NOT NULL CHECK(cantidad BETWEEN 1 AND 1000000),
        nota TEXT NOT NULL,
        fecha TEXT NOT NULL,
        clave TEXT NOT NULL UNIQUE)""",
    """CREATE INDEX IF NOT EXISTS movimiento_producto_fecha
       ON movimiento(producto_id, fecha)""",
    """CREATE INDEX IF NOT EXISTS movimiento_fecha ON movimiento(fecha)""",
)

SALDO = "COALESCE(SUM(CASE tipo WHEN 'entrada' THEN cantidad ELSE -cantidad END), 0)"
PROYECCION_MOV = """SELECT m.id,m.producto_id,p.sku,p.nombre,p.unidad,m.tipo,m.cantidad,
                            m.nota,m.fecha,m.clave
                     FROM movimiento AS m JOIN producto AS p ON p.id=m.producto_id"""
ORDEN_MOV = " ORDER BY m.fecha DESC, m.id DESC"


class ErrorInventario(Exception):
    def __init__(self, mensaje, estado=400):
        super().__init__(mensaje)
        self.estado = estado


def texto(valor, nombre, limite, *, permite_vacio=False):
    if not isinstance(valor, str):
        raise ErrorInventario(f'{nombre} debe ser texto.')
    resultado = valor.strip()
    if not permite_vacio and not resultado:
        raise ErrorInventario(f'Completa el campo {nombre}.')
    if len(resultado) > limite or any(ord(c) < 32 for c in resultado):
        raise ErrorInventario(f'{nombre} admite hasta {limite} caracteres de una línea.')
    return resultado


def entero(valor, nombre, minimo, maximo):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise ErrorInventario(f'{nombre} debe ser un entero entre {minimo} y {maximo}.')
    return valor


def campos(datos, permitidos):
    if not isinstance(datos, dict):
        raise ErrorInventario('Se esperaba un objeto de datos.')
    if datos.keys() - set(permitidos):
        raise ErrorInventario('La solicitud contiene campos desconocidos.')


def valores_producto(datos):
    campos(datos, ('sku', 'nombre', 'categoria', 'unidad', 'plazo_dias', 'seguridad_dias'))
    sku = texto(datos.get('sku'), 'SKU', 32).upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9._-]{0,31}', sku):
        raise ErrorInventario('El SKU admite letras A–Z, números, puntos, guiones y guion bajo.')
    return (
        sku, texto(datos.get('nombre'), 'nombre', 100),
        texto(datos.get('categoria'), 'categoría', 60), texto(datos.get('unidad'), 'unidad', 20),
        entero(datos.get('plazo_dias'), 'El plazo', 1, 180),
        entero(datos.get('seguridad_dias'), 'La seguridad', 0, 90),
    )


def iniciar(ruta, demo=True):
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    with conexion(ruta, escritura=True) as con:
        nueva = not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='producto'").fetchone()
        for sentencia in ESQUEMA:
            con.execute(sentencia)
        if nueva and demo:
            sembrar(con, date.today())


@contextmanager
def conexion(ruta, escritura=False):
    con = sqlite3.connect(ruta, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('BEGIN IMMEDIATE' if escritura else 'BEGIN')
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def guardar_producto(ruta, datos, producto_id=None):
    valores = valores_producto(datos)
    with conexion(ruta, escritura=True) as con:
        if producto_id is None:
            try:
                cursor = con.execute(
                    """INSERT INTO producto(sku,nombre,categoria,unidad,plazo_dias,seguridad_dias,fecha_alta)
                       VALUES(?,?,?,?,?,?,?)""", (*valores, date.today().isoformat()))
            except sqlite3.IntegrityError as exc:
                raise ErrorInventario('Ese SKU ya está registrado.', 409) from exc
            return {'id': cursor.lastrowid}
        previo = con.execute('SELECT sku,unidad FROM producto WHERE id=?', (producto_id,)).fetchone()
        if previo is None:
            raise ErrorInventario('El producto no existe.', 404)
        if previo['sku'] != valores[0]:
            raise ErrorInventario('El SKU de un producto registrado es permanente.', 409)
        if previo['unidad'] != valores[3] and con.execute(
                'SELECT 1 FROM movimiento WHERE producto_id=? LIMIT 1', (producto_id,)).fetchone():
            raise ErrorInventario('La unidad se conserva para interpretar el historial existente.', 409)
        con.execute("""UPDATE producto SET nombre=?,categoria=?,unidad=?,plazo_dias=?,seguridad_dias=?
                       WHERE id=?""", (*valores[1:], producto_id))
        return {'id': producto_id}


def registrar_movimiento(ruta, datos):
    campos(datos, ('producto_id', 'tipo', 'cantidad', 'nota', 'clave'))
    producto_id = entero(datos.get('producto_id'), 'ID de producto', 1, 2**63 - 1)
    tipo = datos.get('tipo')
    if tipo not in ('entrada', 'salida'):
        raise ErrorInventario('Selecciona entrada o salida.')
    cantidad = entero(datos.get('cantidad'), 'La cantidad', 1, 1_000_000)
    nota = texto(datos.get('nota', ''), 'nota', 240, permite_vacio=True)
    clave = texto(datos.get('clave'), 'clave de operación', 128)
    # El bloqueo de escritura comienza antes de leer clave y saldo.
    with conexion(ruta, escritura=True) as con:
        previo = con.execute('SELECT * FROM movimiento WHERE clave=?', (clave,)).fetchone()
        if previo is not None:
            contenido = tuple(previo[k] for k in ('producto_id', 'tipo', 'cantidad', 'nota'))
            if contenido != (producto_id, tipo, cantidad, nota):
                raise ErrorInventario('La clave ya pertenece a otra operación.', 409)
            return {'id': previo['id'], 'repetido': True}
        if not con.execute('SELECT 1 FROM producto WHERE id=?', (producto_id,)).fetchone():
            raise ErrorInventario('El producto no existe.', 404)
        if tipo == 'salida':
            saldo = con.execute(f'SELECT {SALDO} FROM movimiento WHERE producto_id=?', (producto_id,)).fetchone()[0]
            if cantidad > saldo:
                raise ErrorInventario(f'Existencias insuficientes. Hay {saldo} unidades disponibles.', 409)
        cursor = con.execute(
            'INSERT INTO movimiento(producto_id,tipo,cantidad,nota,fecha,clave) VALUES(?,?,?,?,?,?)',
            (producto_id, tipo, cantidad, nota, datetime.now().isoformat(timespec='seconds'), clave))
        return {'id': cursor.lastrowid, 'repetido': False}


def estado(ruta, hoy=None):
    hoy = hoy or date.today()
    inicio = (hoy - timedelta(days=VENTANA)).isoformat()
    resumen = defaultdict(dict)
    with conexion(ruta) as con:
        salidas = con.execute(
            """SELECT producto_id,substr(fecha,1,10) AS dia,SUM(cantidad) AS total
               FROM movimiento WHERE tipo='salida' AND fecha>=? AND fecha<?
               GROUP BY producto_id,dia""", (inicio, hoy.isoformat()))
        for fila in salidas:
            resumen[fila['producto_id']][fila['dia']] = fila['total']
        productos = []
        for fila in con.execute(f"""SELECT p.*, {SALDO} AS existencias FROM producto p
                                   LEFT JOIN movimiento m ON p.id=m.producto_id
                                   GROUP BY p.id ORDER BY p.sku"""):
            producto = dict(fila)
            producto['analisis'] = analizar(producto['fecha_alta'], hoy, resumen[producto['id']],
                                            producto['existencias'], producto['plazo_dias'], producto['seguridad_dias'])
            productos.append(producto)
        recientes = [dict(r) for r in con.execute(PROYECCION_MOV + ORDEN_MOV + ' LIMIT 100')]
    return {'fecha': hoy.isoformat(), 'productos': productos, 'movimientos': recientes}


def fecha_filtro(valor):
    try:
        fecha = date.fromisoformat(valor)
        if fecha.isoformat() != valor:
            raise ValueError
        return fecha
    except (ValueError, TypeError):
        raise ErrorInventario('La fecha debe tener el formato AAAA-MM-DD.') from None


def movimientos(ruta, filtros):
    campos(filtros, ('producto_id', 'tipo', 'desde', 'hasta'))
    condiciones, parametros = [], []
    if filtros.get('producto_id'):
        valor = str(filtros['producto_id'])
        if not re.fullmatch(r'[1-9][0-9]{0,18}', valor) or int(valor) > 2**63 - 1:
            raise ErrorInventario('ID de producto inválido.')
        condiciones.append('m.producto_id=?')
        parametros.append(int(valor))
    if filtros.get('tipo'):
        if filtros['tipo'] not in ('entrada', 'salida'):
            raise ErrorInventario('Tipo de movimiento inválido.')
        condiciones.append('m.tipo=?')
        parametros.append(filtros['tipo'])
    desde = fecha_filtro(filtros['desde']) if filtros.get('desde') else None
    hasta = fecha_filtro(filtros['hasta']) if filtros.get('hasta') else None
    if desde and hasta and desde > hasta:
        raise ErrorInventario('La fecha inicial debe ser anterior o igual a la final.')
    if desde:
        condiciones.append('m.fecha>=?')
        parametros.append(desde.isoformat())
    if hasta:
        condiciones.append('m.fecha<=?')
        parametros.append(hasta.isoformat() + 'T23:59:59')
    where = ' WHERE ' + ' AND '.join(condiciones) if condiciones else ''
    with conexion(ruta) as con:
        return [dict(r) for r in con.execute(PROYECCION_MOV + where + ORDEN_MOV, parametros)]


def exportar(filas):
    salida = io.StringIO(newline='')
    escritor = csv.writer(salida)
    escritor.writerow(['Folio', 'Fecha', 'SKU', 'Producto', 'Unidad', 'Tipo', 'Cantidad', 'Nota'])
    for fila in filas:
        datos = [fila[k] for k in ('id', 'fecha', 'sku', 'nombre', 'unidad', 'tipo', 'cantidad', 'nota')]
        # Evita que una hoja de cálculo evalúe contenido libre como fórmula.
        escritor.writerow(["'" + x if isinstance(x, str) and x.startswith(('=', '+', '-', '@')) else x for x in datos])
    return salida.getvalue().encode('utf-8-sig')


def sembrar(con, hoy):
    """Juego sintético. Apertura suficiente para toda la demanda histórica."""
    # SKU, nombre, categoría, unidad, plazo, seguridad, saldo final, 28 días de demanda.
    semanal = lambda patron: list(patron) * 4
    catalogo = [
        ('PAP-001', 'Resma de papel carta', 'Papel', 'resma', 4, 2, 12, [4]*28),
        ('PAP-002', 'Cartulina blanca', 'Papel', 'pliego', 3, 2, 84, semanal([3,5,2,4,6,1,0])),
        ('PAP-003', 'Cuaderno profesional', 'Papel', 'pieza', 5, 2, 15, [1]*16 + [3]*7 + [7]*5),
        ('ESC-001', 'Bolígrafo azul', 'Escritura', 'pieza', 4, 3, 103, semanal([7,8,6,9,7,4,3])),
        ('ESC-002', 'Lápiz de grafito HB', 'Escritura', 'pieza', 3, 2, 67, semanal([4,5,6,4,5,3,2])),
        ('ESC-003', 'Marcador permanente', 'Escritura', 'pieza', 4, 1, 0, semanal([1,2,0,2,1,1,0])),
        ('ARC-001', 'Carpeta de argollas', 'Archivo', 'pieza', 5, 2, 28, semanal([1,1,2,1,2,0,0])),
        ('ARC-002', 'Sobre manila oficio', 'Archivo', 'pieza', 3, 1, 58, semanal([2,4,3,2,3,1,0])),
        ('ADH-001', 'Cinta transparente', 'Adhesivos', 'rollo', 4, 2, 8, semanal([2,2,1,2,3,2,1])),
        ('ADH-002', 'Pegamento en barra', 'Adhesivos', 'pieza', 3, 2, 42, semanal([2,1,3,2,1,2,0])),
        ('ACC-001', 'Tijera escolar', 'Accesorios', 'pieza', 5, 2, 18, semanal([0,1,0,2,0,1,0])),
        ('ACC-002', 'Goma de borrar', 'Accesorios', 'pieza', 2, 1, 92, semanal([3,4,3,2,4,2,1])),
    ]
    apertura = hoy - timedelta(days=VENTANA)
    for sku, nombre, categoria, unidad, plazo, seguridad, final, serie in catalogo:
        cursor = con.execute(
            """INSERT INTO producto(sku,nombre,categoria,unidad,plazo_dias,seguridad_dias,fecha_alta)
               VALUES(?,?,?,?,?,?,?)""", (sku, nombre, categoria, unidad, plazo, seguridad, apertura.isoformat()))
        producto_id = cursor.lastrowid
        eventos = [(producto_id, 'entrada', sum(serie) + final, 'Inventario inicial de demostración',
                    apertura.isoformat() + 'T08:00:00', 'demo-' + sku + '-apertura')]
        for i, unidades in enumerate(serie):
            if unidades:
                dia = (apertura + timedelta(days=i)).isoformat()
                eventos.append((producto_id, 'salida', unidades, 'Consumo de demostración',
                                f'{dia}T12:{producto_id:02d}:00', f'demo-{sku}-{dia}'))
        con.executemany('INSERT INTO movimiento(producto_id,tipo,cantidad,nota,fecha,clave) VALUES(?,?,?,?,?,?)', eventos)
