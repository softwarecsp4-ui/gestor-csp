"""Página Ventas (gráficos por origen y medio de pago, buscador y descarga)."""
import plotly.express as px
import streamlit as st

from src.auth import get_current_user
from src.ui import heading, chart, table, download, section, RED, GREY, vacio


def sales_view(v, start, end):
    from src.periodo import barra
    def acciones():
        if get_current_user().get('rol') in ('Gerente', 'Administrador'):
            from views.importar import ir_a_importar
            ir_a_importar(None, key='importar_desde_ventas', pestana='Desde FUDO')
        download('ventas', Ventas=v)
    heading('Ventas', 'Consulta las ventas provenientes de FUDO.', acciones)
    barra('ventas')
    col1, col2 = st.columns(2)
    with col1:
        section('Por origen', 'Ventas según dónde se atendió (local, mostrador, delivery…).')
        if v.empty:
            st.caption('Sin ventas.')
        else:
            chart(px.bar(v.groupby('origen', as_index=False).monto_venta.sum(), x='origen', y='monto_venta', color_discrete_sequence=[RED],
                         labels={'origen': 'Origen', 'monto_venta': 'Ventas ($)'}))
    with col2:
        section('Medios de pago', 'Cómo pagaron los clientes.')
        if v.empty:
            st.caption('Sin ventas.')
        else:
            chart(px.pie(v.groupby('medio_pago', as_index=False).monto_venta.sum(), names='medio_pago', values='monto_venta', hole=.55,
                        color_discrete_sequence=[RED, GREY, '#80545E', '#DCA2AF', '#E9E2E5']), leyenda_abajo=True)
    section('Registro de ventas', 'Cada línea vendida en el período. Escribe parte del nombre para filtrar.')
    q = st.text_input('Buscar producto', placeholder='Ej. lomo')
    if v.empty:
        vacio('Sin ventas para filtrar.')
    else:
        filtered = v[v.nombre_producto.str.contains(q, case=False, na=False, regex=False)]
        table(filtered)
