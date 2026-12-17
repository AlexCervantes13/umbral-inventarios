# Umbral · Control de inventarios y pronóstico de demanda

Aplicación web local para gestionar una papelería. Registra entradas y salidas, consulta existencias y sugiere cuánto pedir de cada producto a partir de su consumo reciente.

![Interfaz de Umbral con datos de demostración](vista-umbral.png)

## ¿Cómo decide cuánto comprar?

Con al menos 14 días de historial, Umbral compara una media móvil de siete días con un suavizado exponencial. Elige el método con menor error absoluto medio durante los últimos siete días de validación. Después combina la demanda estimada con el saldo actual, el plazo de entrega y los días de seguridad.

En el ejemplo de la demostración quedan **12 resmas** y se consumen **4 al día**. Cubrir cuatro días de entrega, dos de seguridad y siete hasta la siguiente revisión requiere 52 resmas. La recomendación es **comprar 40**.

## Ejecutar la demostración

Requisitos: Python 3.9 o posterior con SQLite y un navegador.

1. Abre una terminal en la carpeta que contiene este README.
2. Ejecuta `python3 Sistema/app.py` en Linux o macOS, o `py -3 Sistema/app.py` en Windows.
3. Abre **http://127.0.0.1:8765**. En el primer arranque se generan 12 productos y 28 días de movimientos sintéticos. Selecciona **Reposición** para explorar los cálculos. Para detener el servidor pulsa **Ctrl+C**.

## Implementación y pruebas

Python y SQLite para el servidor y la persistencia. HTML, CSS y JavaScript para el catálogo, la bitácora de movimientos, la exportación CSV y el panel de reposición.

Para ejecutar la suite desde la raíz del repositorio:

```sh
python3 -B -m unittest discover -s Sistema -v
```

Consulta la [guía de operación](Sistema/README.md) para iniciar un inventario vacío o respaldar la base de datos.
