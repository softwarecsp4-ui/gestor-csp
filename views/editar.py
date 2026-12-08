"""Editar y eliminar en los módulos.

- Compras → Boletas: ver una compra con sus productos. Gerente y Administrador
  la editan (cabecera + productos, todo o nada) o la eliminan; los demás solo
  confirman lo recibido.
- Proveedores → Administrar y Inventario → Ingredientes: editar, desactivar o
  eliminar (si nadie los usa). Solo Gerente y Administrador.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from src import catalogos as C, db, edicion as E, plantillas as P
from src.auth import get_access_token, get_current_user
from src.ui import section, vacio

ROLES = ('Gerente', 'Administrador')
TIPOS = {v: k for k, v in P.TIPOS_DOCUMENTO.items()}          # código → etiqueta
ESTADOS = {v: k for k, v in P.ESTADOS_PAGO.items()}


def puede_editar() -> bool:
    return get_current_user().get('rol') in ROLES


def _clp(n) -> str:
    if n is None or pd.isna(n):
        return '-'
    return ('-' if n < 0 else '') + '$' + f'{abs(round(float(n))):,}'.replace(',', '.')


def _d(x) -> date | None:
    """Fecha o None (las fechas vacías llegan como NaT, que también es una 'fecha')."""
    return None if x is None or pd.isna(x) else x


def _fecha(d) -> str:
    return d.strftime('%d-%m-%Y') if _d(d) else '-'


def _hecho(clave: str, mensaje: str) -> None:
    """Tras un cambio: refresca datos y listas, avisa y vuelve a dibujar."""
    for k in ('live_data', 'importar_listas'):
        st.session_state.pop(k, None)
    st.session_state[f'{clave}_version'] = st.session_state.get(f'{clave}_version', 0) + 1
    st.session_state['editar_aviso'] = mensaje
    st.rerun()


def _aviso() -> None:
    """Espacio FIJO para mensajes al inicio de la pantalla. Si el mensaje se insertara en medio,
    todo lo de abajo se correría una posición y, mientras Streamlit recarga, se verían los
    campos y botones duplicados."""
    st.session_state['_editar_slot'] = slot = st.empty()
    if msg := st.session_state.pop('editar_aviso', None):
        slot.success(msg)


def _error(mensaje: str) -> None:
    st.session_state['_editar_slot'].error(mensaje)


def _intentar(clave: str, fn, *args, ok: str) -> None:
    try:
        fn(*args)
    except E.EdicionError as e:
        _error(str(e))
    else:
        _hecho(clave, ok)


def _confirmar_y_eliminar(clave: str, texto: str, boton: str, fn, *args, ok: str) -> None:
    """Casilla de confirmación + botón de eliminar (si algo lo usa, la base lo impide con un mensaje claro)."""
    seguro = st.checkbox(texto, key=f'{clave}_seguro')
    if st.button(boton, disabled=not seguro, key=f'{clave}_eliminar', icon=':material/delete:'):
        _intentar(clave.split('_')[0], fn, *args, ok=ok)


# ================================================================ Compras → Boletas
def render_boletas() -> None:
    _aviso()
    token = get_access_token()
    editor = puede_editar()
    try:
        compras = E.listar_compras(token)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer las compras. {e}')
        return
    if compras.empty:
        vacio('Aún no hay compras registradas.')
        return
    st.caption('Elige una boleta para ver sus productos. ' + (
        'Puedes corregirla o eliminarla; los totales se recalculan solos.' if editor else
        'Puedes confirmar lo que llegó (cantidad recibida y observación).'))

    c1, c2, c3 = st.columns([2, 1, 1])
    buscar = c1.text_input('Buscar', placeholder='Proveedor, N° o RUT', key='boletas_buscar')
    estado = c2.selectbox('Pago', ['Todos', 'Pendiente', 'Pagado'], key='boletas_pago')
    recep = c3.selectbox('Recepción', ['Todas', 'Completa', 'Con diferencias'], key='boletas_recep')
    x = compras
    if buscar.strip():
        b = P.clave(buscar)
        x = x[x.apply(lambda r: b in P.clave(f"{r.proveedor} {r.folio} {r.rut_proveedor}"), axis=1)]
    if estado != 'Todos':
        x = x[x.estado_pago == P.ESTADOS_PAGO[estado]]
    if recep != 'Todas':
        x = x[x.estado_recepcion == ('COMPLETA' if recep == 'Completa' else 'CON_DIFERENCIAS')]
    if x.empty:
        vacio('Ninguna boleta coincide con el filtro.')
        return

    etiquetas = {int(r.id_compra): f"{_fecha(r.fecha_emision)} · {r.proveedor} · {TIPOS.get(r.tipo_documento, r.tipo_documento)} "
                                    f"N° {r.folio} · {_clp(r.monto_total)}" for r in x.itertuples()}
    id_compra = st.selectbox(f'Boleta ({len(x)})', list(etiquetas), format_func=etiquetas.get, key='boletas_sel')
    compra = compras.set_index('id_compra').loc[id_compra]
    try:
        lineas = E.lineas_compra(token, id_compra)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer los productos. {e}')
        return
    v = st.session_state.get('boleta_version', 0)
    if editor:
        _editar_compra(token, id_compra, compra, lineas, f'{id_compra}_{v}')
    else:
        _recepcion(token, compra, lineas, f'{id_compra}_{v}')


def _resumen_compra(compra) -> None:
    con_iva = compra.tipo_documento in P.TIPOS_CON_IVA
    st.markdown(
        f"**{compra.proveedor}** ({compra.rut_proveedor}) · {TIPOS.get(compra.tipo_documento)} N° {compra.folio} · "
        f"emitida {_fecha(compra.fecha_emision)} · {ESTADOS.get(compra.estado_pago, compra.estado_pago)} · "
        f"Recepción: {'completa' if compra.estado_recepcion == 'COMPLETA' else 'con diferencias'}  \n"
        + (f"Neto {_clp(compra.monto_neto)} · IVA {_clp(compra.monto_iva)} · **Total {_clp(compra.monto_total)}**"
           if con_iva else f"**Total {_clp(compra.monto_total)}** (sin desglose de IVA)")
        + (' · cargada por planilla (carga N° ' + str(int(compra.id_carga)) + ')' if not pd.isna(compra.id_carga) else ''))


def _etiqueta_precio(tipo: str) -> str:
    if tipo in ('FACTURA', 'GUIA_DESPACHO'):
        return 'Precio unitario (neto)'
    if tipo == 'BOLETA':
        return 'Precio unitario (con IVA)'
    return 'Precio unitario'


def _editar_compra(token: str, id_compra: int, compra, lineas: pd.DataFrame, k: str) -> None:
    _resumen_compra(compra)
    try:
        listas = P.cargar_listas(token)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer las listas. {e}')
        return
    tipo = compra.tipo_documento
    section('Datos del documento', 'El proveedor y el tipo no se cambian: si están mal, elimina la compra y vuelve a cargarla.')
    c1, c2, c3 = st.columns(3)
    folio = c1.text_input('N° Boleta/Factura', value=str(compra.folio), max_chars=30, key=f'bol_folio_{k}',
                          help='En "Sin documento" puedes dejar el N° automático.')
    emision = c2.date_input('Fecha de emisión *', value=_d(compra.fecha_emision), format='DD-MM-YYYY', key=f'bol_emision_{k}')
    venc = c3.date_input('Fecha de vencimiento', value=_d(compra.fecha_vencimiento),
                         format='DD-MM-YYYY', key=f'bol_venc_{k}')
    c1, c2, c3 = st.columns(3)
    estado = c1.selectbox('Estado de pago', list(P.ESTADOS_PAGO), index=list(P.ESTADOS_PAGO.values()).index(compra.estado_pago),
                          key=f'bol_estado_{k}')
    pagado = estado == 'Pagado'
    fecha_pago = c2.date_input('Fecha de pago', value=_d(compra.fecha_pago),
                               format='DD-MM-YYYY', disabled=not pagado, key=f'bol_pago_{k}',
                               help='Solo si está Pagado. Vacía = la fecha de emisión.')
    medios = list(listas.medios_pago)
    if isinstance(compra.medio_pago, str) and compra.medio_pago not in medios:
        medios.append(compra.medio_pago)                         # medio desactivado: se conserva
    medio = c3.selectbox('Medio de pago', medios, index=medios.index(compra.medio_pago) if compra.medio_pago in medios else None,
                         placeholder='Opcional', key=f'bol_medio_{k}')
    obs = st.text_input('Observación', value=compra.observacion if isinstance(compra.observacion, str) else '',
                        max_chars=500, key=f'bol_obs_{k}')

    section('Productos', 'Corrige cantidades y precios, agrega filas o selecciónalas y bórralas con la papelera.')
    nombres = {r['cod']: r['nombre'] for r in listas.ing_info.values()}
    activos = sorted(r['nombre'] for r in listas.ing_info.values() if r['activo'] and not r['con_receta'])
    opciones_ing = sorted(set(activos) | set(lineas.ingrediente.dropna()))
    por_nombre = {r['nombre']: r['cod'] for r in listas.ing_info.values()}
    unidades = sorted(set(listas.unidades) | set(lineas.cod_unidad.dropna()))
    vista = lineas[['id_detalle', 'ingrediente', 'cod_unidad', 'cantidad_facturada', 'precio_unitario',
                    'cantidad_recibida', 'observacion']].reset_index(drop=True)
    editado = st.data_editor(
        vista, num_rows='dynamic', hide_index=True, use_container_width=True, key=f'bol_lineas_{k}', placeholder='',
        column_config={
            'id_detalle': None,
            'ingrediente': st.column_config.SelectboxColumn('Ingrediente', options=opciones_ing, required=True),
            'cod_unidad': st.column_config.SelectboxColumn('Unidad de compra', options=unidades, required=True),
            'cantidad_facturada': st.column_config.NumberColumn('Cantidad facturada', min_value=0.001, format='%.3f'),
            'precio_unitario': st.column_config.NumberColumn(_etiqueta_precio(tipo), min_value=0, format='localized'),
            'cantidad_recibida': st.column_config.NumberColumn('Cantidad recibida', min_value=0, format='%.3f',
                                                               help='Vacía = llegó lo facturado.'),
            'observacion': st.column_config.TextColumn('Observación', max_chars=500),
        })
    filas = editado.dropna(how='all', subset=['ingrediente', 'cod_unidad', 'cantidad_facturada', 'precio_unitario'])
    t = P.calcular_total(tipo, P.iva_incluido(tipo, None),
                         list(zip(pd.to_numeric(filas.cantidad_facturada, errors='coerce'),
                                  pd.to_numeric(filas.precio_unitario, errors='coerce'))), listas.iva)
    st.markdown((f"**Calculado:** Neto {_clp(t['neto'])} · IVA {_clp(t['iva'])} · **Total {_clp(t['total'])}**"
                 if tipo in P.TIPOS_CON_IVA else f"**Calculado:** Total {_clp(t['total'])}")
                + ' — compáralo con el documento')

    originales = lineas.set_index('id_detalle')
    nuevas = []
    for r in filas.to_dict('records'):
        id_det = r.get('id_detalle')
        id_det = None if P._vacio(id_det) else int(id_det)
        cod = por_nombre.get(r.get('ingrediente'))
        # Si en una fila existente se cambió el ingrediente o la unidad, se reemplaza esa línea
        if id_det is not None and (cod != originales.at[id_det, 'cod_ingrediente']
                                   or r.get('cod_unidad') != originales.at[id_det, 'cod_unidad']):
            id_det = None
        nuevas.append({**r, 'id_detalle': id_det, 'cod_ingrediente': cod,
                       'ingrediente': r.get('ingrediente') or nombres.get(cod)})

    b1, _ = st.columns([1, 3])
    if b1.button('Guardar cambios', type='primary', icon=':material/save:', key=f'bol_guardar_{k}'):
        cab = {'folio': folio, 'fecha_emision': emision, 'fecha_vencimiento': venc,
               'estado_pago': P.ESTADOS_PAGO[estado], 'fecha_pago': fecha_pago if pagado else None,
               'medio_pago': medio, 'observacion': obs}
        try:
            res = E.guardar_compra(token, id_compra, cab, nuevas)
        except E.EdicionError as e:
            _error(str(e))
        else:
            _hecho('boleta', f"Compra guardada. Total {_clp(res.get('total'))}.")

    with st.expander('Eliminar esta compra', icon=':material/delete:'):
        st.caption('Se borran la compra y todos sus productos (el stock deja de contarlos). Queda en la auditoría.')
        _confirmar_y_eliminar(f'boleta_{k}', 'Sí, eliminar esta compra y sus productos.', 'Eliminar compra',
                              E.eliminar_compra, token, id_compra, ok='Compra eliminada.')


def _recepcion(token: str, compra, lineas: pd.DataFrame, k: str) -> None:
    _resumen_compra(compra)
    section('Productos', 'Corrige la cantidad recibida si llegó menos (o más) de lo facturado y deja una observación.')
    vista = lineas[['id_detalle', 'ingrediente', 'cod_unidad', 'cantidad_facturada', 'cantidad_recibida',
                    'estado_linea', 'observacion']].reset_index(drop=True)
    editado = st.data_editor(
        vista, hide_index=True, use_container_width=True, key=f'rec_lineas_{k}', placeholder='',
        disabled=['ingrediente', 'cod_unidad', 'cantidad_facturada', 'estado_linea'],
        column_config={
            'id_detalle': None,
            'ingrediente': 'Ingrediente', 'cod_unidad': 'Unidad', 'estado_linea': 'Estado',
            'cantidad_facturada': st.column_config.NumberColumn('Facturada', format='%.3f'),
            'cantidad_recibida': st.column_config.NumberColumn('Recibida', min_value=0, format='%.3f', required=True),
            'observacion': st.column_config.TextColumn('Observación', max_chars=500),
        })
    cambios = []
    for antes, ahora in zip(vista.to_dict('records'), editado.to_dict('records')):
        obs_a, obs_n = (antes['observacion'] or ''), (ahora['observacion'] or '')
        if ahora['cantidad_recibida'] != antes['cantidad_recibida'] or obs_a != obs_n:
            cambios.append({'id_detalle': antes['id_detalle'], 'cantidad_recibida': ahora['cantidad_recibida'],
                            'observacion': obs_n or None})
    if st.button('Confirmar recepción', type='primary', disabled=not cambios, key=f'rec_guardar_{k}',
                 icon=':material/inventory:', help=None if cambios else 'No hay cambios.'):
        try:
            n = E.confirmar_recepcion(token, cambios)
        except E.EdicionError as e:
            _error(str(e))
        else:
            _hecho('boleta', f'Recepción guardada ({n} producto(s)).')


# ================================================================ Proveedores → Administrar
def render_proveedores() -> None:
    _aviso()
    if not puede_editar():
        vacio('Solo el Gerente o el Administrador pueden editar proveedores.')
        return
    token = get_access_token()
    try:
        prov = E.listar_proveedores(token)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer los proveedores. {e}')
        return
    if prov.empty:
        vacio('Aún no hay proveedores. Cárgalos desde Importación de datos.')
        return
    st.caption('El RUT no se cambia. Un proveedor con compras no se elimina: se desactiva y deja de aparecer en las listas.')
    etiquetas = {r.rut_proveedor: f"{r.nombre} · {r.rut_proveedor}" + ('' if r.activo else ' (desactivado)')
                 for r in prov.itertuples()}
    rut = st.selectbox('Proveedor', list(etiquetas), format_func=etiquetas.get, key='prov_sel')
    p = prov.set_index('rut_proveedor').loc[rut]
    k = f"{rut}_{st.session_state.get('prov_version', 0)}"
    val = lambda c: p[c] if isinstance(p[c], str) else ''          # noqa: E731
    with st.form(f'prov_form_{k}'):
        c1, c2 = st.columns(2)
        datos = {
            'nombre': c1.text_input('Nombre *', value=val('nombre'), max_chars=120, key=f'prov_nombre_{k}'),
            'giro': c2.text_input('Giro (actividad según SII)', value=val('giro'), max_chars=120, key=f'prov_giro_{k}'),
            'contacto': c1.text_input('Persona de contacto', value=val('contacto'), max_chars=100, key=f'prov_contacto_{k}'),
            'telefono': c2.text_input('Teléfono', value=val('telefono'), max_chars=20, key=f'prov_telefono_{k}'),
            'email': c1.text_input('Email', value=val('email'), max_chars=120, key=f'prov_email_{k}'),
            'direccion': c2.text_input('Dirección', value=val('direccion'), max_chars=150, key=f'prov_direccion_{k}'),
        }
        if st.form_submit_button('Guardar cambios', type='primary', icon=':material/save:'):
            _intentar('prov', E.guardar_proveedor, token, rut, datos, ok='Proveedor guardado.')
    c1, c2 = st.columns(2)
    with c1:
        if p.activo:
            if st.button('Desactivar', key=f'prov_act_{k}', icon=':material/block:',
                         help='Deja de aparecer en las listas para nuevas compras; sus compras se conservan.'):
                _intentar('prov', E.activar_proveedor, token, rut, False, ok='Proveedor desactivado.')
        elif st.button('Reactivar', key=f'prov_act_{k}', icon=':material/check_circle:'):
            _intentar('prov', E.activar_proveedor, token, rut, True, ok='Proveedor reactivado.')
    with c2, st.expander('Eliminar proveedor', icon=':material/delete:'):
        _confirmar_y_eliminar(f'prov_{k}', 'Sí, eliminar este proveedor.', 'Eliminar proveedor',
                              E.eliminar_proveedor, token, rut, ok='Proveedor eliminado.')


# ================================================================ Inventario → Ingredientes
def render_ingredientes() -> None:
    _aviso()
    if not puede_editar():
        vacio('Solo el Gerente o el Administrador pueden editar ingredientes.')
        return
    token = get_access_token()
    try:
        ing = E.listar_ingredientes(token)
        categorias = C.listar_categorias(token).nombre.tolist()
        unidades = C.listar_unidades(token)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer los ingredientes. {e}')
        return
    if ing.empty:
        vacio('Aún no hay ingredientes. Cárgalos desde Importación de datos.')
        return
    st.caption('La unidad de stock solo se cambia si el ingrediente aún no tiene compras, recetas, conteos ni equivalencias. '
               'Un ingrediente en uso no se elimina: se desactiva.')
    etiquetas = {r.cod_ingrediente: r.nombre + ('' if r.activo else ' (desactivado)') for r in ing.itertuples()}
    cod = st.selectbox('Ingrediente', list(etiquetas), format_func=etiquetas.get, key='ing_sel')
    i = ing.set_index('cod_ingrediente').loc[cod]
    k = f"{cod}_{st.session_state.get('ing_version', 0)}"
    en_uso = E.ingrediente_en_uso(token, cod)
    con_receta = isinstance(i.cod_receta, str)
    medidas = unidades.loc[unidades.tipo != 'empaque', 'cod_unidad'].tolist() if 'tipo' in unidades else unidades.cod_unidad.tolist()
    if i.cod_unidad not in medidas:
        medidas.append(i.cod_unidad)
    cats = list(categorias)
    if isinstance(i.categoria, str) and i.categoria not in cats:
        cats.append(i.categoria)
    with st.form(f'ing_form_{k}'):
        c1, c2 = st.columns(2)
        datos = {
            'nombre': c1.text_input('Nombre *', value=i.nombre, max_chars=100, key=f'ing_nombre_{k}'),
            'categoria': c2.selectbox('Categoría', cats, index=cats.index(i.categoria) if i.categoria in cats else None,
                                      placeholder='Sin categoría', key=f'ing_categoria_{k}'),
            'cod_unidad': c1.selectbox('Unidad de stock', medidas, index=medidas.index(i.cod_unidad), disabled=en_uso, key=f'ing_unidad_{k}',
                                       help='No se puede cambiar: ya tiene compras, recetas, conteos o equivalencias.'
                                       if en_uso else 'La unidad en que se lleva el stock.'),
            'stock_minimo': c2.number_input('Stock mínimo', min_value=0.0, value=float(i.stock_minimo or 0), step=1.0,
                                            format='%.3f', key=f'ing_minimo_{k}'),
            'es_elaborado': c1.selectbox('¿Se prepara en cocina? (Sí/No)', ['No', 'Sí'], index=1 if i.es_elaborado else 0,
                                         disabled=con_receta, key=f'ing_elaborado_{k}',
                                         help='Tiene receta: siempre se prepara en cocina.' if con_receta else
                                         'Sí solo para preparaciones propias (salsas, masas, caldos).') == 'Sí',
        }
        if st.form_submit_button('Guardar cambios', type='primary', icon=':material/save:'):
            if en_uso:
                datos.pop('cod_unidad')
            _intentar('ing', E.guardar_ingrediente, token, cod, datos, ok='Ingrediente guardado.')
    c1, c2 = st.columns(2)
    with c1:
        if i.activo:
            if st.button('Desactivar', key=f'ing_act_{k}', icon=':material/block:',
                         help='Deja de aparecer en las listas para nuevas compras; su historial se conserva.'):
                _intentar('ing', E.activar_ingrediente, token, cod, False, ok='Ingrediente desactivado.')
        elif st.button('Reactivar', key=f'ing_act_{k}', icon=':material/check_circle:'):
            _intentar('ing', E.activar_ingrediente, token, cod, True, ok='Ingrediente reactivado.')
    with c2, st.expander('Eliminar ingrediente', icon=':material/delete:'):
        _confirmar_y_eliminar(f'ing_{k}', 'Sí, eliminar este ingrediente.', 'Eliminar ingrediente',
                              E.eliminar_ingrediente, token, cod, ok='Ingrediente eliminado.')
