"""Importar desde FUDO: la carta (exportación de productos) y las ventas del día.

FUDO exporta dos Excel distintos:
  * Productos (productos.xlsx): hojas "Productos", "Recetas", "Subproductos",
    "Modificadores - Grupos" y "Modificadores - Productos".
  * Ventas (ventas.xlsx): hojas "Ventas", "Adiciones", "Adiciones de Modificadores",
    "Pagos", "Descuentos", "Costos de Envío", "Propinas", "Más Info" y "Productos".
leer() reconoce cuál es por sus hojas.

La carga la hace una función de la base (todo o nada): importar_carta_fudo /
importar_ventas_fudo. Los montos de FUDO son brutos (con IVA).
"""
from __future__ import annotations

import difflib
import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from src import db
from src.plantillas import clave

TIPOS = {'PLATO': 'Plato (con receta)', 'REVENTA': 'Reventa (descuenta 1 unidad)', 'SIN_COSTEO': 'Sin costeo'}
SIN_COSTEO = {'menu del dia', 'sopa menu', 'postre menu', 'bandeja'}
_ENVASE = re.compile(r'\b\d+([.,]\d+)?\s*(ml|cc|l|lt|lts|litros?)\b|\blata\b|\b\d{3,4}$')


class FudoError(ValueError):
    def __init__(self, mensaje: str, errores: list[dict] | None = None):
        super().__init__(mensaje)
        self.errores = errores or []


# ================================================================ lectura
@dataclass
class Archivo:
    tipo: str                                   # 'carta' | 'ventas'
    nombre: str
    huella: str
    datos: dict[str, pd.DataFrame]
    errores: list[dict] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


def _hojas(contenido: bytes) -> dict[str, list[tuple]]:
    try:
        wb = load_workbook(BytesIO(contenido), read_only=True, data_only=True)
    except Exception:
        raise FudoError('No se pudo abrir el archivo: debe ser el Excel (.xlsx) tal como lo exporta FUDO.') from None
    return {ws.title.strip(): [tuple(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}


def _tabla(filas: list[tuple], primera: str) -> tuple[pd.DataFrame, int]:
    """Busca la fila de encabezados (la que empieza con `primera`) y devuelve los datos
    con su número de fila en Excel (_fila)."""
    for i, f in enumerate(filas[:15]):
        if f and str(f[0] or '').strip() == primera:
            cab = [str(c).strip() if c is not None else f'col{j}' for j, c in enumerate(f)]
            datos = [r[:len(cab)] + (None,) * (len(cab) - len(r)) for r in filas[i + 1:]
                     if any(v is not None and str(v).strip() != '' for v in r)]
            df = pd.DataFrame(datos, columns=cab, dtype=object)
            df['_fila'] = range(i + 2, i + 2 + len(df))
            return df, i + 1
    raise KeyError(primera)


def leer(contenido: bytes, nombre: str) -> Archivo:
    hojas = _hojas(contenido)
    huella = hashlib.sha256(contenido).hexdigest()
    if 'Productos' in hojas and 'Modificadores - Productos' in hojas and 'Ventas' not in hojas:
        return _leer_carta(hojas, nombre, huella)
    if 'Ventas' in hojas and 'Adiciones' in hojas:
        return _leer_ventas(hojas, nombre, huella)
    raise FudoError('No reconozco el archivo. Sube la exportación de FUDO de productos (productos.xlsx) '
                    'o la de ventas (ventas.xlsx), sin modificarla.')


def _err(errores, hoja, fila, columna, mensaje):
    errores.append({'hoja': hoja, 'fila': int(fila), 'columna': columna, 'mensaje': mensaje})


def _num(v):
    if v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace('$', '').replace(' ', '')
    if re.fullmatch(r'-?\d{1,3}(\.\d{3})+(,\d+)?', t):          # 1.234,5
        t = t.replace('.', '').replace(',', '.')
    else:
        t = t.replace(',', '.')
    try:
        return float(t)
    except ValueError:
        return math.nan


def _texto(v) -> str | None:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    t = re.sub(r'\s+', ' ', str(v)).strip()
    return t or None


def _si(v) -> bool:
    return str(v or '').strip().lower() in ('si', 'sí', 'true', '1')


def _fecha(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v or '').strip()
    for f in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%Y %H:%M'):
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    return None


def _momento(v) -> datetime | None:
    if isinstance(v, datetime):
        return v
    t = str(v or '').strip()
    if not t:
        return None
    for f in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M'):
        try:
            return datetime.strptime(t, f)
        except ValueError:
            pass
    return None


def _entero(v) -> int | None:
    n = _num(v)
    return None if n is None or math.isnan(n) or not float(n).is_integer() else int(n)


# ---------------------------------------------------------------- carta
def sugerir_tipo(nombre: str, categoria: str | None, con_modificadores: bool) -> str:
    n = clave(nombre)
    if n in SIN_COSTEO or con_modificadores:
        return 'SIN_COSTEO'
    if clave(categoria) == 'bebestibles' or _ENVASE.search(n) or n.startswith('agua '):
        return 'REVENTA'
    return 'PLATO'


def _leer_carta(hojas, nombre, huella) -> Archivo:
    errores: list[dict] = []
    try:
        df, _ = _tabla(hojas['Productos'], 'ID')
    except KeyError:
        raise FudoError('La hoja "Productos" no tiene la columna "ID": ¿es la exportación de productos de FUDO?') from None
    falta = [c for c in ('ID', 'Categoría', 'Nombre', 'Precio', 'Activo') if c not in df.columns]
    if falta:
        raise FudoError(f'A la hoja "Productos" le faltan columnas: {", ".join(falta)}.')
    out = []
    vistos_id, vistos_nombre = {}, {}
    for r in df.to_dict('records'):
        fila = r['_fila']
        idf, nom, precio = _entero(r['ID']), _texto(r['Nombre']), _num(r['Precio'])
        if idf is None:
            _err(errores, 'Productos', fila, 'ID', 'Falta el ID de FUDO o no es un número entero.')
        elif idf in vistos_id:
            _err(errores, 'Productos', fila, 'ID', f'El ID {idf} está repetido (fila {vistos_id[idf]}).')
        else:
            vistos_id[idf] = fila
        if not nom:
            _err(errores, 'Productos', fila, 'Nombre', 'Falta el nombre del producto.')
        elif len(nom) > 120:
            _err(errores, 'Productos', fila, 'Nombre', 'El nombre admite hasta 120 caracteres.')
        elif clave(nom) in vistos_nombre:
            _err(errores, 'Productos', fila, 'Nombre',
                 f'"{nom}" está repetido (fila {vistos_nombre[clave(nom)]}); en FUDO cada producto debe tener otro nombre.')
        else:
            vistos_nombre[clave(nom)] = fila
        if precio is None or math.isnan(precio) or precio < 0:
            _err(errores, 'Productos', fila, 'Precio', 'El precio debe ser un número mayor o igual a 0.')
        cat = _texto(r['Categoría'])
        con_mod = _si(r.get('Contiene modificadores'))
        out.append({'_fila': fila, 'id_fudo': idf, 'nombre': nom, 'nombre_normalizado': clave(nom),
                    'categoria': cat[:60] if cat else None, 'precio': precio, 'activo': _si(r['Activo']),
                    'con_modificadores': con_mod, 'tipo_sugerido': sugerir_tipo(nom or '', cat, con_mod)})
    productos = pd.DataFrame(out)
    # Productos que se venden como modificador (sabores de jugo, bebida del menú…)
    mods = pd.DataFrame(columns=['grupo', 'producto'])
    try:
        m, _ = _tabla(hojas['Modificadores - Productos'], 'ID Grupo modificador')
        mods = pd.DataFrame({'grupo': m.get('Titulo', m.get('Título')), 'producto': m.get('Producto')}).dropna()
    except KeyError:
        pass
    return Archivo('carta', nombre, huella, {'productos': productos, 'modificadores': mods}, errores)


# ---------------------------------------------------------------- ventas
_HOJAS_VENTAS = {   # hoja → (primera columna, {columna FUDO: columna en la base})
    'Ventas': ('Id', {}),
    'Adiciones': ('Id. Venta', {}),
    'Adiciones de Modificadores': ('Id. Venta', {}),
    'Pagos': ('Id. Venta', {}),
    'Descuentos': ('Id. Venta', {}),
    'Costos de Envío': ('Id. Venta', {}),
    'Propinas': ('Id. Venta', {}),
}


def _leer_ventas(hojas, nombre, huella) -> Archivo:
    errores: list[dict] = []
    avisos: list[str] = []
    t = {}
    for hoja, (primera, _) in _HOJAS_VENTAS.items():
        if hoja not in hojas:
            if hoja in ('Ventas', 'Adiciones'):
                raise FudoError(f'Falta la hoja "{hoja}" en el archivo de ventas de FUDO.')
            t[hoja] = pd.DataFrame(columns=['_fila'])
            continue
        try:
            t[hoja], _ = _tabla(hojas[hoja], primera)
        except KeyError:
            if hoja in ('Ventas', 'Adiciones'):
                raise FudoError(f'La hoja "{hoja}" no tiene el formato de FUDO (no encuentro la columna "{primera}").') from None
            t[hoja] = pd.DataFrame(columns=['_fila'])

    def col(df, hoja, *cols):
        falta = [c for c in cols if c not in df.columns]
        if falta and len(df):
            raise FudoError(f'A la hoja "{hoja}" le faltan columnas: {", ".join(falta)}.')

    v = t['Ventas']
    col(v, 'Ventas', 'Id', 'Fecha', 'Creación', 'Estado', 'Total')
    ventas, ids = [], {}
    for r in v.to_dict('records'):
        fila = r['_fila']
        idv, f, creada, total = _entero(r['Id']), _fecha(r['Fecha']), _momento(r['Creación']), _num(r['Total'])
        if idv is None:
            _err(errores, 'Ventas', fila, 'Id', 'Falta el Id de la venta o no es un número entero.')
            continue
        if idv in ids:
            _err(errores, 'Ventas', fila, 'Id', f'La venta {idv} está repetida (fila {ids[idv]}).')
            continue
        ids[idv] = fila
        if f is None:
            _err(errores, 'Ventas', fila, 'Fecha', 'Fecha no válida.')
        if creada is None:
            _err(errores, 'Ventas', fila, 'Creación', 'Fecha y hora de creación no válidas.')
        if total is None or math.isnan(total):
            _err(errores, 'Ventas', fila, 'Total', 'El total debe ser un número.')
        personas = _entero(r.get('Personas'))
        ventas.append({
            'id_venta': idv, 'fecha': f, 'fecha_hora_creacion': creada, 'fecha_hora_cierre': _momento(r.get('Cerrada')),
            'caja': _texto(r.get('Caja')), 'estado': _texto(r.get('Estado')) or 'Sin estado',
            'cliente': _texto(r.get('Cliente')), 'mesa': (_texto(r.get('Mesa')) or '')[:20] or None,
            'sala': _texto(r.get('Sala')), 'personas': personas if personas is not None and personas >= 0 else None,
            'camarero': _texto(r.get('Camarero / Repartidor')), 'total': total,
            'fiscal': _si(r.get('Fiscal')) if r.get('Fiscal') is not None else None,
            'tipo_venta': _texto(r.get('Tipo de Venta')), 'comentario': _texto(r.get('Comentario')),
            'origen': _texto(r.get('Origen')), 'id_origen': _texto(r.get('Id. Origen')), '_fila': fila})

    def hija(hoja, fila, idv) -> bool:
        if idv is None:
            _err(errores, hoja, fila, 'Id. Venta', 'Falta el Id de la venta o no es un número entero.')
            return False
        if idv not in ids:
            _err(errores, hoja, fila, 'Id. Venta', f'La venta {idv} no está en la hoja "Ventas".')
            return False
        return True

    a = t['Adiciones']
    col(a, 'Adiciones', 'Id. Venta', 'Producto', 'Cantidad', 'Precio')
    lineas = []
    for r in a.to_dict('records'):
        fila, idv = r['_fila'], _entero(r['Id. Venta'])
        if not hija('Adiciones', fila, idv):
            continue
        prod, cant, monto = _texto(r['Producto']), _num(r['Cantidad']), _num(r['Precio'])
        if not prod:
            _err(errores, 'Adiciones', fila, 'Producto', 'Falta el nombre del producto.')
        if cant is None or math.isnan(cant):
            _err(errores, 'Adiciones', fila, 'Cantidad', 'La cantidad debe ser un número.')
        if monto is None or math.isnan(monto):
            _err(errores, 'Adiciones', fila, 'Precio', 'El precio debe ser un número.')
        lineas.append({'id_venta': idv, 'creado_en': _momento(r.get('Creación')), 'producto_fudo': prod,
                       'producto_normalizado': clave(prod), 'categoria_fudo': _texto(r.get('Categoría')),
                       'cantidad': cant, 'monto': monto, 'creada_por': _texto(r.get('Creada por')),
                       'cocina': _texto(r.get('Cocina')), 'cancelada': _si(r.get('Cancelada')),
                       'cancelada_por': _texto(r.get('Cancelada por')),
                       'motivo_cancelacion': _texto(r.get('Motivo de cancelación')),
                       'comentario': _texto(r.get('Comentario'))})

    m = t['Adiciones de Modificadores']
    col(m, 'Adiciones de Modificadores', 'Id. Venta', 'Modificador')
    mods = []
    for r in m.to_dict('records'):
        fila, idv = r['_fila'], _entero(r['Id. Venta'])
        if not hija('Adiciones de Modificadores', fila, idv):
            continue
        nom = _texto(r['Modificador'])
        if not nom:
            _err(errores, 'Adiciones de Modificadores', fila, 'Modificador', 'Falta el nombre del modificador.')
        cant, precio = _num(r.get('Cantidad')), _num(r.get('Precio'))
        mods.append({'id_venta': idv, 'id_adicion_fudo': _entero(r.get('Id. Adición')),
                     'creado_en': _momento(r.get('Creación')), 'producto_fudo': _texto(r.get('Producto')),
                     'grupo_modificador': _texto(r.get('Grupo modificador')), 'modificador_fudo': nom,
                     'modificador_normalizado': clave(nom),
                     'cantidad': 1.0 if cant is None or math.isnan(cant) else cant,
                     'precio': 0.0 if precio is None or math.isnan(precio) else precio,
                     'cancelada': _si(r.get('Cancelada'))})

    pagos = []
    for r in t['Pagos'].to_dict('records'):
        fila, idv = r['_fila'], _entero(r.get('Id. Venta'))
        if not hija('Pagos', fila, idv):
            continue
        monto = _num(r.get('Monto'))
        if monto is None or math.isnan(monto):
            _err(errores, 'Pagos', fila, 'Monto', 'El monto debe ser un número.')
        pagos.append({'id_venta': idv, 'fecha_hora_pago': _momento(r.get('Fecha Pago')),
                      'medio_pago': _texto(r.get('Medio de Pago')) or 'Sin medio', 'monto': monto,
                      'cancelado': _si(r.get('Cancelado'))})

    descuentos = []
    for r in t['Descuentos'].to_dict('records'):
        fila, idv = r['_fila'], _entero(r.get('Id. Venta'))
        if not hija('Descuentos', fila, idv):
            continue
        pct = _num(r.get('Porcentaje'))
        descuentos.append({'id_venta': idv, 'creado_en': _momento(r.get('Creación Descuento')),
                           'nombre': (_texto(r.get('Nombre Descuento')) or '')[:100] or None,
                           'valor': _num(r.get('Valor')) or 0.0,
                           'porcentaje': None if pct is None or math.isnan(pct) else pct,
                           'creado_por': _texto(r.get('Creado por')), 'cancelado': _si(r.get('Cancelado'))})

    envios = []
    for r in t['Costos de Envío'].to_dict('records'):
        fila, idv = r['_fila'], _entero(r.get('Id. Venta'))
        if not hija('Costos de Envío', fila, idv):
            continue
        envios.append({'id_venta': idv, 'creado_en': _momento(r.get('Creación Costo de Envío')),
                       'valor': _num(r.get('Valor')) or 0.0, 'cancelado': _si(r.get('Cancelado'))})

    propinas = []
    for r in t['Propinas'].to_dict('records'):
        fila, idv = r['_fila'], _entero(r.get('Id. Venta'))
        if not hija('Propinas', fila, idv):
            continue
        propinas.append({'id_venta': idv, 'valor': _num(r.get('Valor')) or 0.0,
                         'creado_por': _texto(r.get('Creado por')), 'cancelada': _si(r.get('Cancelada'))})

    if not ventas and not errores:
        raise FudoError('El archivo no trae ventas (la hoja "Ventas" está vacía).')

    # Control: el total de "Más Info" debe coincidir con la suma de las ventas
    info = dict((str(f[0]).strip(), f[1]) for f in hojas.get('Más Info', [])[:3] if f and f[0])
    total_info = _num(info.get('Total'))
    suma = sum(x['total'] or 0 for x in ventas if x['total'] is not None and not math.isnan(x['total']))
    if total_info is not None and not math.isnan(total_info) and abs(total_info - suma) >= 1:
        avisos.append(f'El total del resumen de FUDO ({_clp(total_info)}) no coincide con la suma de las ventas '
                      f'({_clp(suma)}). Revisa que el archivo no se haya modificado.')
    datos = {k: pd.DataFrame(x) for k, x in (('ventas', ventas), ('lineas', lineas), ('modificadores', mods),
                                              ('pagos', pagos), ('descuentos', descuentos), ('envios', envios),
                                              ('propinas', propinas))}
    return Archivo('ventas', nombre, huella, datos, errores, avisos)


def _clp(n) -> str:
    return ('-' if n < 0 else '') + '$' + f'{abs(round(n)):,}'.replace(',', '.')


# ================================================================ consultas
def carta_actual(token: str) -> pd.DataFrame:
    return db.select(token, 'carta_productos', ['cod_producto', 'id_fudo', 'nombre', 'categoria', 'tipo',
                                                'cod_ingrediente', 'cod_receta', 'precio_venta', 'activo'],
                     order='nombre')


def ingredientes_base(token: str) -> pd.DataFrame:
    df = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'nombre_normalizado', 'cod_unidad',
                                           'cod_receta', 'activo'], order='nombre')
    return df[df.cod_receta.isna()] if not df.empty else df


def comparar_carta(productos: pd.DataFrame, carta: pd.DataFrame, alias: pd.DataFrame) -> pd.DataFrame:
    """Une el archivo con la carta actual: estado (Nuevo / Cambia precio / Renombrado / Sin cambios),
    tipo actual (si ya existe) o sugerido, e ingrediente de reventa actual."""
    por_id = {int(r.id_fudo): r for r in carta.itertuples() if pd.notna(r.id_fudo)} if not carta.empty else {}
    por_cod = {r.cod_producto: r for r in carta.itertuples()} if not carta.empty else {}
    por_alias = dict(zip(alias.nombre_normalizado, alias.cod_producto)) if not alias.empty else {}
    filas = []
    for p in productos.itertuples():
        actual = por_id.get(p.id_fudo)
        if actual is None and p.nombre_normalizado in por_alias:
            c = por_cod.get(por_alias[p.nombre_normalizado])
            actual = c if c is not None and pd.isna(c.id_fudo) else None
        if actual is None:
            estado, tipo, ing, cod = 'Nuevo', p.tipo_sugerido, None, None
        else:
            cambios = []
            if clave(actual.nombre) != p.nombre_normalizado:
                cambios.append(f'Renombrado (antes "{actual.nombre}")')
            if pd.isna(actual.precio_venta) or abs(float(actual.precio_venta) - (p.precio or 0)) >= 0.5:
                cambios.append(f'Precio {_clp(float(actual.precio_venta or 0))} → {_clp(p.precio or 0)}')
            if bool(actual.activo) != bool(p.activo):
                cambios.append('Activado' if p.activo else 'Desactivado')
            if (actual.categoria or None) != (p.categoria or None):
                cambios.append('Cambia categoría')
            estado = ' · '.join(cambios) or 'Sin cambios'
            tipo, ing, cod = actual.tipo, actual.cod_ingrediente, actual.cod_producto
        filas.append({**p._asdict(), 'estado': estado, 'tipo': tipo, 'cod_ingrediente': ing, 'cod_producto': cod})
    return pd.DataFrame(filas).drop(columns=['Index'], errors='ignore')


def dias_cargados(token: str, dias: list[date]) -> pd.DataFrame:
    """Ventas ya cargadas en esos días (fecha, ventas)."""
    if not dias:
        return pd.DataFrame(columns=['fecha', 'ventas'])
    lista = ','.join(d.isoformat() for d in sorted(set(dias)))
    df = db.select(token, 'ventas', ['fecha'], filters={'fecha': f'in.({lista})'})
    if df.empty:
        return pd.DataFrame(columns=['fecha', 'ventas'])
    df['fecha'] = pd.to_datetime(df.fecha).dt.date
    return df.groupby('fecha').size().rename('ventas').reset_index()


def sin_vincular(token: str) -> pd.DataFrame:
    df = db.select(token, 'v_productos_sin_vincular', ['nombre_normalizado', 'nombre_fudo', 'origen_item',
                                                       'categoria_fudo', 'cantidad_vendida', 'monto_bruto',
                                                       'primera_venta', 'ultima_venta'])
    if not df.empty:
        df = df.sort_values('cantidad_vendida', ascending=False).reset_index(drop=True)
    return df


def sugerencia(nombre: str, opciones: dict[str, str]) -> str | None:
    """Producto de la carta más parecido a `nombre` (opciones: nombre normalizado → cod_producto)."""
    m = difflib.get_close_matches(clave(nombre), list(opciones), n=1, cutoff=0.6)
    return opciones[m[0]] if m else None


# ================================================================ carga
def _json(v):
    if v is None:
        return None
    if isinstance(v, float):
        return None if math.isnan(v) else (int(v) if v.is_integer() else v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat(sep=' ')
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, 'item'):
        return _json(v.item())
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _registros(df: pd.DataFrame, columnas: list[str] | None = None) -> list[dict]:
    if df is None or df.empty:
        return []
    cols = columnas or [c for c in df.columns if not c.startswith('_')]
    return [{c: _json(r.get(c)) for c in cols} for r in df.to_dict('records')]


def _amigable(e: db.SupabaseError) -> FudoError:
    texto = str(e).split('): ', 1)[-1].split('\n')[0]
    if getattr(e, 'codigo', None) in ('PGRST202', '42883') or 'Could not find the function' in texto:
        return FudoError('Falta aplicar la migración rev10 en la base (archivo "migracion_rev10_fudo.sql").')
    if getattr(e, 'codigo', None) == '42501' and not texto.startswith('Solo el'):
        return FudoError('No tienes permiso para cargar datos de FUDO.')
    return FudoError(texto)


def cargar_carta(token: str, archivo: Archivo, revisada: pd.DataFrame) -> dict:
    """revisada: el archivo comparado (comparar_carta) con el tipo y el ingrediente elegidos."""
    if archivo.errores:
        raise FudoError('El archivo tiene problemas: corrígelos en FUDO y vuelve a exportarlo.', archivo.errores)
    filas = []
    for r in revisada.to_dict('records'):
        if r['tipo'] not in TIPOS:
            raise FudoError(f'Elige el tipo de "{r["nombre"]}".')
        filas.append({'id_fudo': int(r['id_fudo']), 'nombre': r['nombre'], 'nombre_normalizado': r['nombre_normalizado'],
                      'categoria': r['categoria'], 'precio': _json(r['precio']), 'activo': bool(r['activo']),
                      'tipo': r['tipo'],
                      'cod_ingrediente': (r.get('cod_ingrediente') or None) if r['tipo'] == 'REVENTA' else None})
    try:
        return db.rpc(token, 'importar_carta_fudo', {'p_archivo': archivo.nombre, 'p_hash': archivo.huella,
                                                     'p_productos': filas})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def cargar_ventas(token: str, archivo: Archivo, reemplazar: bool = False) -> dict:
    if archivo.errores:
        raise FudoError('El archivo tiene problemas: revisa la lista.', archivo.errores)
    datos = {k: _registros(df) for k, df in archivo.datos.items()}
    try:
        return db.rpc(token, 'importar_ventas_fudo', {'p_archivo': archivo.nombre, 'p_hash': archivo.huella,
                                                      'p_datos': datos, 'p_reemplazar': bool(reemplazar)})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def vincular(token: str, items: list[dict]) -> int:
    """items = [{nombre_fudo, nombre_normalizado, cod_producto}]"""
    if not items:
        raise FudoError('Elige al menos un producto de la carta para vincular.')
    try:
        return int(db.rpc(token, 'vincular_productos', {'p_items': items}))
    except db.SupabaseError as e:
        raise _amigable(e) from e
