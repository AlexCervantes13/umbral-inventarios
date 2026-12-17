"""Pruebas de rendimiento HTTP limitadas a una instancia temporal propia de Umbral."""
import asyncio
from collections import Counter
from datetime import date, datetime
import json
import math
from pathlib import Path
import platform
import sqlite3
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from app import Servidor, Solicitud
from inventario import iniciar


class SolicitudMedida(Solicitud):
    def log_message(self, format, *args):
        # El resumen conserva los códigos de respuesta y evita miles de líneas.
        pass


def preparar(bd):
    iniciar(bd, demo=False)
    hoy = date.today().isoformat()
    with sqlite3.connect(bd) as con:
        for i in range(1, 51):
            con.execute("INSERT INTO producto VALUES (?,?,?,?,?,?,?,?)",
                        (i, f'BASE-{i:03}', f'Cuaderno {i}', 'Archivo', 'pieza', 4, 2, hoy))
            con.executemany(
                'INSERT INTO movimiento(producto_id,tipo,cantidad,nota,fecha,clave) VALUES(?,?,?,?,?,?)',
                [(i, 'entrada', 1, 'Apertura de prueba', hoy+'T08:00:00', f'{i}-{j}') for j in range(20)])


async def peticion(puerto, ruta, datos=None):
    lector, salida = await asyncio.open_connection('127.0.0.1', puerto)
    try:
        cuerpo = json.dumps(datos).encode() if datos else b''
        cabecera = (f'{"POST" if datos else "GET"} {ruta} HTTP/1.0\r\nHost: 127.0.0.1:{puerto}\r\n'
                    f'Content-Type: application/json\r\nContent-Length: {len(cuerpo)}\r\n\r\n')
        salida.write(cabecera.encode() + cuerpo)
        await salida.drain()
        respuesta = await lector.read()
        encabezado, carga = respuesta.split(b'\r\n\r\n', 1)
        return int(encabezado.split()[1]), json.loads(carga)
    finally:
        salida.close()
        await salida.wait_closed()


class Medicion:
    def __init__(self):
        self.resultados = []
        self.activas = 0
        self.pico = 0

    async def operar(self, puerto, i, alta=False):
        self.activas += 1
        self.pico = max(self.pico, self.activas)
        inicio = perf_counter()
        try:
            if alta:
                datos = dict(sku=f'EST-{i:03}', nombre=f'Carpeta {i}', categoria='Archivo',
                             unidad='pieza', plazo_dias=3, seguridad_dias=2)
                codigo, res = await asyncio.wait_for(peticion(puerto, '/api/productos', datos), 20)
                correcto = codigo == 201 and isinstance(res.get('id'), int)
            else:
                producto = i % 50 + 1
                ruta = f'/api/movimientos?producto_id={producto}'
                codigo, res = await asyncio.wait_for(peticion(puerto, ruta), 20)
                filas = res.get('movimientos', [])
                correcto = (codigo == 200 and len(filas) == 20 and
                            all(f['producto_id'] == producto for f in filas))
            etiqueta = str(codigo)
        except (OSError, ValueError, asyncio.TimeoutError) as error:
            correcto, etiqueta = False, type(error).__name__
        finally:
            self.activas -= 1
        self.resultados.append((correcto, perf_counter() - inicio, etiqueta, i, alta))

    def resumen(self):
        tiempos = sorted(r[1] for r in self.resultados)
        n = len(tiempos)
        aciertos = sum(r[0] for r in self.resultados)
        print(f'Intentos={n} | correctos={aciertos} | éxito={aciertos/n:.2%} | pico de solicitudes pendientes en cliente={self.pico}')
        print(f'Media={mean(tiempos):.4f} s | P95={tiempos[math.ceil(.95*n)-1]:.4f} s | máximo={tiempos[-1]:.4f} s')
        print('Respuestas:', dict(sorted(Counter(r[2] for r in self.resultados).items())))
        return aciertos/n >= .95 and mean(tiempos) < 4


async def ejecutar(puerto, bd):
    print('CAR_02 · Bitácora HTTP con 50 clientes virtuales, ventana 600 s, un lote de 50 cada 10 s.', flush=True)
    medidas = Medicion()
    inicio = perf_counter()
    for lote in range(60):
        await asyncio.sleep(max(0, inicio + 10 * lote - perf_counter()))
        await asyncio.gather(*(medidas.operar(puerto, i) for i in range(50)))
    await asyncio.sleep(max(0, inicio + 600 - perf_counter()))
    print(f'Ventana observada={perf_counter()-inicio:.2f} s')
    rendimiento = medidas.resumen()
    latencia = max(r[1] for r in medidas.resultados) < 3
    print('Criterio de ventana (>=95% correctos y media <4 s):', 'APROBADO' if rendimiento else 'FALLIDO')
    print('A05 · Todas las consultas de bitácora con 1000 movimientos <3 s:', 'CUMPLE' if latencia else 'NO CUMPLE')
    print('EST_02 · Una ráfaga de 500 operaciones HTTP lanzadas juntas: 300 consultas y 200 altas, sin reintento.', flush=True)
    pico = Medicion()
    await asyncio.gather(*(pico.operar(puerto, i, alta=(i % 5 >= 3)) for i in range(500)))
    carga = pico.resumen()
    confirmados = {f'EST-{i:03}' for ok, _, _, i, alta in pico.resultados if alta and ok}
    with sqlite3.connect(bd) as con:
        guardados = {r[0] for r in con.execute("SELECT sku FROM producto WHERE sku LIKE 'EST-%'")}
        movimientos = con.execute('SELECT COUNT(*),SUM(cantidad) FROM movimiento').fetchone()
        integridad = con.execute('PRAGMA integrity_check').fetchone()[0]
        claves = con.execute('PRAGMA foreign_key_check').fetchall()
    codigo, res = await peticion(puerto, '/api/movimientos?producto_id=1')
    consistente = guardados == confirmados and movimientos == (1000,1000) and integridad == 'ok' and not claves
    recuperado = codigo == 200 and len(res.get('movimientos', [])) == 20
    print(f'Altas confirmadas={len(confirmados)}, persistidas={len(guardados)}, diferencia de SKU={len(confirmados ^ guardados)}')
    print(f'Movimientos y saldo={movimientos}, integridad={integridad}, errores FK={len(claves)}, lectura posterior={codigo}')
    estres = carga and consistente and recuperado and pico.pico == 500
    print('Criterio de ráfaga (500 pendientes, >=95% correctos, media <4 s, conciliación y servicio disponible):',
          'APROBADO' if estres else 'FALLIDO')
    return rendimiento and estres


def main():
    print('Umbral | Ejecución local de carga HTTP |', datetime.now().astimezone().isoformat(timespec='seconds'))
    print(f'{platform.system()} | Python {platform.python_version()} | SQLite {sqlite3.sqlite_version}')
    print('Base temporal: 50 artículos, 20 entradas por SKU, 1000 movimientos. La latencia incluye conexión y respuesta validada.')
    print('Pico medido en el cliente: solicitudes iniciadas aún sin resolver. Las atiende el servidor local con su configuración normal.')
    with TemporaryDirectory() as t:
        bd = Path(t) / 'carga.sqlite3'
        preparar(bd)
        with Servidor(0, bd) as servidor:
            servidor.RequestHandlerClass = SolicitudMedida
            hilo = Thread(target=servidor.serve_forever, daemon=True)
            hilo.start()
            try:
                correcto = asyncio.run(ejecutar(servidor.server_port, bd))
            finally:
                servidor.shutdown()
                hilo.join()
    return 0 if correcto else 1


if __name__ == '__main__':
    raise SystemExit(main())
