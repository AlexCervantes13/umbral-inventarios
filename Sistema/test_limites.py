"""Casos de frontera y de corrección incorporados al ciclo de diciembre."""
import tempfile
import unittest
from pathlib import Path

from inventario import ErrorInventario, estado, guardar_producto, iniciar, movimientos, registrar_movimiento
from test_inventario import alta, operacion


class PruebasLimites(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.bd = Path(temporal.name) / 'pruebas.sqlite3'
        iniciar(self.bd, demo=False)

    def test_CP_17_retiro_exacto(self):
        """Retirar la última unidad deja el SKU agotado y preserva ambos folios."""
        pid = guardar_producto(self.bd, alta())['id']
        registrar_movimiento(self.bd, operacion(pid, 'entrada', 1, 'apertura'))
        registrar_movimiento(self.bd, operacion(pid, 'salida', 1, 'entrega'))
        producto = estado(self.bd)['productos'][0]
        self.assertEqual((producto['existencias'], producto['analisis']['estado']), (0, 'agotado'))
        with self.assertRaises(ErrorInventario) as rechazo:
            registrar_movimiento(self.bd, operacion(pid, 'salida', 1, 'segunda-entrega'))
        self.assertEqual(rechazo.exception.estado, 409)
        self.assertEqual(len(movimientos(self.bd, {})), 2)

    def test_CP_18_validar_y_corregir_ficha(self):
        """Un alta inválida no deja registro; corregir todos los campos permite guardarla."""
        for campo, valor in [('nombre', ' '), ('sku', ''), ('nombre', 'a' * 101),
                             ('plazo_dias', 0), ('seguridad_dias', 91)]:
            with self.subTest(campo=campo, valor=valor):
                with self.assertRaises(ErrorInventario) as rechazo:
                    guardar_producto(self.bd, dict(alta(), **{campo: valor}))
                self.assertEqual(rechazo.exception.estado, 400)
        self.assertEqual(estado(self.bd)['productos'], [])
        guardar_producto(self.bd, alta())
        self.assertEqual([p['sku'] for p in estado(self.bd)['productos']], ['PAP-001'])
