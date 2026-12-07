from html import escape
import streamlit as st
from src.auth import (
    get_access_token,
    get_current_user,
    is_authenticated,
    is_supabase_configured,
    logout_user,
    require_auth,
    require_role,
)
from src.data import ROOT, supabase_data
from src.db import SupabaseError
from src.kpis import period
from src.periodo import actual as periodo_actual
from src.ui import heading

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


def _boton_importar(modulo: str) -> None:
    """Atajo a Importación de datos con el módulo ya marcado (solo quienes pueden cargar)."""
    if get_current_user().get('rol') in ('Gerente', 'Administrador'):
        from views.importar import ir_a_importar
        ir_a_importar(modulo, key=f'importar_desde_{modulo}')


def _pendiente(titulo: str, detalle: str) -> None:
    heading(titulo, detalle)
    st.info('Este módulo se reconstruye sobre el esquema v2 en un sub-paso posterior.')


# Acceso: solo inicio de sesión. Las cuentas las crea el Gerente (no hay registro público).
if not is_authenticated():
    from views.login import render as login_view
    st.markdown('<span class="csp-auth-mode" aria-hidden="true"></span>', unsafe_allow_html=True)
    with st.container(key='csp_auth_shell'):
        st.image(str(ROOT / 'assets' / 'logo.png'), width=160)
        st.markdown('<div class="csp-auth-kicker">GESTOR CSP · CON SABOR PERUANO</div>', unsafe_allow_html=True)
        if not is_supabase_configured():
            st.error('Falta configurar Supabase en .streamlit/secrets.toml (SUPABASE_URL y SUPABASE_ANON_KEY).')
        login_view()
        st.markdown('<div class="csp-auth-footer">Gestión de restaurante · Grupo 12</div>', unsafe_allow_html=True)
    st.stop()

with st.sidebar:
    st.image(str(ROOT / 'assets' / 'logo.png'), width=190)
    st.markdown('<div class="csp-brand">GESTOR CSP · GRUPO 12</div>', unsafe_allow_html=True)
    user = get_current_user()
    st.markdown(f'<div class="csp-profile"><span class="csp-avatar" aria-hidden="true">{escape(str(user.get("nombre") or "U")[:1].upper())}</span><div><strong>{escape(str(user.get("nombre", "Usuario")))}</strong><small>{escape(str(user.get("rol", "-")))}</small></div></div>', unsafe_allow_html=True)
    st.divider()

    st.markdown('<div class="csp-menu-label">MENÚ PRINCIPAL</div>', unsafe_allow_html=True)

    orden_base = [
        'Dashboard',
        'Ventas',
        'Compras & Gastos',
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
        'Compras & Gastos': ':material/shopping_cart:',
        'Recetas': ':material/menu_book:',
        'Inventario': ':material/inventory_2:',
        'Proveedores': ':material/local_shipping:',
        'Importación de datos': ':material/upload_file:',
        'Configuración': ':material/settings:',
        'Usuarios': ':material/group:',
    }

    if 'nav_page' not in st.session_state or st.session_state.nav_page not in paginas:
        st.session_state.nav_page = 'Dashboard' if 'Dashboard' in paginas else paginas[0]
    page = st.session_state.nav_page

    for p_name in paginas:
        if _nav_button(p_name, page == p_name, key=f'nav_btn_{p_name}', icon=iconos_material.get(p_name)):
            st.session_state.nav_page = p_name
            st.rerun()

    st.divider()
    if st.button('Cerrar sesión', type='secondary', icon=':material/logout:', use_container_width=True):
        logout_user()

# -------------------- Datos en memoria (tabla de Ventas; el botón Actualizar los recarga) --------------------
token = get_access_token()
if 'live_data' not in st.session_state:
    try:
        with st.spinner('Consultando Supabase…'):
            st.session_state.live_data = supabase_data(token)
    except SupabaseError as e:
        st.error(f'No se pudieron leer los datos de Supabase. {e}')
        st.stop()
data = st.session_state.live_data
v = data['ventas']

# Período de análisis: se elige en la barra bajo el título de cada página (src/periodo.py)
start, end = periodo_actual()
v = period(v, 'fecha', start, end)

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
    _render(v, start, end)
elif page == 'Compras & Gastos':
    require_auth()
    _boton_importar('compras')
    from views.indicadores import render_compras
    from views.editar import render_boletas
    tab_resumen, tab_boletas = st.tabs(['Resumen', 'Boletas'])
    with tab_resumen:
        render_compras(start, end)
    with tab_boletas:
        render_boletas()
elif page == 'Inventario':
    require_auth()
    _boton_importar('ingredientes')
    from views.indicadores import render_stock
    from views.catalogos import render_categorias, render_equivalencias
    from views.editar import render_ingredientes
    tab_stock, tab_ing, tab_cat, tab_eq = st.tabs(['Stock', 'Ingredientes', 'Categorías', 'Equivalencias'])
    with tab_stock:
        render_stock()
    with tab_ing:
        render_ingredientes()
    with tab_cat:
        render_categorias()
    with tab_eq:
        render_equivalencias()
elif page == 'Recetas':
    require_auth()
    from views.recetas import render as render_recetas
    render_recetas(start, end)
elif page == 'Proveedores':
    require_auth()
    _boton_importar('proveedores')
    from views.indicadores import render_proveedores as render_resumen_proveedores
    from views.editar import render_proveedores
    tab_resumen, tab_admin = st.tabs(['Resumen', 'Administrar'])
    with tab_resumen:
        render_resumen_proveedores(start, end)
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

st.divider()
st.markdown('<div class="csp-footer">Con Sabor Peruano · Gestor CSP <span>Inteligencia de negocios · Complemento de FUDO</span></div>', unsafe_allow_html=True)