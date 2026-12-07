"""Barra bajo el título de las páginas con cifras: período de análisis y botón "Actualizar datos".

El período elegido se recuerda al pasar de una página a otra (Streamlit borra el estado de
un widget cuando deja de mostrarse, por eso se copia a claves propias).
"""
from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

OPCIONES = ['Este mes', 'Mes anterior', 'Últimos 30 días', 'Este año', 'Personalizado']
POR_DEFECTO = 'Este mes'
MINIMO = date(2020, 1, 1)

# claves propias (persisten) y claves de los widgets (se borran al cambiar de página)
_OP, _DESDE, _HASTA = 'periodo_opcion', 'periodo_desde', 'periodo_hasta'
_W_OP, _W_DESDE, _W_HASTA = '_w_periodo_opcion', '_w_periodo_desde', '_w_periodo_hasta'


def rango(opcion: str, desde: date | None = None, hasta: date | None = None,
          hoy: date | None = None) -> tuple[date, date]:
    """Fechas (inicio, fin) de una opción del período."""
    hoy = hoy or date.today()
    if opcion == 'Mes anterior':
        fin = hoy.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin
    if opcion == 'Últimos 30 días':
        return hoy - timedelta(days=29), hoy
    if opcion == 'Este año':
        return hoy.replace(month=1, day=1), hoy
    if opcion == 'Personalizado':
        ini_mes = hoy.replace(day=1)
        return desde or ini_mes, hasta or hoy
    return hoy.replace(day=1), hoy                                   # Este mes


def actual() -> tuple[date, date]:
    """El período vigente (lo guardado; los cambios de la barra se guardan apenas ocurren)."""
    ss = st.session_state
    return rango(ss.get(_OP) or POR_DEFECTO, ss.get(_DESDE), ss.get(_HASTA))


def _guardar(widget: str, propia: str) -> None:
    st.session_state[propia] = st.session_state[widget]


def _actualizar() -> None:
    """Olvida los datos guardados en memoria; la página se vuelve a leer desde la base."""
    for k in ('live_data', 'importar_listas'):
        st.session_state.pop(k, None)


def _boton_actualizar(col, key: str) -> None:
    try:                                             # alineado a la derecha (Streamlit 1.46 o posterior)
        caja = col.container(horizontal_alignment='right')
    except TypeError:
        caja = col
    caja.button('', key=key, icon=':material/refresh:', help='Actualizar datos', type='tertiary',
                on_click=_actualizar)


def barra(clave: str, periodo: bool = True) -> tuple[date, date]:
    """Dibuja la barra y devuelve el período vigente. `clave` distingue la página (claves de widgets)."""
    ss = st.session_state
    if not periodo:
        _, c_act = st.columns([12, 2], vertical_alignment='center')
        _boton_actualizar(c_act, f'actualizar_{clave}')
        return actual()

    # lo guardado manda: se copia a los controles antes de dibujarlos (al volver de otra página
    # Streamlit puede conservar en ellos un valor viejo)
    ini, fin = rango(POR_DEFECTO)
    ss[_W_OP] = ss.get(_OP) or POR_DEFECTO
    ss[_W_DESDE] = ss.get(_DESDE) or ini
    ss[_W_HASTA] = ss.get(_HASTA) or fin

    personalizado = ss[_W_OP] == 'Personalizado'
    anchos = [3, 2, 2, 5, 2] if personalizado else [3, 7, 2]
    cols = st.columns(anchos, vertical_alignment='bottom')
    cols[0].selectbox('Período', OPCIONES, key=_W_OP, on_change=_guardar, args=(_W_OP, _OP))
    if personalizado:
        hoy = date.today()
        cols[1].date_input('Desde', key=_W_DESDE, min_value=MINIMO, max_value=hoy, format='DD-MM-YYYY',
                           on_change=_guardar, args=(_W_DESDE, _DESDE))
        cols[2].date_input('Hasta', key=_W_HASTA, min_value=MINIMO, max_value=hoy, format='DD-MM-YYYY',
                           on_change=_guardar, args=(_W_HASTA, _HASTA))
    _boton_actualizar(cols[-1], f'actualizar_{clave}')

    inicio, fin = actual()
    if inicio > fin:
        st.error('La fecha "Desde" no puede ser posterior a "Hasta".')
        st.stop()
    if not personalizado:
        cols[1].caption(f'{inicio.strftime("%d-%m-%Y")} al {fin.strftime("%d-%m-%Y")}')
    return inicio, fin
