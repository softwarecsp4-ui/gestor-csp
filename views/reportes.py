"""Página Ventas (gráficos por origen y medio de pago, buscador y descarga)."""
import plotly.express as px
import streamlit as st

from src.ui import heading, chart, table, download, RED, GREY


def sales_view(v, start, end):
    from views.indicadores import render_ventas
    from src.periodo import barra
    heading('Ventas', 'Consulta las ventas provenientes de FUDO.')
    barra('ventas')
    render_ventas(start, end)
    col1, col2 = st.columns(2)
    with col1:
        st.subheader('Por origen')
        if v.empty:
            st.caption('Sin ventas.')
        else:
            chart(px.bar(v.groupby('origen', as_index=False).monto_venta.sum(), x='origen', y='monto_venta', color_discrete_sequence=[RED]))
    with col2:
        st.subheader('Medios de pago')
        if v.empty:
            st.caption('Sin ventas.')
        else:
            chart(px.pie(v.groupby('medio_pago', as_index=False).monto_venta.sum(), names='medio_pago', values='monto_venta', hole=.55,
                        color_discrete_sequence=[RED, GREY, '#80545E', '#DCA2AF', '#E9E2E5']))
    q = st.text_input('Buscar producto')
    if v.empty:
        st.info('Sin ventas para filtrar.')
    else:
        filtered = v[v.nombre_producto.str.contains(q, case=False, na=False, regex=False)]
        table(filtered)
    download('ventas', Ventas=v)
