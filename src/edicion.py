"""Edición y eliminación de registros en los módulos (Gerente y Administrador).

- Proveedores e ingredientes: se editan; se eliminan solo si nadie los usa,
  si no se desactivan (la base lo impide con sus claves foráneas).
- Compras: la cabecera y los productos se guardan juntos con guardar_compra()
  (todo o nada); proveedor y tipo de documento no se cambian.
- Recepción: cualquier usuario activo confirma lo recibido (actualizar_recepcion).
Todo cambio queda en auditoria_cambios (triggers de la base).
"""
from __future__ import annotations

import re

import pandas as pd

from src import db, plantillas as P
from src.catalogos import limpiar


class EdicionError(ValueError):
    pass


def _mensaje(e: db.SupabaseError) -> str:
    texto = str(e)
    return texto.split('): ', 1)[1] if '): ' in texto else texto


def _amigable(e: db.SupabaseError, *, duplicado: str = '', en_uso: str = '') -> EdicionError:
    codigo = getattr(e, 'codigo', None)
    if codigo == '23505' and duplicado:
        return EdicionError(duplicado)
    if codigo == '23503' and en_uso:
        return EdicionError(en_uso)
    if codigo == '42501' or 'row-level security' in str(e) or 'sin permiso' in str(e):
        return EdicionError('No tienes permiso para este cambio.')
    return EdicionError(_mensaje(e))


def _texto(valor, largo: int, que: str, obligatorio: bool = False) -> str | None:
    t = re.sub(r'\s+', ' ', str(valor or '')).strip()
    if not t:
        if obligatorio:
            raise EdicionError(f'Escribe {que}.')
        return None
    if len(t) > largo:
        raise EdicionError(f'{que[:1].upper() + que[1:]} admite hasta {largo} caracteres.')
    return t


# ================================================================ Proveedores
COLUMNAS_PROVEEDOR = ['rut_proveedor', 'nombre', 'giro', 'contacto', 'telefono', 'email', 'direccion', 'activo']


def listar_proveedores(token: str) -> pd.DataFrame:
    return db.select(token, 'proveedores', COLUMNAS_PROVEEDOR, order='nombre')


def guardar_proveedor(token: str, rut: str, datos: dict) -> None:
    email = _texto(datos.get('email'), 120, 'el email')
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise EdicionError('El email no tiene un formato válido (ej. ventas@proveedor.cl).')
    cambios = {
        'nombre': _texto(datos.get('nombre'), 120, 'el nombre del proveedor', obligatorio=True),
        'giro': _texto(datos.get('giro'), 120, 'el giro'),
        'contacto': _texto(datos.get('contacto'), 100, 'la persona de contacto'),
        'telefono': _texto(datos.get('telefono'), 20, 'el teléfono'),
        'email': email,
        'direccion': _texto(datos.get('direccion'), 150, 'la dirección'),
    }
    try:
        db.update(token, 'proveedores', {'rut_proveedor': f'eq.{rut}'}, cambios)
    except db.SupabaseError as e:
        raise _amigable(e) from e


def activar_proveedor(token: str, rut: str, activo: bool) -> None:
    try:
        db.update(token, 'proveedores', {'rut_proveedor': f'eq.{rut}'}, {'activo': activo})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def eliminar_proveedor(token: str, rut: str) -> None:
    try:
        db.delete(token, 'proveedores', {'rut_proveedor': f'eq.{rut}'})
    except db.SupabaseError as e:
        raise _amigable(e, en_uso='Este proveedor tiene compras o gastos registrados: no se puede eliminar. '
                                  'Desactívalo para que no aparezca en las listas.') from e


# ================================================================ Ingredientes
COLUMNAS_INGREDIENTE = ['cod_ingrediente', 'nombre', 'categoria', 'cod_unidad', 'stock_minimo', 'activo',
                        'es_elaborado', 'cod_receta']
# Tablas que usan un ingrediente (la unidad de stock no cambia si aparece en alguna)
USOS_INGREDIENTE = ('compra_detalle', 'detalle_receta', 'conteo_detalle', 'mermas',
                    'conversiones_ingrediente', 'carta_productos')


def listar_ingredientes(token: str) -> pd.DataFrame:
    return db.select(token, 'ingredientes', COLUMNAS_INGREDIENTE, order='nombre')


def ingrediente_en_uso(token: str, cod: str) -> bool:
    return any(not db.select(token, t, ['cod_ingrediente'], filters={'cod_ingrediente': f'eq.{cod}'}, limit=1).empty
               for t in USOS_INGREDIENTE)


def guardar_ingrediente(token: str, cod: str, datos: dict) -> None:
    nombre = _texto(datos.get('nombre'), 100, 'el nombre del ingrediente', obligatorio=True)
    try:
        minimo = float(datos.get('stock_minimo') or 0)
    except (TypeError, ValueError):
        raise EdicionError('El stock mínimo debe ser un número.') from None
    if minimo < 0:
        raise EdicionError('El stock mínimo no puede ser negativo.')
    cambios = {
        'nombre': limpiar(nombre),
        'nombre_normalizado': P.clave(nombre),
        'categoria': datos.get('categoria') or None,
        'stock_minimo': minimo,
        'es_elaborado': bool(datos.get('es_elaborado')),
    }
    if datos.get('cod_unidad'):
        cambios['cod_unidad'] = datos['cod_unidad']
    try:
        db.update(token, 'ingredientes', {'cod_ingrediente': f'eq.{cod}'}, cambios)
    except db.SupabaseError as e:
        if 'ck_ingrediente_receta' in str(e):
            raise EdicionError('Este ingrediente tiene receta: debe seguir marcado como "Se prepara en cocina".') from e
        raise _amigable(e, duplicado=f'Ya existe otro ingrediente llamado "{nombre}".') from e


def activar_ingrediente(token: str, cod: str, activo: bool) -> None:
    try:
        db.update(token, 'ingredientes', {'cod_ingrediente': f'eq.{cod}'}, {'activo': activo})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def eliminar_ingrediente(token: str, cod: str) -> None:
    try:
        db.delete(token, 'ingredientes', {'cod_ingrediente': f'eq.{cod}'})
    except db.SupabaseError as e:
        raise _amigable(e, en_uso='Este ingrediente se usa en compras, recetas, conteos o mermas: no se puede '
                                  'eliminar. Desactívalo para que no aparezca en las listas.') from e


# ================================================================ Compras
COLUMNAS_COMPRA = ['id_compra', 'rut_proveedor', 'tipo_documento', 'folio', 'fecha_emision', 'fecha_vencimiento',
                   'estado_pago', 'fecha_pago', 'medio_pago', 'estado_recepcion', 'monto_neto', 'monto_iva',
                   'monto_total', 'observacion', 'id_carga']
COLUMNAS_LINEA = ['id_detalle', 'cod_ingrediente', 'cod_unidad', 'cantidad_facturada', 'precio_unitario',
                  'cantidad_recibida', 'estado_linea', 'observacion']


def listar_compras(token: str) -> pd.DataFrame:
    compras = db.select(token, 'compras', COLUMNAS_COMPRA, order='fecha_emision.desc,id_compra.desc')
    prov = db.select(token, 'proveedores', ['rut_proveedor', 'nombre'])
    compras['proveedor'] = compras.rut_proveedor.map(dict(zip(prov.rut_proveedor, prov.nombre))).fillna(compras.rut_proveedor)
    for c in ('fecha_emision', 'fecha_vencimiento', 'fecha_pago'):
        compras[c] = pd.to_datetime(compras[c], errors='coerce').dt.date
    for c in ('monto_neto', 'monto_iva', 'monto_total'):
        compras[c] = pd.to_numeric(compras[c], errors='coerce')
    return compras


def lineas_compra(token: str, id_compra: int) -> pd.DataFrame:
    lin = db.select(token, 'compra_detalle', COLUMNAS_LINEA, order='id_detalle',
                    filters={'id_compra': f'eq.{int(id_compra)}'})
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'cod_unidad'])
    lin['ingrediente'] = lin.cod_ingrediente.map(dict(zip(ing.cod_ingrediente, ing.nombre)))
    lin['unidad_stock'] = lin.cod_ingrediente.map(dict(zip(ing.cod_ingrediente, ing.cod_unidad)))
    for c in ('cantidad_facturada', 'precio_unitario', 'cantidad_recibida'):
        lin[c] = pd.to_numeric(lin[c], errors='coerce')
    return lin


def _num(v):
    if P._vacio(v):
        return None
    v = float(v)
    return int(v) if v.is_integer() else v


def guardar_compra(token: str, id_compra: int, cabecera: dict, lineas: list[dict]) -> dict:
    """Guarda cabecera + productos de una compra (todo o nada). Devuelve los totales nuevos."""
    if not cabecera.get('fecha_emision'):
        raise EdicionError('Indica la fecha de emisión.')
    venc = cabecera.get('fecha_vencimiento')
    if venc and venc < cabecera['fecha_emision']:
        raise EdicionError('El vencimiento es anterior a la emisión.')
    if cabecera.get('estado_pago') == 'PAGADO' and cabecera.get('fecha_pago') \
            and cabecera['fecha_pago'] < cabecera['fecha_emision']:
        raise EdicionError('La fecha de pago es anterior a la emisión.')
    if not lineas:
        raise EdicionError('La compra debe tener al menos un producto. Para borrarla completa usa "Eliminar compra".')
    vistos = set()
    for i, l in enumerate(lineas, start=1):
        if not l.get('id_detalle') and not l.get('cod_ingrediente'):
            raise EdicionError(f'Producto {i}: elige el ingrediente.')
        if not l.get('id_detalle') and not l.get('cod_unidad'):
            raise EdicionError(f'Producto {i}: elige la unidad de compra.')
        if _num(l.get('cantidad_facturada')) is None or float(l['cantidad_facturada']) <= 0:
            raise EdicionError(f'Producto {i}: la cantidad facturada debe ser mayor que 0.')
        if _num(l.get('precio_unitario')) is None or float(l['precio_unitario']) < 0:
            raise EdicionError(f'Producto {i}: indica el precio unitario (0 o más).')
        if _num(l.get('cantidad_recibida')) is not None and float(l['cantidad_recibida']) < 0:
            raise EdicionError(f'Producto {i}: la cantidad recibida no puede ser negativa.')
        cod = l.get('cod_ingrediente')
        if cod in vistos:
            raise EdicionError(f'Producto {i}: "{l.get("ingrediente") or cod}" aparece dos veces; súmalo en una sola línea.')
        vistos.add(cod)
    cab = {
        'folio': _texto(cabecera.get('folio'), 30, 'el N° Boleta/Factura'),
        'fecha_emision': cabecera['fecha_emision'].isoformat(),
        'fecha_vencimiento': venc.isoformat() if venc else None,
        'estado_pago': cabecera.get('estado_pago') or 'PENDIENTE',
        'fecha_pago': cabecera['fecha_pago'].isoformat() if cabecera.get('fecha_pago') else None,
        'medio_pago': cabecera.get('medio_pago') or None,
        'observacion': _texto(cabecera.get('observacion'), 500, 'la observación'),
    }
    lin = [{
        'id_detalle': int(l['id_detalle']) if l.get('id_detalle') else None,
        'cod_ingrediente': l.get('cod_ingrediente'),
        'cod_unidad': l.get('cod_unidad'),
        'cantidad_facturada': _num(l['cantidad_facturada']),
        'precio_unitario': _num(l['precio_unitario']),
        'cantidad_recibida': _num(l.get('cantidad_recibida')),
        'observacion': _texto(l.get('observacion'), 500, 'la observación del producto'),
    } for l in lineas]
    try:
        return db.rpc(token, 'guardar_compra', {'p_id_compra': int(id_compra), 'p_cabecera': cab, 'p_lineas': lin})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def eliminar_compra(token: str, id_compra: int) -> None:
    try:
        db.delete(token, 'compras', {'id_compra': f'eq.{int(id_compra)}'})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def confirmar_recepcion(token: str, cambios: list[dict]) -> int:
    """Cualquier usuario activo: [{id_detalle, cantidad_recibida, observacion}]. Devuelve cuántas se guardaron."""
    for c in cambios:
        if _num(c.get('cantidad_recibida')) is None or float(c['cantidad_recibida']) < 0:
            raise EdicionError('Indica la cantidad recibida (0 o más) en cada producto.')
    for c in cambios:
        try:
            db.rpc(token, 'actualizar_recepcion', {
                'p_id_detalle': int(c['id_detalle']), 'p_cantidad_recibida': _num(c['cantidad_recibida']),
                'p_observacion': _texto(c.get('observacion'), 500, 'la observación')})
        except db.SupabaseError as e:
            raise _amigable(e) from e
    return len(cambios)
