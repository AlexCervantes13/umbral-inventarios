# Umbral · Control inteligente de inventarios

Aplicación local para un almacén de papelería. El catálogo, los folios y los saldos se conservan en una base SQLite. Requiere Python 3.9 o posterior con el módulo `sqlite3` y un navegador actual. Todos los recursos de la interfaz se sirven desde la computadora.

## Iniciar la demostración

1. Extrae el paquete completo y abre la carpeta `Sistema`.
2. En Windows, ejecuta `iniciar.bat`. En Linux o macOS, abre una terminal en esa carpeta y ejecuta `sh iniciar.sh`. También puedes usar `py -3 app.py` en Windows o `python3 app.py` en Linux/macOS.
3. Abre **http://127.0.0.1:8765** en el navegador. Mantén abierta la ventana del servidor durante el uso. Detén el servidor con **Ctrl+C**.

El primer arranque crea `datos/umbral.sqlite3` con doce referencias y veintiocho días de movimientos sintéticos. Los arranques posteriores conservan la misma base.

## Recorrido de demostración

1. Abre **Reposición** y consulta el cálculo de **PAP-001 · Resma de papel carta**. En una demostración recién creada hay 12 resmas y salen 4 por día. Con un plazo de 4 días y 2 días de seguridad, el punto de reorden es 24. Cubrir también los siguientes 7 días requiere 52 resmas. La sugerencia es adquirir 40.
2. Desde el cálculo o el botón **Registrar movimiento**, selecciona ese producto, elige **Entrada**, escribe **40** y añade una nota que identifique la recepción.
3. Verifica que el saldo pasó a **52** y el estado a **Estable**. En **Movimientos**, filtra por producto y tipo. Usa **Exportar CSV** para guardar la selección completa.
4. Para practicar con un artículo nuevo, abre **Catálogo**, crea un SKU y registra su primera entrada. En una salida, el servidor verifica el saldo al confirmar.

Los ejemplos y las capturas del manual corresponden al día de creación de los datos. Para repetir el recorrido con otra demostración, arranca el programa con una ruta nueva, por ejemplo `python3 app.py --bd datos/ensayo-02.sqlite3`.

## Empezar un inventario propio

Desde la carpeta `Sistema`, elige una **ruta nueva** e inicia con un catálogo vacío.

```shell
python3 app.py --sin-demo --bd datos/real.sqlite3
```

En Windows, sustituye `python3` por `py -3`. Al volver a abrir tu inventario, usa la misma ruta en `--bd`. Si necesitas otro puerto, agrega por ejemplo `--puerto 8766` y abre la dirección que imprime el programa.

Para respaldar, detén el servidor y copia el archivo SQLite que indica la consola. Para comprobar la copia, inicia con `--bd` y la ruta del archivo copiado. Compara el saldo de un SKU conocido y su último folio. El CSV contiene movimientos para consulta y la base SQLite conserva el catálogo, sus parámetros y el historial completo.

## Pruebas

Ejecuta el siguiente comando desde `Sistema` para correr los 16 casos identificados de CP_01 a CP_16. La suite usa bases temporales. CP_16 abre un puerto local efímero para verificar el servicio HTTP completo.

```shell
python3 -B -m unittest -v
```

En Windows utiliza `py -3 -B -m unittest -v`. La evidencia de la ejecución de entrega está en `evidencia_pruebas.txt`. El documento de pruebas contiene los guiones, criterios y resultados. El manual de usuario e instalación que acompaña al sistema ilustra los flujos de trabajo.
