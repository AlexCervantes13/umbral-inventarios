"""Servidor local de Umbral. Arranque: python3 app.py"""

import argparse
import json
import mimetypes
import re
import sqlite3
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from inventario import ErrorInventario, estado, exportar, guardar_producto, iniciar, movimientos, registrar_movimiento

DIRECTORIO = Path(__file__).resolve().parent
STATIC = DIRECTORIO / 'static'


class Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, puerto, bd):
        self.bd = bd
        super().__init__(('127.0.0.1', puerto), Solicitud)


class Solicitud(BaseHTTPRequestHandler):
    server_version = 'Umbral/1.0'

    def responder(self, codigo, contenido, tipo, adjunto=None):
        self.send_response(codigo)
        self.send_header('Content-Type', tipo)
        self.send_header('Content-Length', str(len(contenido)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if adjunto:
            self.send_header('Content-Disposition', f'attachment; filename="{adjunto}"')
        self.end_headers()
        self.wfile.write(contenido)

    def json(self, datos, codigo=200):
        self.responder(codigo, json.dumps(datos, ensure_ascii=False, allow_nan=False).encode(), 'application/json; charset=utf-8')

    def leer_json(self):
        if self.headers.get_content_type() != 'application/json':
            raise ErrorInventario('Envía los datos como application/json.', 415)
        try:
            longitud = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ErrorInventario('Longitud de solicitud inválida.') from None
        if not 0 < longitud <= 8192:
            raise ErrorInventario('El cuerpo JSON debe ocupar entre 1 y 8192 bytes.', 413)
        try:
            return json.loads(self.rfile.read(longitud))
        except (ValueError, UnicodeError, RecursionError):
            raise ErrorInventario('El contenido JSON no es válido.') from None

    def despachar(self):
        try:
            host = self.headers.get('Host', '')
            puerto = self.server.server_port
            hosts = {f'127.0.0.1:{puerto}', f'localhost:{puerto}'}
            if puerto == 80:
                hosts.update(('127.0.0.1', 'localhost'))
            if host.lower() not in hosts:
                raise ErrorInventario('Usa la dirección local de Umbral.', 403)
            origen = self.headers.get('Origin')
            if origen and origen.lower() != 'http://' + host.lower():
                raise ErrorInventario('El origen de la solicitud es distinto al de Umbral.', 403)
            self.procesar()
        except ErrorInventario as exc:
            self.json({'error': str(exc)}, exc.estado)
        except sqlite3.OperationalError as exc:
            self.log_error('SQLite: %s', exc)
            self.json({'error': 'La base de datos no está disponible. Reintenta la operación.'}, 503)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = despachar
    do_POST = despachar
    do_PUT = despachar

    def procesar(self):
        url = urlsplit(self.path)
        path = url.path
        if self.command == 'GET':
            if path == '/api/estado':
                return self.json(estado(self.server.bd))
            if path in ('/api/movimientos', '/api/exportar.csv'):
                grupos = parse_qs(url.query, keep_blank_values=True)
                if any(len(valores) != 1 for valores in grupos.values()):
                    raise ErrorInventario('Hay filtros duplicados.')
                filas = movimientos(self.server.bd, {k: v[0] for k, v in grupos.items()})
                if path == '/api/movimientos':
                    return self.json({'movimientos': filas})
                return self.responder(200, exportar(filas), 'text/csv; charset=utf-8', 'umbral-movimientos.csv')
            if path == '/' or path.startswith('/static/'):
                relativo = 'index.html' if path == '/' else unquote(path[len('/static/'):])
                archivo = (STATIC / relativo).resolve()
                if STATIC.resolve() in archivo.parents and archivo.is_file():
                    tipo = mimetypes.guess_type(archivo.name)[0] or 'application/octet-stream'
                    return self.responder(200, archivo.read_bytes(), tipo)
        elif self.command == 'POST' and path == '/api/productos':
            return self.json(guardar_producto(self.server.bd, self.leer_json()), HTTPStatus.CREATED)
        elif self.command == 'PUT' and re.fullmatch(r'/api/productos/[1-9][0-9]{0,18}', path):
            producto_id = int(path.rsplit('/', 1)[1])
            if producto_id <= 2**63 - 1:
                return self.json(guardar_producto(self.server.bd, self.leer_json(), producto_id))
        elif self.command == 'POST' and path == '/api/movimientos':
            resultado = registrar_movimiento(self.server.bd, self.leer_json())
            return self.json(resultado, 200 if resultado['repetido'] else 201)
        raise ErrorInventario('No se encontró el recurso solicitado.', 404)


def main():
    cli = argparse.ArgumentParser(description='Umbral · Control inteligente de inventarios')
    cli.add_argument('--bd', type=Path, default=DIRECTORIO / 'datos' / 'umbral.sqlite3', help='Ruta del archivo SQLite')
    cli.add_argument('--sin-demo', action='store_true', help='Crear la base nueva con el catálogo vacío')
    cli.add_argument('--puerto', type=int, default=8765, help='Puerto local (predeterminado 8765)')
    opciones = cli.parse_args()
    if not 1 <= opciones.puerto <= 65535:
        cli.error('El puerto debe estar entre 1 y 65535.')
    try:
        iniciar(opciones.bd, demo=not opciones.sin_demo)
        with Servidor(opciones.puerto, opciones.bd) as httpd:
            print(f'Umbral  |  http://127.0.0.1:{httpd.server_port}', flush=True)
            print(f'Base de datos: {opciones.bd.resolve()}\nPara salir, presiona Ctrl+C.', flush=True)
            httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nUmbral cerrado.')
    except (OSError, sqlite3.Error) as exc:
        print(f'No fue posible iniciar Umbral: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
