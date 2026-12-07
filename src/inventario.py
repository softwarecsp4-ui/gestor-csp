"""Inventario: stock actual, ajuste de stock (conteo físico) e historial de ajustes.

El stock no se guarda: se calcula como el último ajuste/conteo físico + lo que entró
(compras recibidas) − lo que salió (ventas según recetas, mermas) después de ese día.
"Ajustar stock" registra el stock REAL de uno o varios ingredientes al cierre de un
día; desde ahí el sistema sigue sumando y restando.

Ajustar y deshacer corren en la base (ajustar_stock / eliminar_ajuste_stock, todo o
nada) con los permisos del usuario: solo Gerente y Administrador.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from src import db, exportacion as X


class InventarioError(ValueError):
    pass


def _amigable(e: db.SupabaseError) -> InventarioError:
    texto = str(e).split('): ', 1)[-1].split('\n')[0]          # sin el prefijo técnico "(HTTP 400): "
    if getattr(e, 'codigo', None) in ('PGRST202', '42883') or 'Could not find the function' in texto:
        return InventarioError('Falta aplicar la migración rev9 en la base (archivo "migracion_rev9_dashboard_stock.sql").')
    if texto.startswith('Solo el Gerente'):
        return InventarioError(texto)
    if getattr(e, 'codigo', None) == '42501' or 'row-level security' in texto:
        return InventarioError('No tienes permiso para cambiar el stock.')
    return InventarioError(texto)


def _num(s) -> pd.Series:
    return pd.to_numeric(s, errors='coerce')


def stock_actual(token: str) -> pd.DataFrame:
    """Stock de hoy por ingrediente base (vista v_stock_actual), con su estado."""
    df = db.select(token, 'v_stock_actual', ['cod_ingrediente', 'nombre', 'categoria', 'cod_unidad', 'activo',
                                             'fecha_ultimo_conteo', 'stock_teorico', 'stock_minimo', 'bajo_minimo',
                                             'stock_valorizado'], order='nombre')
    for c in ('stock_teorico', 'stock_minimo', 'stock_valorizado'):
        df[c] = _num(df[c])
    df['stock_teorico'] = df.stock_teorico.fillna(0.0).round(3)
    df['stock_minimo'] = df.stock_minimo.fillna(0.0)
    df['activo'] = df.activo.astype(bool)
    df['fecha_ultimo_conteo'] = pd.to_datetime(df.fecha_ultimo_conteo, errors='coerce').dt.date
    df['estado'] = [
        'Inactivo' if not a else ('Sin stock' if s <= 0 else ('Reponer' if s <= m else 'OK'))
        for a, s, m in zip(df.activo, df.stock_teorico, df.stock_minimo)]
    return df


def stock_al(token: str, dia: date) -> pd.DataFrame:
    """Stock según el sistema al cierre de `dia`, para los ingredientes base activos."""
    ing, conteos, mov = X.datos_stock(token, dia)
    ing = ing[ing.activo.astype(bool)]
    cods = ing.cod_ingrediente.tolist()
    stock = X._stock_al(dia, conteos, mov, cods)
    return pd.DataFrame({
        'cod_ingrediente': cods,
        'nombre': ing.nombre.values,
        'categoria': ing.categoria.values,
        'cod_unidad': ing.cod_unidad.values,
        'stock_sistema': stock.round(3).values,
    })


def ajustar(token: str, fecha: date, cambios: dict[str, float], observacion: str = '') -> int:
    """cambios = {cod_ingrediente: stock real}. Devuelve cuántos ingredientes se ajustaron."""
    if not cambios:
        raise InventarioError('No ingresaste ningún stock real: escribe la cantidad en la columna "Stock real".')
    if fecha > date.today():
        raise InventarioError('La fecha del ajuste no puede ser futura.')
    items = []
    for cod, cant in cambios.items():
        try:
            cant = float(cant)
        except (TypeError, ValueError):
            raise InventarioError('El stock real debe ser un número.') from None
        if cant < 0:
            raise InventarioError('El stock real no puede ser negativo.')
        items.append({'cod_ingrediente': cod, 'cantidad': round(cant, 3)})
    obs = (observacion or '').strip()
    if len(obs) > 300:
        raise InventarioError('La observación admite hasta 300 caracteres.')
    try:
        return int(db.rpc(token, 'ajustar_stock', {'p_fecha': fecha.isoformat(), 'p_items': items,
                                                   'p_observacion': obs or None}))
    except db.SupabaseError as e:
        raise _amigable(e) from e


def deshacer(token: str, fecha: date, cod_ingrediente: str) -> None:
    try:
        db.rpc(token, 'eliminar_ajuste_stock', {'p_fecha': fecha.isoformat(), 'p_cod_ingrediente': cod_ingrediente})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def historial(token: str) -> pd.DataFrame:
    """Ajustes y conteos registrados (más recientes primero), con la diferencia contra lo que decía el sistema."""
    cab = db.select(token, 'conteos_inventario', ['id_conteo', 'fecha', 'responsable', 'observacion', 'id_carga'])
    det = db.select(token, 'conteo_detalle', ['id_conteo', 'cod_ingrediente', 'cantidad_contada'])
    cols = ['fecha', 'cod_ingrediente', 'nombre', 'cod_unidad', 'cantidad_contada', 'cantidad_teorica', 'diferencia',
            'responsable', 'observacion', 'origen']
    if det.empty:
        return pd.DataFrame(columns=cols)
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'cod_unidad'])
    dif = db.select(token, 'v_diferencias_conteo', ['fecha', 'cod_ingrediente', 'cantidad_teorica', 'diferencia'])
    h = det.merge(cab, on='id_conteo').merge(ing, on='cod_ingrediente', how='left')
    h['fecha'] = pd.to_datetime(h.fecha).dt.date
    dif['fecha'] = pd.to_datetime(dif.fecha).dt.date
    h = h.merge(dif, on=['fecha', 'cod_ingrediente'], how='left')
    for c in ('cantidad_contada', 'cantidad_teorica', 'diferencia'):
        h[c] = _num(h[c]).round(3)
    h['origen'] = h.id_carga.map(lambda x: 'Planilla' if pd.notna(x) else 'Ajuste manual')
    return h.sort_values(['fecha', 'nombre'], ascending=[False, True])[cols].reset_index(drop=True)
