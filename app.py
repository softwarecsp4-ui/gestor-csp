import base64
from html import escape
import streamlit as st
from src.auth import (
    get_access_token,
    get_current_user,
    is_authenticated,
    is_supabase_configured,
    logout_user,
    require_auth,
    restaurar_sesion,
    require_role,
)
from src.data import ROOT, supabase_data
from src.db import SupabaseError, medicion_iniciar, medicion_resultado
import logging
import time
from src.periodo import actual as periodo_actual, barra
from src.ui import heading
from src import movil

_t0 = time.perf_counter()
medicion_iniciar()
_log = logging.getLogger('gestor_csp')

st.set_page_config(
    page_title='Gestor CSP',
    page_icon=':material/restaurant:',
    layout='wide',
    initial_sidebar_state='auto',
)

st.markdown(
    '<style>' + (ROOT / 'assets' / 'style.css').read_text(encoding='utf-8') + '</style>',
    unsafe_allow_html=True,
)


def _nav_button(label: str, is_active: bool, key: str, icon: str | None = None) -> bool:
    return st.button(
        label,
        key=key,
        icon=icon,
        type='primary' if is_active else 'secondary',
        use_container_width=True,
    )


def _encabezado(titulo: str, detalle: str, modulo: str, clave_barra: str, periodo: bool = True) -> None:
    """Título de la página arriba de las pestañas, con el botón Importar a la derecha
    (solo para quienes pueden cargar) y debajo la barra de período."""
    accion = None
    if get_current_user().get('rol') in ('Gerente', 'Administrador'):
        from views.importar import ir_a_importar
        accion = lambda: ir_a_importar(modulo, key=f'importar_desde_{modulo}')
    if not periodo:                     # sin período: el botón Actualizar va junto a Importar
        from src.periodo import boton_actualizar
        previa = accion

        def accion():
            if previa:
                previa()
            boton_actualizar(f'actualizar_{clave_barra}')
        heading(titulo, detalle, accion)
        return
    heading(titulo, detalle, accion)
    barra(clave_barra, periodo=periodo)


def _pendiente(titulo: str, detalle: str) -> None:
    heading(titulo, detalle)
    st.info('Este módulo se reconstruye sobre el esquema v2 en un sub-paso posterior.')


# Celular: el menú lateral se cierra al tocar fuera o al elegir un módulo
movil.instalar_menu()
movil.tablas_completas()

# Al recargar la página se retoma la sesión guardada en el navegador (12 horas)
restaurar_sesion()

# Acceso: solo inicio de sesión. Las cuentas las crea el Gerente (no hay registro público).
if not is_authenticated():
    borrar_cookie = st.session_state.pop('_cookie_borrar', False)
    if borrar_cookie:
        movil.borrar_sesion()
    from views.login import render as login_view
    st.markdown('<span class="csp-auth-mode" aria-hidden="true"></span>', unsafe_allow_html=True)
    with st.container(key='csp_auth_shell'):
        _logo = base64.b64encode((ROOT / 'assets' / 'logo.png').read_bytes()).decode()
        st.markdown(f'<div class="csp-auth-logo"><img src="data:image/png;base64,{_logo}" alt="Con Sabor Peruano"></div>',
                    unsafe_allow_html=True)
        if not is_supabase_configured():
            st.error('Falta configurar Supabase en .streamlit/secrets.toml (SUPABASE_URL y SUPABASE_ANON_KEY).')
        login_view()
    if not borrar_cookie:
        movil.puente()       # recibe la sesión guardada en el navegador (al recargar la página)
    st.stop()

with st.sidebar:
    _logo = base64.b64encode((ROOT / 'assets' / 'logo.png').read_bytes()).decode()
    st.markdown(f'<div class="csp-side-logo"><img src="data:image/png;base64,{_logo}" alt="Con Sabor Peruano"></div>',
                unsafe_allow_html=True)
    user = get_current_user()
    st.markdown(f'<div class="csp-profile"><span class="csp-avatar" aria-hidden="true">{escape(str(user.get("nombre") or "U")[:1].upper())}</span><div><strong>{escape(str(user.get("nombre", "Usuario")))}</strong><small>{escape(str(user.get("rol", "-")))}</small></div></div>', unsafe_allow_html=True)

    orden_base = [
        'Dashboard',
        'Ventas',
        'Compras',
        'Recetas',
        'Inventario',
        'Proveedores',
        'Exportación',
        'Importación de datos',
        'Configuración',
        'Usuarios',
    ]
    paginas = list(orden_base)
    if user.get('rol') != 'Gerente':
        paginas = [p for p in paginas if p != 'Usuarios']
    if user.get('rol') not in ('Gerente', 'Administrador'):
        paginas = [p for p in paginas if p not in ('Importación de datos', 'Exportación', 'Configuración')]

    iconos_material = {
        'Dashboard': ':material/dashboard:',
        'Exportación': ':material/download:',
        'Ventas': ':material/receipt_long:',
        'Compras': ':material/shopping_cart:',
        'Recetas': ':material/menu_book:',
        'Inventario': ':material/inventory_2:',
        'Proveedores': ':material/local_shipping:',
        'Importación de datos': ':material/upload_file:',
        'Configuración': ':material/settings:',
        'Usuarios': ':material/group:',
    }

    if 'nav_page' not in st.session_state or st.session_state.nav_page not in paginas:
        # al recargar se vuelve a la página que estaba abierta (?p=… en la dirección)
        en_url = st.query_params.get('p')
        st.session_state.nav_page = en_url if en_url in paginas else ('Dashboard' if 'Dashboard' in paginas else paginas[0])
    page = st.session_state.nav_page
    if st.query_params.get('p') != page:
        st.query_params['p'] = page

    for p_name in paginas:
        if _nav_button(p_name, page == p_name, key=f'nav_btn_{p_name}', icon=iconos_material.get(p_name)):
            st.session_state.nav_page = p_name
            # Al entrar desde el menú, las pestañas vuelven a abrir en la primera
            for k in ('recetas_tabs', 'importar_tabs'):
                if k in st.session_state:
                    n, _ = st.session_state[k]
                    st.session_state[k] = (n + 1, None)
            st.rerun()

    st.divider()
    if st.button('Cerrar sesión →', type='tertiary', key='cerrar_sesion'):
        logout_user()
    st.markdown('<div class="csp-sidebar-note">Gestión de restaurante</div>', unsafe_allow_html=True)

# -------------------- Sesión y período --------------------
token = get_access_token()
movil.guardar_sesion((st.session_state.get('auth_session') or {}).get('refresh_token'))

# Período de análisis: se elige en la barra bajo el título de cada página (src/periodo.py)
start, end = periodo_actual()


def _ventas_del_periodo():
    """Ventas del período (solo la página Ventas las usa). Se guardan en memoria por período;
    el botón Actualizar y las cargas borran 'live_data' para volver a leerlas."""
    guardado = st.session_state.get('live_data')
    if not guardado or guardado.get('rango') != (start, end):
        try:
            with st.spinner('Consultando Supabase…'):
                guardado = {'rango': (start, end), 'ventas': supabase_data(token, start, end)['ventas']}
        except SupabaseError as e:
            st.error(f'No se pudieron leer los datos de Supabase. {e}')
            st.stop()
        st.session_state.live_data = guardado
    return guardado['ventas']


# -------------------- Ruteo de páginas --------------------
if page == 'Dashboard':
    require_auth()
    from views.dashboard import render as _render
    _render()
elif page == 'Importación de datos':
    require_role(['Gerente', 'Administrador'])
    from views.importar import render as _render
    _render()
elif page == 'Ventas':
    require_auth()
    from views.reportes import sales_view as _render
    _render(_ventas_del_periodo(), start, end)
elif page == 'Compras':
    require_auth()
    _encabezado('Compras', 'Compras del período, cuentas por pagar y recepciones con diferencias.',
                'compras', 'compras')
    from views.indicadores import render_compras
    from views.editar import render_boletas
    tab_resumen, tab_boletas = st.tabs(['Resumen', 'Boletas'], key='tabs_compras', on_change='rerun')
    if tab_resumen.open is not False:
        with tab_resumen:
            render_compras(start, end)
    if tab_boletas.open is not False:
        with tab_boletas:
            render_boletas()
elif page == 'Inventario':
    require_auth()
    _encabezado('Inventario', 'Stock de hoy calculado por el sistema: último ajuste + compras recibidas − ventas.',
                'ingredientes', 'inventario', periodo=False)
    from views.indicadores import render_stock
    from views.catalogos import render_categorias, render_equivalencias
    from views.editar import render_ingredientes
    tabs = st.tabs(['Stock', 'Ingredientes', 'Categorías', 'Equivalencias'], key='tabs_inventario', on_change='rerun')
    for tab, dibujar in zip(tabs, (render_stock, render_ingredientes, render_categorias, render_equivalencias)):
        if tab.open is not False:
            with tab:
                dibujar()
elif page == 'Recetas':
    require_auth()
    from views.recetas import render as render_recetas
    render_recetas(start, end)
elif page == 'Proveedores':
    require_auth()
    _encabezado('Proveedores', 'Compras del período y deuda por proveedor.', 'proveedores', 'proveedores')
    from views.indicadores import render_proveedores as render_resumen_proveedores
    from views.editar import render_proveedores
    tab_resumen, tab_admin = st.tabs(['Resumen', 'Administrar'], key='tabs_proveedores', on_change='rerun')
    if tab_resumen.open is not False:
        with tab_resumen:
            render_resumen_proveedores(start, end)
    if tab_admin.open is not False:
        with tab_admin:
            render_proveedores()
elif page == 'Exportación':
    require_role(['Gerente', 'Administrador'])
    from views.exportacion import render as _render
    _render()
elif page == 'Configuración':
    require_role(['Gerente', 'Administrador'])
    from views.catalogos import render_configuracion
    render_configuracion()
elif page == 'Usuarios':
    require_role(['Gerente'])
    from views.usuarios import render as _render
    _render()

st.markdown('<div class="csp-footer">Con Sabor Peruano · Gestor CSP · Todos los montos están expresados en pesos chilenos (CLP).</div>', unsafe_allow_html=True)

# Medición de rendimiento (solo en la consola del servidor; el usuario no la ve)
_n, _seg = medicion_resultado()
_log.warning('[tiempo] %s: %.2f s en total · %d consultas a Supabase (%.2f s)',
             page, time.perf_counter() - _t0, _n, _seg)
