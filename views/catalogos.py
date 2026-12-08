"""Pantallas de catálogos (Gerente y Administrador).

- Configuración: medios de pago y envases.
- Inventario → Categorías y Equivalencias.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from src import catalogos as C, db
from src.auth import get_access_token, get_current_user
from src.ui import heading, section, consejo, subtitulo, vacio

ROLES = ('Gerente', 'Administrador')


def puede_editar() -> bool:
    return get_current_user().get('rol') in ROLES


def _hecho(mensaje: str) -> None:
    """Tras un cambio: avisa, refresca las listas de las plantillas y los datos."""
    st.session_state.pop('importar_listas', None)
    st.session_state.pop('live_data', None)
    st.session_state['catalogos_aviso'] = mensaje
    st.rerun()


def _aviso() -> None:
    st.session_state['_catalogos_slot'] = st.empty()           # espacio fijo para errores (ver _intentar)
    if msg := st.session_state.pop('catalogos_aviso', None):
        st.toast(msg, icon=':material/check:')


def _protegido(fn):
    """Si la base aún no tiene las tablas de catálogos, un aviso claro en vez del error técnico."""
    def envoltura(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except db.SupabaseError as e:
            if getattr(e, 'codigo', None) in ('PGRST205', '42P01') or 'Could not find the table' in str(e):
                st.warning('Falta aplicar la migración rev6 en la base (archivo '
                           '"migracion_rev6_catalogos.sql"). Pídeselo al Gerente o al encargado del sistema.')
            else:
                st.error(f'No se pudieron leer los datos. {e}')
    return envoltura


def _intentar(fn, *args, ok: str = 'Listo.') -> None:
    try:
        fn(*args)
    except C.CatalogoError as e:
        st.session_state['_catalogos_slot'].error(str(e))     # espacio fijo: no corre la pantalla
    else:
        _hecho(ok)


# ================================================================ Configuración
def render_configuracion() -> None:
    heading('Configuración', 'Medios de pago, envases y el informe del Dashboard.')
    _aviso()
    token = get_access_token()
    tabs = st.tabs(['Medios de pago', 'Envases y unidades', 'Dashboard'], key='tabs_config', on_change='rerun')
    for tab, dibujar in zip(tabs, (_medios, _envases, _dashboard)):
        if tab.open is not False:  # solo la pestaña abierta (None = sin estado: todas)
            with tab:
                dibujar(token)


def _dashboard(token: str) -> None:
    st.caption('El Dashboard muestra dentro de la app el informe de Data Studio con los KPIs.')
    try:
        actual = C.leer_looker(token)
    except db.SupabaseError as e:
        if getattr(e, 'codigo', None) in ('PGRST205', '42P01') or 'Could not find the table' in str(e):
            st.warning('Falta aplicar la migración rev9 en la base (archivo "migracion_rev9_dashboard_stock.sql").')
        else:
            st.error(f'No se pudo leer la configuración. {e}')
        return
    consejo('**Cómo obtener el link:** en Data Studio abre el informe → **Archivo → Insertar informe** → marca '
            '"Habilitar inserción" → copia la **URL de inserción**. También sirve el link normal del informe '
            '(el de la barra del navegador). Quien lo vea debe tener acceso al informe en Google, o el informe '
            'debe estar compartido con "Cualquier persona que tenga el vínculo".')
    if actual:
        st.markdown(f'**Informe actual:** {actual}')
    else:
        st.caption('Aún no hay un informe configurado.')
    with st.form('looker_form'):
        texto = st.text_input('Link del informe', value=actual or '', key='looker_link',
                              placeholder='https://datastudio.google.com/embed/reporting/…')
        g = q = st.container(horizontal=True)
        guardar = g.form_submit_button('Guardar link', type='primary')
        quitar = q.form_submit_button('Quitar informe', disabled=not actual)
    if guardar:
        _intentar(C.guardar_looker, token, texto, ok='Link del Dashboard guardado.')
    elif quitar:
        _intentar(C.guardar_looker, token, '', ok='Se quitó el informe del Dashboard.')


@_protegido
def _medios(token: str) -> None:
    st.caption('Aparecen como lista al registrar compras y gastos. Uno que ya se usó no se elimina: '
               'se desactiva y deja de ofrecerse, pero el historial lo conserva.')
    df = C.listar_medios(token)
    st.dataframe(df.assign(estado=df.activo.map({True: 'Activo', False: 'Desactivado'}))
                 [['nombre', 'estado', 'usos']].rename(columns={'nombre': 'Medio de pago', 'estado': 'Estado',
                                                                 'usos': 'Compras y gastos'}),
                 hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    with c1:
        with st.form('medio_nuevo', clear_on_submit=True):
            subtitulo('Agregar medio de pago')
            nombre = st.text_input('Nombre', max_chars=C.LARGO['medio'], placeholder='Ej. Vale vista')
            if st.form_submit_button('Agregar', type='primary'):
                _intentar(C.crear_medio, token, nombre, ok='Medio de pago agregado.')
    with c2, st.container(border=True):
        if df.empty:
            return
        subtitulo('Modificar')
        sel = st.selectbox('Medio de pago', df.nombre, key='medio_sel')
        fila = df.loc[df.nombre == sel].iloc[0]
        nuevo = st.text_input('Nuevo nombre', value=sel, max_chars=C.LARGO['medio'], key=f'medio_ren_{sel}')
        b1 = b2 = b3 = st.container(horizontal=True)
        if b1.button('Renombrar', key='medio_ren_btn', disabled=nuevo.strip() == sel):
            _intentar(C.renombrar_medio, token, sel, nuevo, ok='Medio de pago renombrado.')
        if b2.button('Desactivar' if fila.activo else 'Activar', key='medio_act_btn'):
            _intentar(C.activar_medio, token, sel, not fila.activo,
                      ok='Medio de pago ' + ('desactivado.' if fila.activo else 'activado.'))
        if b3.button('Eliminar', key='medio_del_btn', disabled=bool(fila.usos),
                     help='Solo si nunca se usó. Si ya se usó, desactívalo.'):
            _intentar(C.eliminar_medio, token, sel, ok='Medio de pago eliminado.')


@_protegido
def _envases(token: str) -> None:
    st.caption('Las medidas físicas (kilo, gramo, litro, unidad…) son fijas porque el sistema las convierte solo '
               '(1 KG = 1.000 G). Los envases (caja, saco, malla…) los puedes agregar tú; cuánto trae cada uno '
               'se indica por ingrediente en Inventario → Equivalencias.')
    df = C.listar_unidades(token)
    vista = df.assign(tipo=df.tipo.map(C.TIPOS_UNIDAD)).rename(
        columns={'cod_unidad': 'Código', 'nombre': 'Nombre', 'tipo': 'Tipo'})[['Código', 'Nombre', 'Tipo']]
    st.dataframe(vista, hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    with c1:
        with st.form('envase_nuevo', clear_on_submit=True):
            subtitulo('Agregar envase')
            a, b = st.columns([1, 2])
            cod = a.text_input('Código', max_chars=C.LARGO['cod_envase'], placeholder='MALLA')
            nombre = b.text_input('Nombre', max_chars=C.LARGO['nombre_envase'], placeholder='Malla')
            if st.form_submit_button('Agregar', type='primary'):
                _intentar(C.crear_envase, token, cod, nombre, ok='Envase agregado.')
    with c2, st.container(border=True):
        envases = df.loc[df.tipo == 'empaque']
        if envases.empty:
            return
        subtitulo('Eliminar envase')
        sel = st.selectbox('Envase', envases.cod_unidad,
                           format_func=lambda c: f"{c} · {envases.set_index('cod_unidad').nombre[c]}", key='envase_sel')
        st.caption('Solo si nunca se usó en compras, recetas o conteos. Sus equivalencias se borran con él.')
        if st.button('Eliminar envase', key='envase_del_btn'):
            _intentar(C.eliminar_envase, token, sel, 'empaque', ok='Envase eliminado.')


# ================================================================ Inventario
@_protegido
def render_categorias() -> None:
    _aviso()
    token = get_access_token()
    st.caption('Sirven para agrupar los ingredientes; aparecen como lista al crear ingredientes. '
               'Una categoría solo se puede eliminar si no tiene ingredientes.')
    df = C.listar_categorias(token)
    if df.empty:
        vacio('Aún no hay categorías.')
    else:
        st.dataframe(df.rename(columns={'nombre': 'Categoría', 'ingredientes': 'Ingredientes'}),
                     hide_index=True, use_container_width=True)
    if not puede_editar():
        return
    c1, c2 = st.columns(2)
    with c1:
        with st.form('categoria_nueva', clear_on_submit=True):
            subtitulo('Agregar categoría')
            nombre = st.text_input('Nombre', max_chars=C.LARGO['categoria'], placeholder='Ej. Lácteos')
            if st.form_submit_button('Agregar', type='primary'):
                _intentar(C.crear_categoria, token, nombre, ok='Categoría agregada.')
    with c2, st.container(border=True):
        if df.empty:
            return
        subtitulo('Modificar')
        sel = st.selectbox('Categoría', df.nombre, key='categoria_sel')
        n_ing = int(df.loc[df.nombre == sel, 'ingredientes'].iloc[0])
        nuevo = st.text_input('Nuevo nombre', value=sel, max_chars=C.LARGO['categoria'], key=f'categoria_ren_{sel}')
        b1 = b2 = st.container(horizontal=True)
        if b1.button('Renombrar', key='categoria_ren_btn', disabled=nuevo.strip() == sel):
            _intentar(C.renombrar_categoria, token, sel, nuevo, ok='Categoría renombrada.')
        if b2.button('Eliminar', key='categoria_del_btn', disabled=n_ing > 0,
                     help='Tiene ingredientes: no se puede eliminar.' if n_ing else None):
            _intentar(C.eliminar_categoria, token, sel, ok='Categoría eliminada.')


@_protegido
def render_equivalencias() -> None:
    _aviso()
    token = get_access_token()
    st.caption('Cuánto trae un envase de cada ingrediente, para que el stock sume bien cuando el proveedor '
               'cobra por saco, caja o malla. Ej.: Papa (stock en KG): 1 SACO = 20 KG.')
    consejo('**Regla:** se registra como **cobra** el proveedor. Si cobra por kilo (aunque llegue en bolsas), '
            'la compra va en KG y no necesita equivalencia. Si el peso del envase varía, usa el promedio: '
            'el conteo físico corrige la diferencia. Entre medidas del mismo tipo (G → KG, ML → L) no hace '
            'falta: se convierte solo.')
    eq = C.listar_equivalencias(token)
    if eq.empty:
        vacio('Aún no hay equivalencias.')
    else:
        vista = pd.DataFrame({
            'Ingrediente': eq.nombre,
            'Equivalencia': [f'1 {r.cod_unidad} = {r.factor:g} {r.unidad_stock}' for r in eq.itertuples()]})
        st.dataframe(vista, hide_index=True, use_container_width=True)
    if not puede_editar():
        return

    from src import db
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'cod_unidad', 'activo', 'cod_receta'],
                    order='nombre')
    ing = ing.loc[ing.activo.astype(bool) & ing.cod_receta.isna()]
    unidades = C.listar_unidades(token)
    if ing.empty:
        vacio('No hay ingredientes de compra para definir equivalencias.')
        return
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        subtitulo('Agregar o cambiar')
        cod = st.selectbox('Ingrediente', ing.cod_ingrediente, key='eq_ing',
                           format_func=lambda c: ing.set_index('cod_ingrediente').nombre[c])
        u_stock = ing.set_index('cod_ingrediente').cod_unidad[cod]
        opciones = [u for u in unidades.cod_unidad if u != u_stock]
        a, b = st.columns(2)
        unidad = a.selectbox('1 …', opciones, key='eq_unidad',
                             index=opciones.index('SACO') if 'SACO' in opciones else 0)
        factor = b.number_input(f'= cuántos {u_stock}', min_value=0.0, step=1.0, format='%g', key='eq_factor')
        if st.button('Guardar equivalencia', type='primary', key='eq_guardar'):
            _intentar(C.guardar_equivalencia, token, cod, u_stock, unidad, factor, ok='Equivalencia guardada.')
    with c2, st.container(border=True):
        if eq.empty:
            return
        subtitulo('Eliminar')
        idx = st.selectbox('Equivalencia', eq.index, key='eq_del_sel',
                           format_func=lambda i: f'{eq.nombre[i]}: 1 {eq.cod_unidad[i]} = {eq.factor[i]:g} {eq.unidad_stock[i]}')
        if st.button('Eliminar equivalencia', key='eq_del_btn'):
            _intentar(C.eliminar_equivalencia, token, eq.cod_ingrediente[idx], eq.cod_unidad[idx],
                      ok='Equivalencia eliminada.')
