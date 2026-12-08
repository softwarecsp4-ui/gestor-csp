"""Importación de datos: plantillas Excel multi-módulo.

1. Se eligen los módulos (uno o varios) → una sola plantilla con una hoja por módulo.
2. Se llena en Excel (descargando la plantilla vacía) o aquí mismo, en grillas.
   También se puede subir un Excel ya lleno: sus hojas pasan a las grillas.
3. Vista previa con los problemas encontrados, "Descargar Excel" y "Cargar a la base"
   (todo o nada, en una sola transacción de la base).
4. Cargas anteriores: historial y reversión de una carga completa.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from src import db, importador, plantillas as P
from src.auth import get_access_token, require_role
from src.ui import heading, section, subtitulo, vacio

ROLES_CARGA = ['Gerente', 'Administrador']
MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
AYUDA_GRILLA = ('Las columnas con lista se despliegan al hacer clic en la celda. Para borrar una fila, '
                'marca la casilla a su izquierda y pulsa el ícono de basurero (o la tecla Supr). '
                'Las filas vacías se ignoran.')


# ---------------------------------------------------------------- Datos de la base
def _listas(token: str) -> P.Listas:
    """Catálogos de la base (se guardan en la sesión; se refrescan al cambiar un catálogo)."""
    if 'importar_listas' not in st.session_state:
        st.session_state.importar_listas = P.cargar_listas(token)
    return st.session_state.importar_listas


# ---------------------------------------------------------------- Estado de las grillas
def _tipar(modulo: str, df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in P.MODULOS[modulo].columnas:
        if c.clave not in df:
            df[c.clave] = None
        if c.tipo == 'fecha':
            df[c.clave] = pd.to_datetime(df[c.clave], errors='coerce')
        elif c.tipo == 'numero':
            df[c.clave] = pd.to_numeric(df[c.clave], errors='coerce')
        else:
            df[c.clave] = df[c.clave].astype('object').where(df[c.clave].notna(), None)
    return df[[c.clave for c in P.MODULOS[modulo].columnas]].reset_index(drop=True)


def _base(modulo: str) -> pd.DataFrame:
    """Datos con que se inicializa la grilla (cambia solo al agregar boletas o vaciar)."""
    bases = st.session_state.setdefault('importar_base', {})
    if modulo not in bases:
        bases[modulo] = P.vacio(modulo)
    return _tipar(modulo, bases[modulo])


def _version(modulo: str) -> int:
    return st.session_state.setdefault('importar_version', {}).get(modulo, 0)


def _reemplazar_base(modulo: str, df: pd.DataFrame) -> None:
    st.session_state.setdefault('importar_base', {})[modulo] = _tipar(modulo, df)
    versiones = st.session_state.setdefault('importar_version', {})
    versiones[modulo] = versiones.get(modulo, 0) + 1          # reinicia la grilla


def _actual(modulo: str) -> pd.DataFrame:
    """Lo que hay hoy en la grilla (incluye las ediciones del usuario)."""
    return st.session_state.setdefault('importar_actual', {}).get(modulo, _base(modulo))


def _con_datos(df: pd.DataFrame) -> pd.DataFrame:
    """Quita las filas totalmente vacías que deja la grilla (el "No" por defecto no cuenta)."""
    if df.empty:
        return df
    vacias = df.apply(lambda r: all(P._vacio(v) or (k == 'es_elaborado' and v == 'No')
                                    for k, v in r.items()), axis=1)
    return df.loc[~vacias].reset_index(drop=True)


# ---------------------------------------------------------------- Grillas
def _opciones(c: P.Columna, listas: P.Listas, extra: dict) -> list[str]:
    if c.opciones:
        return list(c.opciones)
    valores = listas.valores(c.lista)
    nuevos = [v for v in extra.get(c.lista, []) if v not in valores]
    return valores + nuevos


def _config_columnas(modulo: str, listas: P.Listas, extra: dict) -> dict:
    cfg = {}
    for c in P.MODULOS[modulo].columnas:
        etiqueta = c.etiqueta + (' *' if c.obligatoria else '')
        if c.tipo == 'fecha':
            cfg[c.clave] = st.column_config.DateColumn(etiqueta, format='DD-MM-YYYY', help=c.ayuda)
        elif c.tipo == 'numero':
            minimo = 0.001 if c.rango == 'positivo' else 0
            cfg[c.clave] = st.column_config.NumberColumn(etiqueta, min_value=minimo, help=c.ayuda, format='%g')
        elif c.lista:
            cfg[c.clave] = st.column_config.SelectboxColumn(
                etiqueta, options=_opciones(c, listas, extra), help=c.ayuda, default=c.defecto)
        else:
            cfg[c.clave] = st.column_config.TextColumn(etiqueta, help=c.ayuda, max_chars=c.largo)
    return cfg


def _grilla(modulo: str, listas: P.Listas, extra: dict) -> None:
    editado = st.data_editor(
        _base(modulo), key=f'importar_grilla_{modulo}_{_version(modulo)}', num_rows='dynamic',
        hide_index=True, use_container_width=True, placeholder='',
        column_config=_config_columnas(modulo, listas, extra))
    st.session_state.setdefault('importar_actual', {})[modulo] = editado


def _extra(modulos: list[str]) -> dict:
    """Proveedores e ingredientes que se están agregando en sus pestañas (para las listas)."""
    extra = {'proveedores': [], 'ingredientes': []}
    if 'proveedores' in modulos:
        df = _con_datos(_actual('proveedores'))
        for r in df.to_dict('records'):
            if not P._vacio(r.get('rut_proveedor')):
                rut = P.normalizar_rut(str(r['rut_proveedor']))
                extra['proveedores'].append(P.etiqueta_proveedor(rut, r.get('nombre') or '(nuevo)'))
    if 'ingredientes' in modulos:
        df = _con_datos(_actual('ingredientes'))
        extra['ingredientes'] = [str(v).strip() for v in df.get('nombre', []) if not P._vacio(v)]
    return extra


def _boleta(listas: P.Listas, extra: dict) -> None:
    """Agregar una boleta: cabecera una vez + sus productos → filas de la hoja Compras."""
    n = st.session_state.get('importar_n_boletas', 0)          # cambia → formulario limpio
    k = lambda nombre: f'boleta_{nombre}_{n}'                  # noqa: E731
    with st.expander('➕ Agregar una boleta / factura', expanded=_con_datos(_actual('compras')).empty):
        c1, c2, c3 = st.columns([2, 1, 1])
        proveedor = c1.selectbox('Proveedor *', _opciones(P.COMPRAS.columna('rut_proveedor'), listas, extra),
                                 index=None, placeholder='Elige el proveedor', key=k('prov'),
                                 help='Si es nuevo, agrégalo primero en la pestaña Proveedores.')
        tipo = c2.selectbox('Tipo de documento *', list(P.TIPOS_DOCUMENTO), key=k('tipo'))
        folio = c3.text_input('N° Boleta/Factura', max_chars=30, key=k('folio'),
                              help='Vacío solo si es "Sin documento" (se genera solo).')
        c1, c2, c3, c4, c5 = st.columns(5)
        emision = c1.date_input('Fecha de emisión *', format='DD-MM-YYYY', value=None, key=k('emision'))
        vence = c2.date_input('Vencimiento', format='DD-MM-YYYY', value=None, key=k('vence'),
                              min_value=emision, help='Hasta cuándo hay plazo para pagar.')
        estado = c3.selectbox('Estado de pago', list(P.ESTADOS_PAGO), key=k('estado'))
        pagado = estado == 'Pagado'
        fecha_pago = c4.date_input('Fecha de pago', format='DD-MM-YYYY', value=None, key=k('pago'),
                                   disabled=not pagado,
                                   help='Solo si está Pagado. Vacía = la fecha de emisión.')
        medio = c5.selectbox('Medio de pago', listas.medios_pago, index=None, key=k('medio'),
                             placeholder='Opcional')
        codigo_tipo = P.TIPOS_DOCUMENTO[tipo]
        c1, c2, _ = st.columns([1, 1, 2])
        if codigo_tipo in ('FACTURA', 'GUIA_DESPACHO'):
            con_iva = c1.selectbox('¿Precios incluyen IVA?', ['No', 'Sí'], key=k(f'iva_{codigo_tipo}'),
                                   help='Las facturas muestran precios NETOS (No). Elige Sí solo si esta factura '
                                        'muestra los precios con IVA: se convierten a neto al cargar.')
        elif codigo_tipo == 'BOLETA':
            con_iva = c1.selectbox('¿Precios incluyen IVA?', ['Sí'], disabled=True, key=k('iva_boleta'),
                                   help='Las boletas siempre muestran los precios con IVA.')
        else:
            con_iva = None
            c1.caption('Sin desglose de IVA: se registra lo pagado.')
        total_doc = c2.number_input('Total del documento', min_value=0.0, value=None, step=1.0, format='%.0f',
                                    key=k('total'), placeholder='Opcional',
                                    help='El total impreso en la boleta/factura, para compararlo con lo calculado.')
        subtitulo('Productos de la boleta')
        st.caption(AYUDA_GRILLA)
        columnas = ['ingrediente', 'cod_unidad', 'cantidad_facturada', 'precio_unitario',
                    'cantidad_recibida', 'observacion']
        cfg = {c: v for c, v in _config_columnas('compras', listas, extra).items() if c in columnas}
        lineas = st.data_editor(_tipar('compras', P.vacio('compras'))[columnas], num_rows='dynamic',
                                hide_index=True, use_container_width=True, column_config=cfg,
                                placeholder='', key=k('lineas'))
        con_datos = _con_datos(lineas)
        if not con_datos.empty:
            t = P.calcular_total(codigo_tipo, P.iva_incluido(codigo_tipo, P.SI_NO.get(con_iva)),
                                 list(zip(pd.to_numeric(con_datos.cantidad_facturada, errors='coerce'),
                                          pd.to_numeric(con_datos.precio_unitario, errors='coerce'))), listas.iva)
            texto = (f"**Calculado:** Neto {_clp(t['neto'])} · IVA {_clp(t['iva'])} · **Total {_clp(t['total'])}**"
                     if codigo_tipo in P.TIPOS_CON_IVA else f"**Calculado:** Total {_clp(t['total'])}")
            if total_doc is not None:
                dif = t['total'] - total_doc
                texto += (' — coincide con el documento ✅' if abs(dif) <= 10 else
                          f' — ⚠️ difiere del documento ({_clp(total_doc)}) en {_clp(dif)}: revisa cantidades y precios')
            else:
                texto += ' — compáralo con el total del documento'
            st.markdown(texto)
        if st.button('Agregar boleta a la planilla', type='primary', key=k('agregar')):
            lineas = _con_datos(lineas)
            if not proveedor or not emision or lineas.empty:
                st.warning('Indica proveedor, fecha de emisión y al menos un producto.')
                return
            cabecera = {'rut_proveedor': proveedor, 'tipo_documento': tipo,
                        'folio': folio.strip() or None, 'fecha_emision': emision, 'fecha_vencimiento': vence,
                        'estado_pago': estado, 'fecha_pago': (fecha_pago or emision) if pagado else None,
                        'medio_pago': medio, 'precios_con_iva': con_iva, 'total_documento': total_doc}
            nuevas = lineas.assign(**cabecera)
            _reemplazar_base('compras', pd.concat([_con_datos(_actual('compras')), nuevas], ignore_index=True))
            st.session_state.importar_n_boletas = n + 1
            st.toast(f'Boleta agregada ({len(nuevas)} productos).', icon=':material/check:')
            st.rerun()


# ---------------------------------------------------------------- Vista previa
def _vista_previa(modulos: list[str], listas: P.Listas) -> tuple[dict, list[dict]]:
    """Devuelve ({modulo: datos con su columna _fila}, datos normalizados, errores)."""
    datos = {}
    for m in modulos:
        df = _con_datos(_actual(m))
        if not df.empty:
            datos[m] = _tipar(m, df).assign(_fila=range(P.PRIMERA_FILA, P.PRIMERA_FILA + len(df)))
    norm, errores = P.revisar(datos, listas)
    return datos, norm, errores


# ---------------------------------------------------------------- Subir un Excel lleno
def _al_subir() -> None:
    """Callback del cargador de archivos: pasa las hojas del Excel a las grillas."""
    archivo = st.session_state.get('importar_archivo')
    if archivo is None:
        return
    contenido = archivo.getvalue()
    try:
        hojas = P.leer_excel(contenido)
    except ValueError as e:
        st.session_state.importar_aviso = ('error', str(e))
        return
    if not hojas:
        st.session_state.importar_aviso = ('error', 'El archivo no tiene filas con datos.')
        return
    for m, df in hojas.items():
        _reemplazar_base(m, df.drop(columns='_fila'))
        st.session_state.setdefault('importar_actual', {}).pop(m, None)
    st.session_state.importar_modulos = [m for m in P.MODULOS if m in hojas]
    st.session_state.importar_origen = {'archivo': archivo.name, 'hash': importador.huella(contenido)}
    filas = sum(len(d) for d in hojas.values())
    st.session_state.importar_aviso = ('ok', f'Se leyeron {filas} fila(s) de "{archivo.name}". Revísalas en la vista previa.')


def _limpiar_planilla(modulos: list[str]) -> None:
    for m in modulos:
        _reemplazar_base(m, P.vacio(m))
        st.session_state.setdefault('importar_actual', {}).pop(m, None)
    for k in ('importar_origen', 'importar_listas', 'live_data'):
        st.session_state.pop(k, None)


def _cargar(token: str, orden: list[str], datos: dict) -> None:
    origen = st.session_state.get('importar_origen') or {'archivo': 'Planilla llenada en la app', 'hash': None}
    try:
        with st.spinner('Cargando a la base…'):
            res = importador.cargar(token, datos, origen['archivo'], origen['hash'])
    except importador.ImportacionError as e:
        with st.session_state['_importar_slot'].container():
            st.error(str(e))
            if e.errores:
                st.dataframe(pd.DataFrame(e.errores).rename(columns={'hoja': 'Hoja', 'fila': 'Fila', 'columna': 'Columna',
                                                                     'mensaje': 'Problema'}),
                             hide_index=True, use_container_width=True)
        return
    partes = [f"{res[k]} {t}" for k, t in (('proveedores', 'proveedor(es)'), ('ingredientes', 'ingrediente(s)'),
                                            ('equivalencias', 'equivalencia(s)'), ('compras', 'compra(s)'),
                                            ('lineas', 'producto(s) comprados')) if res.get(k)]
    _limpiar_planilla(orden)
    st.session_state.importar_aviso = ('ok', f"Carga N° {res['id_carga']} lista: " + ', '.join(partes) +
                                       '. Si fue un error, puedes revertirla en "Cargas anteriores".')
    st.rerun()


# ---------------------------------------------------------------- Cargas anteriores
REVERSIBLES = ('COMPRAS', 'INGREDIENTES', 'PROVEEDORES', 'LIBRO_COMPLETO', 'FUDO_VENTAS')
TIPOS = {'LIBRO_COMPLETO': 'Varias hojas', 'COMPRAS': 'Compras', 'INGREDIENTES': 'Ingredientes',
         'PROVEEDORES': 'Proveedores', 'FUDO_VENTAS': 'Ventas FUDO', 'CARTA': 'Carta FUDO'}


def _historial(token: str) -> None:
    st.caption('Cada carga queda registrada. Revertir borra todo lo que esa carga creó; no se puede si sus '
               'proveedores o ingredientes ya se usan en otros registros.')
    try:
        cargas = importador.listar_cargas(token)
    except db.SupabaseError as e:
        st.error(f'No se pudo leer el historial. {e}')
        return
    if cargas.empty:
        vacio('Aún no hay cargas.')
        return
    vista = pd.DataFrame({
        'N°': cargas.id_carga, 'Fecha': cargas.creado_en.dt.strftime('%d-%m-%Y %H:%M'),
        'Tipo': cargas.tipo_planilla.map(TIPOS).fillna(cargas.tipo_planilla), 'Archivo': cargas.nombre_archivo,
        'Filas': cargas.filas_insertadas, 'Estado': cargas.estado.str.capitalize(), 'Cargado por': cargas.cargado_por})
    st.dataframe(vista, hide_index=True, use_container_width=True)
    reversibles = cargas.loc[(cargas.estado == 'COMPLETADA') & cargas.tipo_planilla.isin(REVERSIBLES)]
    if reversibles.empty:
        return
    subtitulo('Revertir una carga')
    c1, c2 = st.columns([2, 1])
    id_carga = c1.selectbox('Carga', reversibles.id_carga, key='importar_revertir_sel',
                            format_func=lambda i: f"N° {i} · {reversibles.set_index('id_carga').nombre_archivo[i]}")
    es_fudo = reversibles.set_index('id_carga').tipo_planilla[id_carga] == 'FUDO_VENTAS'
    seguro = c1.checkbox('Entiendo que se borrarán las ventas de FUDO de esa carga.' if es_fudo else
                         'Entiendo que se borrarán los proveedores, ingredientes y compras creados por esa carga.',
                         key=f'importar_revertir_ok_{id_carga}')
    if c2.button('Revertir carga', disabled=not seguro, key='importar_revertir_btn', icon=':material/undo:'):
        try:
            res = importador.revertir(token, id_carga)
        except importador.ImportacionError as e:
            st.session_state['_importar_slot'].error(str(e))
            return
        for k in ('importar_listas', 'live_data'):
            st.session_state.pop(k, None)
        st.session_state.importar_aviso = ('ok', f"Carga N° {id_carga} revertida: se borraron {res.get('ventas', 0)} venta(s) de FUDO."
                                           if es_fudo else f"Carga N° {id_carga} revertida: se borraron {res['compras']} "
                                           f"compra(s), {res['ingredientes']} ingrediente(s) y {res['proveedores']} proveedor(es).")
        st.rerun()


def _tabla_con_errores(modulo: str, df: pd.DataFrame, errores: list[dict]) -> None:
    mod = P.MODULOS[modulo]
    vista = df.rename(columns={c.clave: c.etiqueta for c in mod.columnas})
    for c in mod.columnas:
        if c.tipo == 'fecha':
            vista[c.etiqueta] = pd.to_datetime(vista[c.etiqueta], errors='coerce').dt.strftime('%d-%m-%Y')
    # Todo como texto: celdas vacías y números mezclados no se pueden mostrar en una misma columna
    vista = vista.apply(lambda col: col.map(
        lambda v: '' if P._vacio(v) else (f'{v:,.3f}'.rstrip('0').rstrip('.').replace(',', 'X').replace('.', ',').replace('X', '.')
                                           if isinstance(v, float) else str(v))))
    vista.index = range(P.PRIMERA_FILA, P.PRIMERA_FILA + len(vista))
    marcadas = {(e['fila'], e['columna']) for e in errores if e['hoja'] == mod.hoja}

    def estilo(col):
        return ['background-color: #F9D7DE' if (fila, col.name) in marcadas else '' for fila in col.index]
    st.dataframe(vista.style.apply(estilo, axis=0), use_container_width=True)


def _clp(n) -> str:
    return ('-' if n < 0 else '') + '$' + f'{abs(round(n)):,}'.replace(',', '.')


def _totales(compras: pd.DataFrame, listas: P.Listas) -> None:
    """Totales calculados por documento, para compararlos con el papel."""
    t = P.totales(compras, listas.iva)
    if t.empty:
        return
    nombres = {r.split(' · ')[0]: r.split(' · ', 1)[1] for r in listas.proveedores if ' · ' in r}
    tipos = {v: k for k, v in P.TIPOS_DOCUMENTO.items()}
    vista = pd.DataFrame({
        'Proveedor': [nombres.get(r, r) for r in t.rut_proveedor],
        'Tipo': t.tipo_documento.map(tipos), 'N°': t.folio, 'Productos': t.productos,
        'Neto': t.neto.map(_clp), 'IVA': t.iva.map(_clp), 'Total calculado': t.total.map(_clp),
        'Total del documento': t.total_documento.map(lambda v: '' if v is None or pd.isna(v) else _clp(v)),
        'Diferencia': t.diferencia.map(lambda v: '' if v is None or pd.isna(v) else ('✅ ' if abs(v) <= 10 else '⚠️ ') + _clp(v)),
    })
    st.markdown(f'**Totales por documento** ({len(t)}) · compáralos con el total impreso en cada boleta o factura')
    st.dataframe(vista, hide_index=True, use_container_width=True)


def render():
    require_role(ROLES_CARGA)
    heading('Importación de datos', 'Plantillas Excel (compras, ingredientes y proveedores) y archivos de FUDO (carta y ventas).')
    token = get_access_token()
    # Espacio FIJO para mensajes: insertarlos en medio corre la pantalla y, mientras recarga,
    # se ven los elementos duplicados.
    st.session_state['_importar_slot'] = slot = st.empty()
    if aviso := st.session_state.pop('importar_aviso', None):
        (slot.success if aviso[0] == 'ok' else slot.error)(aviso[1])
    n, inicial = st.session_state.get('importar_tabs', (0, None))
    nueva, fudo, anteriores = st.tabs(['Nueva carga', 'Desde FUDO', 'Cargas anteriores'],
                                      key=f'importar_tabs_{n}', default=inicial)
    with anteriores:
        _historial(token)
    with nueva:
        _nueva_carga(token)
    with fudo:
        from views.fudo import render as render_fudo
        render_fudo(token)


def _nueva_carga(token: str) -> None:
    try:
        listas = _listas(token)
    except db.SupabaseError as e:
        if getattr(e, 'codigo', None) in ('PGRST205', '42P01') or 'Could not find the table' in str(e):
            st.warning('Falta aplicar la migración rev6 en la base (archivo "migracion_rev6_catalogos.sql").')
        else:
            st.error(f'No se pudieron leer los datos de referencia. {e}')
        return

    st.file_uploader('¿Ya tienes la planilla llena en Excel? Súbela aquí', type=['xlsx'], key='importar_archivo',
                     on_change=_al_subir, help='Se leen sus hojas y pasan a la vista previa para revisarlas antes de cargar.')
    modulos = st.multiselect(
        '¿Qué vas a cargar?', list(P.MODULOS), format_func=P.NOMBRES.get, key='importar_modulos',
        placeholder='Elige uno o varios módulos',
        help='Se arma una sola plantilla con una hoja por módulo.')
    if not modulos:
        vacio('Elige uno o varios módulos para armar la plantilla.')
        return
    orden = [m for m in P.MODULOS if m in modulos]

    section('1 · Plantilla', 'Descárgala vacía para llenarla en Excel, o llénala aquí abajo.')
    st.download_button('Descargar plantilla vacía', P.generar_excel(orden, listas=listas),
                       file_name=_nombre_archivo(orden, vacia=True), icon=':material/download:', mime=MIME_XLSX)

    section('2 · Llenar en la app', 'Las columnas con * son obligatorias.')
    st.markdown('<div class="csp-solo-movil csp-aviso-movil">En el celular, desliza las tablas hacia el lado para ver '
                'todas las columnas. Para cargas grandes es más cómodo usar la planilla Excel desde un computador.</div>',
                unsafe_allow_html=True)
    extra = _extra(orden)
    for tab, m in zip(st.tabs([P.MODULOS[m].hoja for m in orden]), orden):
        with tab:
            st.caption(P.MODULOS[m].ayuda)
            if m == 'compras':
                _boleta(listas, extra)
                st.markdown('**Filas de la hoja Compras** (puedes corregirlas aquí)')
            st.caption(AYUDA_GRILLA)
            _grilla(m, listas, extra)
            if not _con_datos(_actual(m)).empty and st.button('Vaciar esta hoja', key=f'importar_vaciar_{m}'):
                _reemplazar_base(m, P.vacio(m))
                st.rerun()

    section('3 · Vista previa', 'Revisa que todo esté en orden antes de descargar o cargar.')
    datos, norm, errores = _vista_previa(orden, listas)
    if not datos:
        vacio('Aún no hay datos en la planilla.')
        return
    filas = sum(len(d) for d in datos.values())
    if errores:
        st.error(f'Hay {len(errores)} problema(s) en {filas} fila(s). Corrígelos antes de cargar; '
                 'las celdas marcadas en rojo muestran dónde.')
        st.dataframe(pd.DataFrame(errores).rename(columns={'hoja': 'Hoja', 'fila': 'Fila', 'columna': 'Columna',
                                                           'mensaje': 'Problema'}),
                     hide_index=True, use_container_width=True)
    else:
        st.success(f'{filas} fila(s) revisadas: sin problemas.')
    if 'compras' in norm:
        _totales(norm['compras'], listas)
    for m in [m for m in orden if m in datos]:
        st.markdown(f'**{P.MODULOS[m].hoja}** · {len(datos[m])} fila(s) · la fila 4 es la primera fila de datos')
        _tabla_con_errores(m, datos[m].drop(columns='_fila'), errores)

    sin_fila = {m: d.drop(columns='_fila') for m, d in datos.items()}
    c1, c2 = st.columns(2)
    c1.download_button('Descargar Excel', P.generar_excel(orden, sin_fila, listas),
                       file_name=_nombre_archivo(orden), icon=':material/download:', use_container_width=True,
                       mime=MIME_XLSX)
    if c2.button('Cargar a la base', type='primary', disabled=bool(errores), use_container_width=True,
                 icon=':material/upload:', key='importar_cargar',
                 help='Corrige los problemas para habilitarlo.' if errores else
                 'Se carga todo o nada; queda en "Cargas anteriores" y se puede revertir.'):
        _cargar(token, orden, datos)


def _nombre_archivo(modulos: list[str], vacia: bool = False) -> str:
    partes = '_'.join(P.MODULOS[m].hoja.lower() for m in modulos)
    return f"{'plantilla' if vacia else 'carga'}_{partes}_{date.today():%Y%m%d}.xlsx"


def ir_a_importar(modulo: str | None, key: str, pestana: str | None = None) -> None:
    """Botón para los módulos: lleva a Importación con ese módulo marcado
    (o directo a una pestaña, p. ej. 'Desde FUDO' para las ventas)."""
    if st.button('Importar', key=key, icon=':material/upload_file:'):
        if modulo:
            st.session_state.importar_modulos = [modulo]
        if pestana:
            n, _ = st.session_state.get('importar_tabs', (0, None))
            st.session_state.importar_tabs = (n + 1, pestana)
        st.session_state.nav_page = 'Importación de datos'
        st.rerun()
