"""Indicadores del día a día en cada módulo y "Ajustar stock" en Inventario.

- Compras → Resumen: compras del período, por pagar, vencidas, por vencer y recepciones
  con diferencias; tabla de cuentas por pagar (la más urgente primero).
- Inventario → Stock: stock de hoy con su estado, ajuste de stock (Gerente y
  Administrador) e historial de ajustes.
- Proveedores → Resumen: compras del período y deuda por proveedor.

Los KPIs de gestión (food cost, márgenes, etc.) van en el Dashboard (Data Studio).
"""
from __future__ import annotations

import zlib
from datetime import date

import pandas as pd
import streamlit as st

from src import db, indicadores as I, inventario as INV
from src.auth import get_access_token, get_current_user
from src.ui import cards, section, subtitulo, vacio

ROLES = ('Gerente', 'Administrador')
MINIMO = date(2020, 1, 1)


def _clp(n) -> str:
    if n is None or pd.isna(n):
        return '-'
    return ('-' if n < 0 else '') + '$' + f'{abs(round(float(n))):,}'.replace(',', '.')


def _cant(x) -> str:
    """Cantidad con coma decimal y sin ceros de más: 7,5 · 1.250 · 0."""
    if x is None or pd.isna(x):
        return '-'
    s = f'{float(x):,.3f}'.rstrip('0').rstrip('.')
    return s.replace(',', '§').replace('.', ',').replace('§', '.')


INDIVISIBLES = {'UN', 'CAJA', 'SACO', 'BAND', 'PAQ'}


def _cant_u(x, unidad) -> str:
    """Como _cant, pero las unidades que no se dividen (latas, cajas…) se muestran enteras."""
    if unidad in INDIVISIBLES and x is not None and not pd.isna(x):
        return _cant(round(float(x)))
    return _cant(x)


def _f(d, vacio: str = '-') -> str:
    return vacio if d is None or pd.isna(d) else d.strftime('%d-%m-%Y')


def _n(n: int, uno: str, varios: str) -> str:
    return f'{n} {uno if n == 1 else varios}'


def _sin_permiso_o_error(e: db.SupabaseError) -> None:
    st.error(f'No se pudieron leer los datos. {e}')


# ================================================================ Compras
def render_compras(start: date, end: date) -> None:
    try:
        c = I.compras(get_access_token(), start, end)
    except db.SupabaseError as e:
        _sin_permiso_o_error(e)
        return
    cards([
        ('Compras del período', _clp(c.total_periodo), _n(c.documentos_periodo, 'documento', 'documentos') +
         f' · {_f(start)} a {_f(end)}', '', 'wallet'),
        ('Por pagar', _clp(c.por_pagar), _n(c.docs_por_pagar, 'documento pendiente', 'documentos pendientes'),
         'warn' if c.docs_por_pagar else 'good', 'doc'),
        ('Vencidas', _clp(c.vencido), _n(c.docs_vencidos, 'documento', 'documentos') + ' con el plazo vencido',
         'bad' if c.docs_vencidos else 'good', 'alert'),
        ('Por vencer', _clp(c.por_vencer), _n(c.docs_por_vencer, 'documento', 'documentos') +
         f' en los próximos {c.dias_alerta} días', 'warn' if c.docs_por_vencer else 'good', 'alert'),
        ('Recepciones con diferencias', str(c.con_diferencias), 'Llegó menos o más de lo facturado (período)',
         'warn' if c.con_diferencias else 'good', 'stock'),
    ])

    section('Cuentas por pagar', 'Documentos pendientes de pago, el más urgente primero. '
                                 'Para marcarlos como pagados usa la pestaña Boletas.')
    cxp = c.cuentas
    if cxp.empty:
        st.success('No hay documentos pendientes de pago.')
        return
    filtro = st.segmented_control('Mostrar', ['Todas', 'Vencidas', 'Por vencer'], default='Todas', key='cxp_filtro')
    if filtro == 'Vencidas':
        cxp = cxp[cxp.situacion == 'VENCIDO']
    elif filtro == 'Por vencer':
        cxp = cxp[cxp.situacion == 'POR_VENCER']
    if cxp.empty:
        vacio('No hay documentos en esta situación.')
        return

    def plazo(d) -> str:
        if pd.isna(d):
            return '-'
        d = int(d)
        return 'Vence hoy' if d == 0 else (f'Venció hace {_n(-d, "día", "días")}' if d < 0 else f'En {_n(d, "día", "días")}')

    st.dataframe(pd.DataFrame({
        'Situación': cxp.situacion.map(I.SITUACION),
        'Proveedor': cxp.proveedor.fillna(cxp.rut_proveedor),
        'Documento': cxp.tipo_documento.map(I.TIPO_DOC).fillna(cxp.tipo_documento) + ' ' + cxp.folio.astype(str),
        'Emisión': cxp.fecha_emision.map(_f),
        'Vencimiento': cxp.fecha_vencimiento.map(_f),
        'Plazo': cxp.dias_para_vencer.map(plazo),
        'Monto': cxp.monto_total.map(_clp),
    }), hide_index=True, use_container_width=True)
    st.caption(f'{_n(len(cxp), "documento", "documentos")} · {_clp(cxp.monto_total.sum())}')


# ================================================================ Inventario → Stock
ESTADO_ICONO = {'Sin stock': '🔴 Sin stock', 'Reponer': '🟠 Reponer', 'OK': '🟢 OK', 'Inactivo': '⚪ Inactivo'}


def _aviso_stock():
    st.session_state['_stock_slot'] = slot = st.empty()       # espacio fijo: no corre la pantalla
    if msg := st.session_state.pop('stock_aviso', None):
        slot.success(msg)
    return slot


def _hecho_stock(msg: str) -> None:
    for k in ('live_data', 'importar_listas'):
        st.session_state.pop(k, None)
    st.session_state['stock_version'] = st.session_state.get('stock_version', 0) + 1
    st.session_state['stock_aviso'] = msg
    st.rerun()


def render_stock() -> None:
    slot = _aviso_stock()
    token = get_access_token()
    try:
        stock = INV.stock_actual(token)
    except db.SupabaseError as e:
        _sin_permiso_o_error(e)
        return
    k = I.inventario(stock)
    cards([
        ('Ingredientes activos', str(k.activos), 'Los que se compran (sin los elaborados con receta)', '', 'stock'),
        ('Para reponer', str(k.reponer), 'En o bajo su stock mínimo', 'warn' if k.reponer else 'good', 'alert'),
        ('Sin stock', str(k.sin_stock), 'Stock 0 o negativo', 'bad' if k.sin_stock else 'good', 'alert'),
        ('Valor del inventario', _clp(k.valor), 'Al último precio de compra', '', 'wallet'),
        ('Último ajuste', _f(k.ultimo_ajuste), f'{int(stock[stock.activo].fecha_ultimo_conteo.notna().sum())} de {k.activos} ingredientes con conteo', '', 'doc'),
    ])

    section('Stock actual')
    a, b = st.columns([2, 1])
    buscar = a.text_input('Buscar ingrediente', key='stock_buscar', placeholder='Nombre o categoría')
    solo = b.segmented_control('Mostrar', ['Todos', 'Para reponer', 'Sin stock'], default='Todos', key='stock_filtro')
    v = stock[stock.activo | stock.stock_teorico.ne(0)]
    if buscar.strip():
        q = buscar.strip().lower()
        v = v[v.nombre.str.lower().str.contains(q, regex=False) | v.categoria.fillna('').str.lower().str.contains(q, regex=False)]
    if solo == 'Para reponer':
        v = v[v.estado.isin(['Reponer', 'Sin stock'])]
    elif solo == 'Sin stock':
        v = v[v.estado == 'Sin stock']
    if v.empty:
        vacio('No hay ingredientes que mostrar.')
    else:
        st.dataframe(pd.DataFrame({
            'Estado': v.estado.map(ESTADO_ICONO),
            'Ingrediente': v.nombre, 'Categoría': v.categoria.fillna('-'), 'Unidad': v.cod_unidad,
            'Stock': [_cant_u(x, u) for x, u in zip(v.stock_teorico, v.cod_unidad)],
            'Mínimo': [_cant_u(x, u) for x, u in zip(v.stock_minimo, v.cod_unidad)],
            'Valor': v.stock_valorizado.where(v.stock_teorico > 0).map(_clp),
            'Último ajuste': v.fecha_ultimo_conteo.map(lambda d: _f(d, 'Sin conteo')),
        }), hide_index=True, use_container_width=True)
        st.caption(f'{_n(len(v), "ingrediente", "ingredientes")}. Sin ajustes, el stock parte en 0 y suma las compras '
                   'recibidas: haz un ajuste con lo que hay físicamente para partir bien.')

    if get_current_user().get('rol') in ROLES:
        _ajustar(token, slot)
    _historial(token, slot)


def _clave_editor(fecha: date, ver: int, elegidos: list[str]) -> str:
    """Clave del editor: cambia con la selección para que las filas no se mezclen al agregar o quitar ingredientes."""
    return f'ajuste_editor_{fecha}_{ver}_{zlib.crc32(",".join(elegidos).encode())}'


def _ajustar(token: str, slot) -> None:
    section('Ajustar stock', 'Busca los ingredientes que contaste y escribe cuánto hay realmente. '
                             'El sistema sigue sumando y restando desde ahí.')
    ver = st.session_state.get('stock_version', 0)
    hoy = date.today()
    a, b = st.columns([1, 2])
    fecha = a.date_input('Stock al cierre del día', value=hoy, min_value=MINIMO, max_value=hoy,
                         format='DD-MM-YYYY', key=f'ajuste_fecha_{ver}')
    b.caption('Lo que escribas es lo que había **al cerrar ese día** (después de las ventas y compras del día). '
              'Si cuentas en la mañana antes de abrir, elige el **día anterior**.')
    try:
        base = INV.stock_al(token, fecha)
    except db.SupabaseError as e:
        _sin_permiso_o_error(e)
        return
    if base.empty:
        vacio('No hay ingredientes activos para ajustar.')
        return
    nombres = dict(zip(base.cod_ingrediente, base.nombre))
    clave_sel = f'ajuste_elegidos_{ver}'
    # Lo escrito en "Stock real" se guarda por ingrediente: no se pierde al agregar o quitar otros de la tabla
    valores: dict = st.session_state.setdefault(f'ajuste_valores_{ver}', {})

    def _todos() -> None:
        st.session_state[clave_sel] = list(base.cod_ingrediente)

    c1, c2 = st.columns([4, 1], vertical_alignment='bottom')
    elegidos = c1.multiselect(
        'Ingredientes que contaste', list(base.cod_ingrediente), format_func=lambda c: nombres.get(c, c),
        key=clave_sel, placeholder='Escribe para buscar, ej. palta', select_all=False,
        help='Elige uno o varios; cada uno se agrega a la tabla de abajo. Para un conteo completo usa "Agregar todos".')
    c2.button('Agregar todos', icon=':material/playlist_add:', key=f'ajuste_todos_{ver}', on_click=_todos,
              use_container_width=True)
    if not elegidos:
        vacio('Busca y elige los ingredientes que contaste para escribir su stock real.')
        marcados = base.iloc[0:0].assign(real=pd.Series(dtype='float'))
    else:
        sel = base.set_index('cod_ingrediente').loc[elegidos].reset_index()
        editado = st.data_editor(
            pd.DataFrame({'Ingrediente': sel.nombre, 'Categoría': sel.categoria.fillna('-'), 'Unidad': sel.cod_unidad,
                          'Según el sistema': sel.stock_sistema,
                          'Stock real': pd.Series([valores.get(c) for c in sel.cod_ingrediente], dtype='float')}),
            column_config={
                'Según el sistema': st.column_config.NumberColumn(format='%.3f', help='Stock calculado al cierre del día elegido'),
                'Stock real': st.column_config.NumberColumn(min_value=0.0, step=0.001, format='%.3f',
                                                            help='Lo que hay realmente (en la unidad del ingrediente)'),
            },
            disabled=['Ingrediente', 'Categoría', 'Unidad', 'Según el sistema'],
            hide_index=True, use_container_width=True, num_rows='fixed', key=_clave_editor(fecha, ver, elegidos))
        real = pd.to_numeric(editado['Stock real'], errors='coerce')
        for cod, r in zip(sel.cod_ingrediente, real):
            if pd.isna(r):
                valores.pop(cod, None)
            else:
                valores[cod] = float(r)
        marcados = sel.assign(real=real.values)[real.notna().values]
    obs = st.text_input('Observación (opcional)', max_chars=300, key=f'ajuste_obs_{ver}',
                        placeholder='Ej. conteo de cierre de mes, se botaron tomates en mal estado…')
    if not marcados.empty:
        dif = marcados.real - marcados.stock_sistema
        resumen = ', '.join(f'{n} {"+" if d > 0 else ""}{_cant(d)} {u}' for n, d, u in
                            zip(marcados.nombre, dif, marcados.cod_unidad) if abs(d) >= 0.0005)
        st.caption(f'Vas a ajustar {_n(len(marcados), "ingrediente", "ingredientes")} al {_f(fecha)}.'
                   + (f' Diferencias: {resumen}.' if resumen else ' Sin diferencias con el sistema.'))
    if st.button('Guardar ajuste', type='primary', icon=':material/inventory:', key=f'ajuste_guardar_{ver}',
                 disabled=marcados.empty):
        try:
            n = INV.ajustar(token, fecha, dict(zip(marcados.cod_ingrediente, marcados.real)), obs)
        except INV.InventarioError as e:
            slot.error(str(e))
        else:
            _hecho_stock(f'Stock ajustado: {_n(n, "ingrediente", "ingredientes")} al {_f(fecha)}.')


def _historial(token: str, slot) -> None:
    with st.expander('Historial de ajustes', icon=':material/history:'):
        try:
            h = INV.historial(token)
        except db.SupabaseError as e:
            _sin_permiso_o_error(e)
            return
        if h.empty:
            vacio('Aún no hay ajustes ni conteos registrados.')
            return
        st.dataframe(pd.DataFrame({
            'Fecha': h.fecha.map(_f), 'Ingrediente': h.nombre, 'Unidad': h.cod_unidad,
            'Stock real': h.cantidad_contada.map(_cant), 'Según el sistema': h.cantidad_teorica.map(_cant),
            'Diferencia': h.diferencia.map(lambda d: '-' if pd.isna(d) else ('+' if d > 0 else '') + _cant(d)),
            'Responsable': h.responsable.fillna('-'), 'Observación': h.observacion.fillna(''), 'Origen': h.origen,
        }), hide_index=True, use_container_width=True)
        st.caption('Diferencia negativa = faltaba mercadería (mermas, consumo no registrado, porciones más grandes). '
                   'El primer ajuste de cada ingrediente no tiene diferencia: es su stock inicial.')
        if get_current_user().get('rol') not in ROLES:
            return
        subtitulo('Deshacer un ajuste')
        ver = st.session_state.get('stock_version', 0)
        idx = st.selectbox('Ajuste', h.index, key=f'ajuste_deshacer_sel_{ver}',
                           format_func=lambda i: f'{_f(h.fecha[i])} · {h.nombre[i]}: {_cant(h.cantidad_contada[i])} '
                                                 f'{h.cod_unidad[i]} ({h.origen[i].lower()})')
        st.caption('El stock de ese ingrediente se vuelve a calcular desde el ajuste anterior.')
        seguro = st.checkbox('Sí, deshacer este ajuste', key=f'ajuste_deshacer_ok_{ver}')
        if st.button('Deshacer ajuste', key=f'ajuste_deshacer_btn_{ver}', disabled=not seguro):
            try:
                INV.deshacer(token, h.fecha[idx], h.cod_ingrediente[idx])
            except INV.InventarioError as e:
                slot.error(str(e))
            else:
                _hecho_stock(f'Se deshizo el ajuste de {h.nombre[idx]} del {_f(h.fecha[idx])}.')


# ================================================================ Proveedores
def render_proveedores(start: date, end: date) -> None:
    try:
        p = I.proveedores(get_access_token(), start, end)
    except db.SupabaseError as e:
        _sin_permiso_o_error(e)
        return
    t = p.tabla
    cards([
        ('Proveedores activos', str(p.activos), f'De {len(t)} registrados', '', 'doc'),
        ('Con compras en el período', str(p.con_compras), f'{_f(start)} a {_f(end)}', '', 'wallet'),
        ('Proveedor principal', p.principal or '-',
         f'{p.principal_pct:.0f}% de lo comprado en el período'.replace('.', ',') if p.principal else 'Sin compras en el período',
         '', 'chart'),
        ('Deuda con proveedores', _clp(t.por_pagar.sum()), f'Vencido: {_clp(t.vencido.sum())}',
         'bad' if t.vencido.sum() > 0 else '', 'alert'),
    ])
    section('Por proveedor', 'Comprado y documentos: del período. Por pagar y vencido: a hoy.')
    if t.empty:
        vacio('Aún no hay proveedores.')
        return
    st.dataframe(pd.DataFrame({
        'Proveedor': t.nombre, 'RUT': t.rut_proveedor, 'Documentos': t.documentos, 'Comprado': t.comprado.map(_clp),
        'Por pagar': t.por_pagar.map(_clp), 'Vencido': t.vencido.map(_clp),
        'Recepciones con diferencias': t.con_diferencias, 'Teléfono': t.telefono.fillna('-'),
        'Estado': t.activo.map({True: 'Activo', False: 'Desactivado'}),
    }), hide_index=True, use_container_width=True)
