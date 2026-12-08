"""Dashboard: el informe de Data Studio con los KPIs de gestión, dentro de la app.

El link lo configuran el Gerente o el Administrador en Configuración → Dashboard.
Los indicadores del día a día (totales, pendientes, stock bajo) están en cada módulo.
"""
from __future__ import annotations

import streamlit as st
import streamlit.components.v1 as components

from src import catalogos as C, db
from src.auth import get_access_token, get_current_user
from src.ui import heading, vacio

ALTO = 1350                                     # la página más alta del informe ("Costos y pérdidas") mide ~1310 px


def render() -> None:
    heading('Dashboard', 'Indicadores de gestión del restaurante (informe de Data Studio).')
    try:
        url = C.leer_looker(get_access_token())
    except db.SupabaseError as e:
        if getattr(e, 'codigo', None) in ('PGRST205', '42P01') or 'Could not find the table' in str(e):
            st.warning('Falta aplicar la migración rev9 en la base (archivo "migracion_rev9_dashboard_stock.sql").')
        else:
            st.error(f'No se pudo leer la configuración del Dashboard. {e}')
        return

    if not url:
        vacio('Aún no hay un informe de Data Studio configurado.')
        if get_current_user().get('rol') in ('Gerente', 'Administrador'):
            st.caption('Agrégalo en **Configuración → Dashboard** pegando el link del informe.')
            if st.button('Ir a Configuración', icon=':material/settings:', key='dash_ir_config'):
                st.session_state.nav_page = 'Configuración'
                st.rerun()
        else:
            st.caption('Pídele al Gerente o al Administrador que lo configure.')
        return

    st.markdown('<div class="csp-solo-movil csp-aviso-movil">En el celular el informe se ve pequeño: ábrelo en '
                '<b>pantalla completa</b> para hacer zoom y cambiar de página con comodidad.</div>',
                unsafe_allow_html=True)
    c1, c2 = st.columns([3, 1], vertical_alignment='center')
    c1.caption('Si el informe no carga, inicia sesión en Google con una cuenta que tenga acceso, '
               'o ábrelo en pantalla completa.')
    c2.link_button('Ver en pantalla completa', C.link_normal(url), icon=':material/open_in_new:',
                   type='primary', use_container_width=True)
    if hasattr(st, 'iframe'):                       # Streamlit 1.67 o posterior
        st.iframe(url, height=ALTO)
    else:
        components.iframe(url, height=ALTO, scrolling=True)
