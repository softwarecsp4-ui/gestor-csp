"""Página Recetas: costo, food cost y porciones disponibles de cada producto de la carta,
detalle de una receta y carga de recetas con la plantilla Excel."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from src import db, recetas as R
from src.auth import get_access_token, get_current_user
from src.periodo import barra
from src.ui import cards, heading, section, subtitulo, vacio

ROLES = ('Gerente', 'Administrador')
TIPO = {'PLATO': 'Plato', 'REVENTA': 'Reventa', 'SIN_COSTEO': 'Sin costeo'}
POCAS = 5
MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _clp(n) -> str:
    return '-' if n is None or pd.isna(n) else ('-' if n < 0 else '') + '$' + f'{abs(round(float(n))):,}'.replace(',', '.')


def _cant(x) -> str:
    if x is None or pd.isna(x):
        return '-'
    s = f'{float(x):,.3f}'.rstrip('0').rstrip('.')
    return s.replace(',', '§').replace('.', ',').replace('§', '.')


def _falta_migracion(e: Exception) -> bool:
    return getattr(e, 'codigo', None) in ('PGRST205', '42P01') or 'Could not find the table' in str(e) \
        or 'v_porciones_disponibles' in str(e)


def render(start: date, end: date) -> None:
    def importar():
        if st.button('Importar', key='importar_desde_recetas', icon=':material/upload_file:'):
            # Cambiar la clave vuelve a crear las pestañas con "Cargar recetas" abierta
            n, _ = st.session_state.get('recetas_tabs', (0, None))
            st.session_state.recetas_tabs = (n + 1, 'Cargar recetas')
            st.rerun()
    heading('Recetas', 'Costo, food cost y porciones que alcanzan con el stock de cada producto de la carta.',
            importar if get_current_user().get('rol') in ROLES else None)
    st.session_state['_recetas_slot'] = slot = st.empty()
    if aviso := st.session_state.pop('recetas_aviso', None):
        (slot.success if aviso[0] == 'ok' else slot.error)(aviso[1])
    start, end = barra('recetas')
    if get_current_user().get('rol') in ROLES:
        n, inicial = st.session_state.get('recetas_tabs', (0, None))
        t_platos, t_cargar = st.tabs(['Platos', 'Cargar recetas'], key=f'recetas_tabs_{n}', default=inicial,
                                     on_change='rerun')
        if t_cargar.open is not False:
            with t_cargar:
                _cargar(get_access_token())
    else:
        t_platos = st.container()
    if getattr(t_platos, 'open', None) is not False:
        with t_platos:
            _platos(get_access_token(), start, end)


# ================================================================ platos
def _platos(token: str, start: date, end: date) -> None:
    try:
        df = R.tabla_carta(token, start, end)
        meta = R.meta_food_cost(token)
    except db.SupabaseError as e:
        if _falta_migracion(e):
            st.warning('Falta aplicar la migración rev11 en la base (archivo "migracion_rev11_recetas.sql").')
        else:
            st.error(f'No se pudieron leer las recetas. {e}')
        return
    if df.empty:
        vacio('Aún no hay carta: impórtala desde FUDO en Importación de datos → Desde FUDO.')
        return

    activos = df[df.activo.astype(bool)]
    platos = activos[activos.tipo == 'PLATO']
    ok = activos[activos.food_cost.notna()]
    pond = ok[ok.vendidos > 0]
    fc = (pond.costo * pond.vendidos).sum() / (pond.precio_neto * pond.vendidos).sum() * 100 if not pond.empty \
        else (ok.food_cost.mean() if not ok.empty else None)
    sobre = int((ok.food_cost > meta).sum())
    pocas = activos[activos.porciones.notna() & (activos.porciones <= POCAS)]
    cards([
        ('Platos con receta', f'{int(platos.tiene_receta.sum())} de {len(platos)}', 'Platos activos de la carta',
         'good' if len(platos) and platos.tiene_receta.all() else 'warn', 'doc'),
        ('Food cost', '-' if fc is None or pd.isna(fc) else f'{fc:.1f}%'.replace('.', ','),
         'Ponderado por lo vendido en el período' if not pond.empty else 'Promedio de los productos con costo',
         'warn' if fc is not None and not pd.isna(fc) and fc > meta else 'good', 'target'),
        ('Sobre la meta', sobre, f'Food cost mayor a {meta:g}%'.replace('.', ','), 'warn' if sobre else 'good', 'alert'),
        ('Pocas porciones', len(pocas), f'Alcanza para {POCAS} o menos con el stock', 'warn' if len(pocas) else 'good',
         'stock'),
    ])

    section('Productos de la carta', 'Busca un producto o filtra por categoría o estado.')
    c1, c2, c3 = st.columns([3, 2, 3])
    buscar = c1.text_input('Buscar producto', key='recetas_buscar', placeholder='Ej. lomo')
    cats = ['Todas'] + sorted(activos.categoria.dropna().unique())
    cat = c2.selectbox('Categoría', cats, key='recetas_cat')
    estado = c3.segmented_control('Estado', ['Todos', 'OK', 'Sin receta', 'Falta costo', 'Sin costeo'],
                                  default='Todos', key='recetas_estado')
    inactivos = st.checkbox('Mostrar productos inactivos en FUDO', key='recetas_inactivos')
    v = df if inactivos else activos
    if buscar:
        v = v[v.nombre.str.contains(buscar, case=False, na=False, regex=False)]
    if cat != 'Todas':
        v = v[v.categoria == cat]
    if estado and estado != 'Todos':
        v = v[v.estado == estado]
    v = v.sort_values(['categoria', 'nombre'])
    st.caption(f'{len(v)} producto(s). Precio con IVA; costo, food cost y margen sobre el precio neto (sin IVA), '
               f'con el último precio de compra. Meta de food cost: {meta:g}%. Porciones: cada producto por separado '
               '(si dos platos usan el mismo ingrediente, el stock se cuenta para cada uno).')
    st.dataframe(pd.DataFrame({
        'Categoría': v.categoria, 'Producto': v.nombre, 'Tipo': v.tipo.map(TIPO),
        'Precio': v.precio_venta.map(_clp), 'Costo': v.costo.map(_clp),
        'Food cost': v.food_cost.map(lambda x: '-' if pd.isna(x) else f'{x:.1f} %'.replace('.', ',')),
        'Margen': v.margen.map(_clp),
        'Porciones': v.porciones.map(lambda x: '-' if pd.isna(x) else f'{int(x)}'),
        'Limita': v.ingrediente_limitante.where(v.porciones.notna()).fillna('-'),
        'Vendidos': v.vendidos, 'Estado': v.estado}),
        hide_index=True, use_container_width=True, height=420,
        column_config={'Food cost': st.column_config.TextColumn('Food cost', help='Costo ÷ precio neto. Meta: '
                                                                f'{meta:g} % o menos.'.replace('.', ',')),
                       'Porciones': st.column_config.TextColumn('Porciones',
                                                                help='Cuántas alcanzan con el stock actual.'),
                       'Vendidos': st.column_config.NumberColumn('Vendidos', format='%g',
                                                                 help='Unidades vendidas en el período.')})
    if (v.estado == 'Falta costo').any():
        st.caption('**Falta costo**: algún ingrediente aún no tiene compras registradas (o le falta una equivalencia), '
                   'así que el costo no se puede calcular completo.')

    con = v[v.tiene_receta & (v.tipo == 'PLATO')]
    if con.empty:
        return
    section('Detalle de una receta', 'Ingredientes de una porción y lo que cuesta cada uno.')
    cod = st.selectbox('Plato', con.cod_producto, format_func=dict(zip(con.cod_producto, con.nombre)).get,
                       key='recetas_detalle_sel')
    try:
        d = R.detalle_receta(token, cod)
    except db.SupabaseError as e:
        st.error(f'No se pudo leer la receta. {e}')
        return
    if d.empty:
        vacio('Este plato aún no tiene ingredientes.')
        return
    st.dataframe(pd.DataFrame({
        'Ingrediente': d.nombre + d.es_elaborado.map(lambda x: ' (preparación)' if x else ''),
        'Cantidad': d.cantidad.map(_cant), 'Unidad': d.cod_unidad, 'Costo': d.costo.map(_clp)}),
        hide_index=True, use_container_width=True)
    fila = df.set_index('cod_producto').loc[cod]
    st.caption(f'Costo de la porción: {_clp(fila.costo)} · Precio neto: {_clp(fila.precio_neto)}'
               + (f' · Food cost: {fila.food_cost:.1f}%'.replace('.', ',') if pd.notna(fila.food_cost) else ''))


# ================================================================ cargar recetas
def _cargar(token: str) -> None:
    try:
        d = R.cargar_datos(token)
    except db.SupabaseError as e:
        st.error(f'No se pudieron leer los datos de referencia. {e}')
        return
    if d.platos.empty:
        vacio('Aún no hay platos en la carta: impórtala desde FUDO en Importación de datos → Desde FUDO.')
        return
    ver = st.session_state.get('recetas_version', 0)

    section('1 · Descargar la plantilla', 'Una hoja por categoría de la carta, con los platos ya escritos.')
    cats = R.categorias_carta(d)
    con = R._con_receta(d)
    p = d.platos[d.platos.activo.astype(bool)].assign(categoria=lambda x: x.categoria.fillna('Sin categoría'))
    sin = p[~p.cod_receta.isin(con)]
    elegidas = st.multiselect('Categorías', cats, default=cats, key='recetas_cats',
                              help='Elige solo las que vas a completar ahora para que el archivo sea más corto.')
    incluir = st.checkbox('Incluir también los platos que ya tienen receta (para corregirlas)', key='recetas_incluir')
    n = len(p[p.categoria.isin(elegidas)]) if incluir else len(sin[sin.categoria.isin(elegidas)])
    st.caption(f'{len(p) - len(sin)} de {len(p)} platos activos ya tienen receta. La plantilla traerá {n} plato(s).')
    if elegidas and n:
        st.download_button('Descargar plantilla de recetas', R.generar_plantilla(d, elegidas, incluir),
                           file_name=f'plantilla_recetas_{date.today():%Y%m%d}.xlsx', mime=MIME_XLSX,
                           icon=':material/download:', key='recetas_descargar')
    elif elegidas:
        st.success('Todos los platos de esas categorías ya tienen receta. Marca la casilla de arriba para corregirlas.')

    section('2 · Subir la plantilla completa', 'Se revisa todo antes de guardar.')
    subido = st.file_uploader('Plantilla de recetas', type=['xlsx'], key=f'recetas_archivo_{ver}',
                              on_change=lambda: st.session_state.pop('recetas_leida', None))
    if subido is not None:
        contenido = subido.getvalue()
        previo = st.session_state.get('recetas_leida')
        if previo is None or previo[0] != (subido.name, len(contenido)):
            try:
                lectura = R.leer_plantilla(contenido, d)
            except R.RecetaError as e:
                lectura = e
            st.session_state.recetas_leida = ((subido.name, len(contenido)), lectura)
    if (leida := st.session_state.get('recetas_leida')) is None:
        return
    nombre, lectura = leida[0][0], leida[1]
    if isinstance(lectura, R.RecetaError):
        st.error(str(lectura))
        return
    _vista_previa(token, nombre, lectura, con)


def _vista_previa(token: str, nombre: str, lec: R.Lectura, con: set[str]) -> None:
    for a in lec.avisos:
        st.warning(a)
    if lec.errores:
        st.error(f'Hay {len(lec.errores)} problema(s). Corrígelos en el Excel y vuelve a subirlo; no se guardó nada.')
        st.dataframe(pd.DataFrame(lec.errores).rename(columns={'hoja': 'Hoja', 'fila': 'Fila', 'columna': 'Columna',
                                                               'mensaje': 'Problema'}),
                     hide_index=True, use_container_width=True)
    reemplaza = sum(1 for x in lec.platos if x['cod_receta'] in con)
    cards([
        ('Platos', len(lec.platos), f'{reemplaza} reemplazan su receta anterior' if reemplaza else 'Todos nuevos', '', 'doc'),
        ('Preparaciones', len(lec.preparaciones), 'Salsas y bases', '', 'stock'),
        ('Ingredientes nuevos', len(lec.ingredientes), 'Se crean al cargar', '', 'chart'),
    ])
    if lec.platos:
        subtitulo('Platos')
        st.dataframe(pd.DataFrame({
            'Categoría': [x['categoria'] for x in lec.platos], 'Plato': [x['nombre'] for x in lec.platos],
            'Ingredientes': [', '.join(f"{l['nombre']} {_cant(l['cantidad'])} {l['cod_unidad']}" for l in x['lineas'])
                             for x in lec.platos],
            'Receta': ['Reemplaza la anterior' if x['cod_receta'] in con else 'Nueva' for x in lec.platos]}),
            hide_index=True, use_container_width=True)
    if lec.preparaciones:
        subtitulo('Preparaciones')
        st.dataframe(pd.DataFrame({
            'Preparación': [x['nombre'] for x in lec.preparaciones],
            'Rinde': [f"{_cant(x['rendimiento'])} {x['cod_unidad']}" if x.get('rendimiento') else '-' for x in lec.preparaciones],
            'Cómo': ['Indicado en la plantilla' if x['rinde'] else 'Estimado: suma de lo que lleva la olla'
                     for x in lec.preparaciones],
            'Ingredientes': [len(x['lineas']) for x in lec.preparaciones]}),
            hide_index=True, use_container_width=True)
    if st.button('Cargar recetas', type='primary', icon=':material/upload:', disabled=bool(lec.errores),
                 key=f"recetas_cargar_{st.session_state.get('recetas_version', 0)}"):
        try:
            res = R.cargar(token, lec, nombre)
        except R.RecetaError as e:
            with st.session_state['_recetas_slot'].container():
                st.error(str(e))
            return
        partes = [f"{res['platos']} plato(s)"]
        if res.get('preparaciones'):
            partes.append(f"{res['preparaciones']} preparación(es)")
        if res.get('ingredientes'):
            partes.append(f"{res['ingredientes']} ingrediente(s) nuevo(s)")
        st.session_state.recetas_aviso = ('ok', f"Recetas cargadas (carga N° {res['id_carga']}): " + ', '.join(partes) + '.')
        st.session_state.recetas_version = st.session_state.get('recetas_version', 0) + 1
        for k in ('recetas_leida', 'live_data'):
            st.session_state.pop(k, None)
        st.rerun()
