"""Pronóstico diario y política de revisión para un almacén de un solo sitio."""

from datetime import date, timedelta
from math import ceil
from statistics import fmean

VENTANA = 28
DIAS_VALIDACION = 7
DIAS_REVISION = 7
ALFA = 0.35


def media_movil(historial):
    return fmean(historial[-7:])


def suavizado(historial):
    nivel = float(historial[0])
    for demanda in historial[1:]:
        nivel += ALFA * (demanda - nivel)
    return nivel


def analizar(fecha_alta, hoy, salidas, existencias, plazo, seguridad):
    """salidas: mapa fecha ISO -> unidades. 'hoy' es el día abierto, excluido."""
    inicio = max(date.fromisoformat(fecha_alta), hoy - timedelta(days=VENTANA))
    dias = max(0, (hoy - inicio).days)
    fechas = [(inicio + timedelta(days=i)).isoformat() for i in range(dias)]
    historial = [salidas.get(fecha, 0) for fecha in fechas]
    mae_media = mae_suavizado = None
    if dias >= 14:
        validacion = range(dias - DIAS_VALIDACION, dias)
        mae_media = fmean(abs(media_movil(historial[:i]) - historial[i]) for i in validacion)
        mae_suavizado = fmean(abs(suavizado(historial[:i]) - historial[i]) for i in validacion)
        if mae_media <= mae_suavizado:
            modelo, ritmo = 'Media móvil (7 días)', media_movil(historial)
        else:
            modelo, ritmo = 'Suavizado exponencial', suavizado(historial)
    elif dias:
        modelo, ritmo = 'Promedio inicial', fmean(historial)
    else:
        modelo, ritmo = 'Sin historial', 0.0
    punto = ceil(ritmo * (plazo + seguridad))
    objetivo = ceil(ritmo * (plazo + seguridad + DIAS_REVISION))
    sugerencia = max(0, objetivo - existencias) if ritmo > 0 and existencias <= punto else 0
    estado = 'agotado' if existencias == 0 else 'reponer' if sugerencia else 'estable'
    return {
        'dias': dias, 'ritmo': ritmo, 'modelo': modelo,
        'mae_media': mae_media, 'mae_suavizado': mae_suavizado,
        'punto_reorden': punto, 'sugerencia': sugerencia, 'estado': estado,
        'serie': [{'fecha': fecha, 'cantidad': cantidad} for fecha, cantidad in zip(fechas, historial)],
    }
