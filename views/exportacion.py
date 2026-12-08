"""Exportación: genera la planilla de salida (Planilla_Salida) de un período. Gerente y Administrador."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from src import db, exportacion as X
from src.auth import get_access_token, get_current_user, require_role
from src.ui import heading, section, vacio

ROLES = ['Gerente', 'Administrador']
MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MINIMO, MAXIMO = date(2020, 1, 1), date(2040, 12, 31)       # rango del calendario de la base (dim_calendario)


def _clp(n) -> str:
    return '$' + f'{round(float(n)):,}'.replace(',', '.')


def render() -> None:
    require_role(ROLES)
    heading('Exportación', 'Planilla de salida: control de inventario, ventas y cuentas por pagar de un período.')
    slot = st.empty()                                   # espacio fijo para mensajes (no corre la pantalla)
    hoy = date.today()
    c1, c2, c3 = st.columns([1, 1, 1])
    desde = c1.date_input('Desde', value=hoy.replace(day=1), min_value=MINIMO, max_value=MAXIMO,
                          format='DD-MM-YYYY', key='exp_desde')
    hasta = c2.date_input('Hasta', value=hoy, min_value=MINIMO, max_value=MAXIMO,
                          format='DD-MM-YYYY', key='exp_hasta')
    c3.markdown('<div style="height:1.75rem"></div>', unsafe_allow_html=True)
    if c3.button('Generar planilla', type='primary', icon=':material/table_view:', key='exp_generar',
                 use_container_width=True):
        if desde > hasta:
            slot.error('La fecha "Desde" es posterior a "Hasta".')
        else:
            try:
                with st.spinner('Calculando…'):
                    st.session_state.exp_salida = X.calcular(get_access_token(), desde, hasta)
            except db.SupabaseError as e:
                slot.error(f'No se pudieron leer los datos. {e}')

    s: X.Salida | None = st.session_state.get('exp_salida')
    if s is None:
        vacio('Elige el período y pulsa "Generar planilla".')
        return
    if (s.desde, s.hasta) != (desde, hasta):
        st.warning(f'La vista previa es del período {s.desde:%d-%m-%Y} a {s.hasta:%d-%m-%Y}. '
                   'Pulsa "Generar planilla" para el período elegido.')

    nombre = f'Planilla_Salida_{s.desde:%Y-%m-%d}_a_{s.hasta:%Y-%m-%d}.xlsx'
    st.download_button('Descargar planilla Excel', X.generar_excel(s, get_current_user().get('nombre', '')),
                       file_name=nombre, mime=MIME_XLSX, icon=':material/download:', key='exp_descargar')

    section('Control de inventario y bodega',
            'Stock al cierre = inicial + entradas − salidas por ventas − mermas + ajuste por conteo físico.')
    inv = s.inventario
    reponer = int((inv.estado_reposicion == 'REPONER').sum()) if not inv.empty else 0
    st.caption(f'{len(inv)} ingrediente(s) · {reponer} para reponer')
    st.dataframe(inv.rename(columns={
        'cod_ingrediente': 'Código', 'nombre_ingrediente': 'Ingrediente', 'unidad': 'Unidad',
        'stock_inicial': 'Stock inicial', 'entradas_compras': 'Entradas (compras)', 'salidas_ventas': 'Salidas (ventas)',
        'mermas': 'Mermas', 'ajuste_conteo': 'Ajuste por conteo', 'stock_actual_teorico': 'Stock al cierre',
        'stock_minimo': 'Stock mínimo', 'estado_reposicion': 'Estado'}),
        hide_index=True, use_container_width=True)

    section('Ventas por canal y medio de pago')
    if s.ventas.empty:
        vacio('Sin ventas en el período. Las ventas se cargan en Importación de datos → Desde FUDO.')
    else:
        st.dataframe(s.ventas.assign(monto=s.ventas.monto.map(_clp)).rename(columns={
            'canal': 'Canal / Origen', 'medio_pago': 'Medio de pago', 'transacciones': 'Transacciones', 'monto': 'Monto'}),
            hide_index=True, use_container_width=True)
        st.caption(f'Total: {int(s.ventas.transacciones.sum())} transacción(es) · {_clp(s.ventas.monto.sum())}')

    section('Compras y cuentas por pagar', 'Compras emitidas en el período. Vencido = pendiente con plazo de pago vencido.')
    st.dataframe(s.compras.assign(monto=s.compras.monto.map(_clp)).rename(columns={
        'estado_pago': 'Estado de pago', 'boletas': 'Boletas', 'monto': 'Monto (IVA incluido)'}),
        hide_index=True, use_container_width=True)
    st.caption(f'Total: {int(s.compras.boletas.sum())} boleta(s) · {_clp(s.compras.monto.sum())}')
