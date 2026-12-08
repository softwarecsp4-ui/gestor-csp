"""Importación de datos → Desde FUDO: carta (productos.xlsx), ventas del día (ventas.xlsx)
y vínculo de los nombres de FUDO que aún no están en la carta."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from src import db, fudo as F
from src.ui import cards, section, vacio

CREAR = '➕ Crear con el mismo nombre'
ETIQUETA = F.TIPOS
CODIGO = {v: k for k, v in ETIQUETA.items()}


def _clp(n) -> str:
    return '-' if n is None or pd.isna(n) else F._clp(float(n))


def _avisar(tipo: str, texto: str) -> None:
    st.session_state.importar_aviso = (tipo, texto)
    for k in ('live_data', 'importar_listas', 'fudo_archivo_leido'):
        st.session_state.pop(k, None)
    st.session_state.fudo_version = st.session_state.get('fudo_version', 0) + 1      # vacía el cargador
    st.rerun()


def _error(e: F.FudoError) -> None:
    with st.session_state['_importar_slot'].container():
        st.error(str(e))
        if e.errores:
            _tabla_errores(e.errores)


def _tabla_errores(errores: list[dict]) -> None:
    st.dataframe(pd.DataFrame(errores).rename(columns={'hoja': 'Hoja', 'fila': 'Fila', 'columna': 'Columna',
                                                       'mensaje': 'Problema'}),
                 hide_index=True, use_container_width=True)


def render(token: str) -> None:
    ver = st.session_state.get('fudo_version', 0)
    st.caption('Sube el Excel **tal como lo exporta FUDO**, sin modificarlo: la exportación de **productos** '
               '(actualiza la carta y sus precios) o la de **ventas** (carga las ventas del día).')
    subido = st.file_uploader('Archivo de FUDO', type=['xlsx'], key=f'fudo_archivo_{ver}',
                              on_change=lambda: st.session_state.pop('fudo_archivo_leido', None))
    if subido is not None:
        contenido = subido.getvalue()
        leido = st.session_state.get('fudo_archivo_leido')
        if leido is None or leido[0] != (subido.name, len(contenido)):
            try:
                leido = ((subido.name, len(contenido)), F.leer(contenido, subido.name))
            except F.FudoError as e:
                leido = ((subido.name, len(contenido)), e)
            st.session_state.fudo_archivo_leido = leido
    if (leido := st.session_state.get('fudo_archivo_leido')) is not None:   # lo leído queda en la sesión
        archivo = leido[1]
        if isinstance(archivo, F.FudoError):
            st.error(str(archivo))
        elif archivo.errores:
            st.error(f'El archivo tiene {len(archivo.errores)} problema(s). Normalmente pasa si el Excel se editó '
                     'a mano: vuelve a exportarlo desde FUDO.')
            _tabla_errores(archivo.errores)
        elif archivo.tipo == 'carta':
            _carta(token, archivo, ver)
        else:
            _ventas(token, archivo, ver)
    _sin_vincular(token)


# ================================================================ carta
def _carta(token: str, archivo: F.Archivo, ver: int) -> None:
    section('Carta desde FUDO', f'Archivo de productos "{archivo.nombre}".')
    try:
        carta = F.carta_actual(token)
        alias = db.select(token, 'producto_alias', ['nombre_normalizado', 'cod_producto'])
        ings = F.ingredientes_base(token)
    except db.SupabaseError as e:
        st.error(f'No se pudo leer la carta actual. {e}')
        return
    comp = F.comparar_carta(archivo.datos['productos'], carta, alias)
    nuevos = int((comp.estado == 'Nuevo').sum())
    cambios = int(((comp.estado != 'Nuevo') & (comp.estado != 'Sin cambios')).sum())
    cards([
        ('Productos en el archivo', len(comp), f'{int(comp.activo.sum())} activos en FUDO', '', 'doc'),
        ('Nuevos', nuevos, 'Se agregan a la carta', 'good' if nuevos else '', 'chart'),
        ('Con cambios', cambios, 'Precio, nombre, categoría o estado', 'warn' if cambios else '', 'alert'),
        ('Sin cambios', len(comp) - nuevos - cambios, 'Ya están al día', '', 'stock'),
    ])
    st.markdown('**Revisa el tipo de cada producto** (puedes cambiarlo en la columna *Tipo*):')
    st.caption('**Plato:** descuenta stock según su receta (las recetas se cargan después). · '
               '**Reventa:** se compra listo y cada venta descuenta 1 unidad de su ingrediente (ej. bebidas en lata). · '
               '**Sin costeo:** no descuenta stock (ej. Menú del Día, o "Jugos", cuyo sabor viene aparte).')

    por_cod = dict(zip(ings.cod_ingrediente, ings.nombre)) if not ings.empty else {}
    por_norm = dict(zip(ings.nombre_normalizado, ings.nombre)) if not ings.empty else {}
    a_cod = {v: k for k, v in por_cod.items()}

    def ing_inicial(r):
        if r['tipo'] != 'REVENTA':
            return None
        if r['cod_ingrediente'] and r['cod_ingrediente'] in por_cod:
            return por_cod[r['cod_ingrediente']]
        return por_norm.get(r['nombre_normalizado'], CREAR)

    orden = comp.assign(_o=comp.estado.map(lambda s: 0 if s == 'Nuevo' else (2 if s == 'Sin cambios' else 1)))
    orden = orden.sort_values(['_o', 'categoria', 'nombre']).reset_index(drop=True)
    vista = pd.DataFrame({
        'Producto': orden.nombre, 'Categoría': orden.categoria, 'Precio': orden.precio.map(_clp),
        'Activo': orden.activo.astype(bool), 'Cambio': orden.estado,
        'Tipo': orden.tipo.map(ETIQUETA),
        'Ingrediente (reventa)': [ing_inicial(r) for r in orden.to_dict('records')],
    })
    editado = st.data_editor(
        vista, key=f'fudo_carta_{ver}', hide_index=True, use_container_width=True, height=480,
        disabled=['Producto', 'Categoría', 'Precio', 'Activo', 'Cambio'],
        column_config={
            'Tipo': st.column_config.SelectboxColumn('Tipo', options=list(ETIQUETA.values()), required=True),
            'Ingrediente (reventa)': st.column_config.SelectboxColumn(
                'Ingrediente (reventa)', options=[CREAR] + sorted(por_cod.values()),
                help='Solo para Reventa: el ingrediente que se descuenta. "Crear" agrega uno nuevo en unidades (UN).'),
        })
    revisada = orden.copy()
    revisada['tipo'] = editado['Tipo'].map(CODIGO)
    sel = editado['Ingrediente (reventa)']
    revisada['cod_ingrediente'] = [a_cod.get(x) if t == 'REVENTA' and x and x != CREAR else None
                                   for t, x in zip(revisada.tipo, sel)]
    crear = int(((revisada.tipo == 'REVENTA') & revisada.cod_ingrediente.isna()
                 & ~revisada.nombre_normalizado.isin(por_norm)).sum())
    platos = int((revisada.tipo == 'PLATO').sum())
    st.caption(f'Al cargar: {platos} plato(s) quedan listos para su receta'
               + (f' · se crearán {crear} ingrediente(s) de reventa' if crear else '') + '.')
    if st.button('Cargar carta', type='primary', icon=':material/upload:', key=f'fudo_cargar_carta_{ver}'):
        try:
            res = F.cargar_carta(token, archivo, revisada)
        except F.FudoError as e:
            _error(e)
            return
        partes = [f"{res['nuevos']} producto(s) nuevo(s)", f"{res['actualizados']} actualizado(s)"]
        if res.get('precios'):
            partes.append(f"{res['precios']} cambio(s) de precio (quedan en el historial)")
        if res.get('ingredientes'):
            partes.append(f"{res['ingredientes']} ingrediente(s) de reventa creado(s)")
        _avisar('ok', f"Carta cargada (carga N° {res['id_carga']}): " + ', '.join(partes) + '.')


# ================================================================ ventas
def _ventas(token: str, archivo: F.Archivo, ver: int) -> None:
    v = archivo.datos['ventas']
    lin = archivo.datos['lineas']
    mods = archivo.datos['modificadores']
    dias = sorted(set(v.fecha))
    section('Ventas desde FUDO', f'Archivo de ventas "{archivo.nombre}".')
    for a in archivo.avisos:
        st.warning(a)
    validas = v[~v.estado.str.lower().str.startswith(('cancel', 'anul'))]
    activos = lin[~lin.cancelada.astype(bool)] if not lin.empty else lin
    periodo = (dias[0].strftime('%d-%m-%Y') if len(dias) == 1
               else f"{dias[0].strftime('%d-%m-%Y')} al {dias[-1].strftime('%d-%m-%Y')}")
    cards([
        ('Período', periodo, f'{len(dias)} día(s)', '', 'doc'),
        ('Ventas', len(v), f'{len(v) - len(validas)} cancelada(s)' if len(v) != len(validas) else 'Ninguna cancelada', '', 'sales'),
        ('Total vendido', _clp(validas.total.sum()), 'Con IVA, sin propinas', 'good', 'wallet'),
        ('Productos vendidos', F._clp(activos.cantidad.sum()).replace('$', '') if not activos.empty else '0',
         'Sin contar líneas canceladas', '', 'chart'),
    ])

    try:
        alias = db.select(token, 'producto_alias', ['nombre_normalizado'])
        ocupados = F.dias_cargados(token, dias)
    except db.SupabaseError as e:
        st.error(f'No se pudo revisar lo ya cargado. {e}')
        return
    nombres = pd.concat([lin.get('producto_normalizado', pd.Series(dtype=object)),
                         mods.get('modificador_normalizado', pd.Series(dtype=object))]).dropna().unique()
    conocidos = set(alias.nombre_normalizado) if not alias.empty else set()
    nuevos = sorted(n for n in nombres if n not in conocidos)
    if nuevos:
        ejemplos = ', '.join(f'"{n}"' for n in nuevos[:5]) + ('…' if len(nuevos) > 5 else '')
        st.info(f'{len(nuevos)} producto(s) del archivo aún no están en la carta ({ejemplos}). Se cargan igual y '
                'aparecen abajo en **Productos sin vincular**. Si cambiaste la carta en FUDO, importa primero la '
                'exportación de productos.', icon=':material/link_off:')

    reemplazar = False
    if not ocupados.empty:
        detalle = ', '.join(f"{f.strftime('%d-%m-%Y')} ({n} ventas)" for f, n in zip(ocupados.fecha, ocupados.ventas))
        st.warning(f'Ya hay ventas cargadas de: {detalle}. Si continúas, **se reemplazan esos días completos** con '
                   'lo que trae este archivo (útil si exportaste antes del cierre o se corrigió una venta en FUDO).')
        reemplazar = st.checkbox('Sí, reemplazar esos días con este archivo', key=f'fudo_reemplazar_{ver}')

    with st.expander(f'Ver las {len(v)} ventas del archivo'):
        st.dataframe(pd.DataFrame({
            'Id FUDO': v.id_venta, 'Fecha': pd.to_datetime(v.fecha).dt.strftime('%d-%m-%Y'),
            'Hora': pd.to_datetime(v.fecha_hora_creacion).dt.strftime('%H:%M'), 'Tipo': v.tipo_venta,
            'Mesa': v.mesa, 'Estado': v.estado, 'Total': v.total.map(_clp)}),
            hide_index=True, use_container_width=True)

    bloqueado = not ocupados.empty and not reemplazar
    if st.button('Cargar ventas', type='primary', icon=':material/upload:', key=f'fudo_cargar_ventas_{ver}',
                 disabled=bloqueado, help='Confirma el reemplazo de los días ya cargados.' if bloqueado else None):
        try:
            res = F.cargar_ventas(token, archivo, reemplazar)
        except F.FudoError as e:
            _error(e)
            return
        texto = f"Ventas cargadas (carga N° {res['id_carga']}): {res['ventas']} venta(s) del {periodo}"
        if res.get('reemplazadas'):
            texto += f", reemplazando {res['reemplazadas']} venta(s) que ya estaban"
        _avisar('ok', texto + '. Si fue un error, puedes revertirla en "Cargas anteriores".')


# ================================================================ sin vincular
def _sin_vincular(token: str) -> None:
    section('Productos sin vincular', 'Nombres vendidos en FUDO que la app aún no reconoce como producto de la carta.')
    try:
        pend = F.sin_vincular(token)
        carta = F.carta_actual(token)
    except db.SupabaseError as e:
        st.error(f'No se pudo leer la lista. {e}')
        return
    if pend.empty:
        st.success('Todos los productos vendidos están vinculados a la carta.', icon=':material/link:')
        return
    if carta.empty:
        vacio('Primero importa la carta (exportación de productos de FUDO) para poder vincularlos.')
        return
    st.caption('Elige a qué producto de la carta corresponde cada nombre y guarda. Las ventas de ese nombre, '
               'también las antiguas, pasan a descontar stock y a sumar en los indicadores.')
    nombres = dict(zip(carta.cod_producto, carta.nombre))
    opciones = {F.clave(n): c for c, n in nombres.items()}
    vista = pd.DataFrame({
        'Nombre en FUDO': pend.nombre_fudo,
        'Origen': pend.origen_item.map({'PRODUCTO': 'Producto', 'MODIFICADOR': 'Modificador'}),
        'Vendidos': pd.to_numeric(pend.cantidad_vendida, errors='coerce'),
        'Vincular con': [nombres.get(F.sugerencia(n, opciones)) for n in pend.nombre_fudo],
    })
    st.caption(f'{len(pend)} nombre(s) pendiente(s). Las sugerencias son por nombre parecido: revísalas.')
    ver = st.session_state.get('fudo_version', 0)
    editado = st.data_editor(
        vista, key=f'fudo_vincular_{ver}', hide_index=True, use_container_width=True,
        disabled=['Nombre en FUDO', 'Origen', 'Vendidos'],
        column_config={'Vincular con': st.column_config.SelectboxColumn(
            'Vincular con', options=sorted(nombres.values()), help='Producto de la carta (vacío = dejar pendiente).'),
            'Vendidos': st.column_config.NumberColumn('Vendidos', format='%g')})
    a_cod = {n: c for c, n in nombres.items()}
    items = [{'nombre_fudo': f, 'nombre_normalizado': n, 'cod_producto': a_cod[x]}
             for f, n, x in zip(pend.nombre_fudo, pend.nombre_normalizado, editado['Vincular con']) if x in a_cod]
    if st.button(f'Guardar vínculos ({len(items)})', icon=':material/link:', key=f'fudo_vincular_btn_{ver}',
                 disabled=not items):
        try:
            n = F.vincular(token, items)
        except F.FudoError as e:
            _error(e)
            return
        _avisar('ok', f'{n} nombre(s) vinculado(s) a la carta.')
