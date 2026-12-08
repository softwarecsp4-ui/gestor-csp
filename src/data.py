"""Ventas del período para la página Ventas, leídas de Supabase con la sesión del usuario (RLS).

Solo se leen las del período elegido (el filtro lo hace la base), así la app no carga todo
el historial de FUDO al entrar.
"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
COLS = {'ventas': 'fecha nombre_producto cantidad monto_venta medio_pago origen'.split()}
NUM = {'ventas': ['cantidad', 'monto_venta']}
DATES = {'ventas': 'fecha'}


def normalize(df,kind):
    df=df.copy().dropna(how='all');df.columns=[str(c).strip() for c in df.columns]
    if kind=='ventas' and 'origen' not in df:df['origen']='Sin informar'
    missing=set(COLS[kind])-set(df.columns)
    if missing:raise ValueError(f'{kind}: faltan columnas {", ".join(sorted(missing))}')
    for c in NUM[kind]:
        df[c]=pd.to_numeric(df[c],errors='coerce')
        if df[c].isna().any() or (df[c]<0).any():raise ValueError(f'{kind}: {c} debe ser numérico y no negativo')
    if kind in DATES:
        c=DATES[kind]
        dt_series = pd.to_datetime(df[c], errors='coerce')
        if dt_series.isna().any():raise ValueError(f'{kind}: fecha inválida')
        # Preservar hora para análisis de horarios
        if kind == 'ventas':
            if 'hora_venta' not in df:
                df['hora_venta'] = dt_series.dt.hour
        df[c] = dt_series.dt.normalize()
    for c in COLS[kind]:
        if c not in NUM[kind] and c!=DATES.get(kind):df[c]=df[c].fillna('').astype(str).str.strip()
    for c in {'ventas':['nombre_producto']}[kind]:
        if df[c].eq('').any():raise ValueError(f'{kind}: {c} obligatorio')
    return df


def supabase_data(token, desde: date, hasta: date):
    from src.db import select

    # Ventas: líneas de producto no canceladas (los modificadores no son ingreso)
    vd = select(token, 'v_ventas_detalle',
                ['id_venta', 'fecha_hora_creacion', 'nombre_fudo', 'producto_carta', 'cantidad',
                 'monto_bruto', 'tipo_venta', 'origen', 'estado_venta'],
                order='fecha_hora_creacion',
                filters={'origen_item': 'eq.PRODUCTO', 'cancelada': 'eq.false',
                         'and': f'(fecha_hora_creacion.gte.{desde.isoformat()},'
                                f'fecha_hora_creacion.lt.{(hasta + timedelta(days=1)).isoformat()})'})
    vd = vd.loc[~vd.estado_venta.fillna('').str.lower().str.startswith(('cancel', 'anul'))]
    # Pagos solo de las ventas leídas (rango de N° de venta del período)
    if vd.empty:
        pagos = pd.DataFrame(columns=['id_venta', 'medio_pago', 'monto'])
    else:
        ids = pd.to_numeric(vd.id_venta)
        pagos = select(token, 'venta_pagos', ['id_venta', 'medio_pago', 'monto'],
                       filters={'cancelado': 'eq.false',
                                'and': f'(id_venta.gte.{int(ids.min())},id_venta.lte.{int(ids.max())})'})
        pagos = pagos.loc[pd.to_numeric(pagos.id_venta).isin(ids)]
    if not pagos.empty:
        medio = (pagos.assign(monto=pd.to_numeric(pagos.monto, errors='coerce'))
                 .sort_values('monto', ascending=False).drop_duplicates('id_venta')
                 .set_index('id_venta').medio_pago)
    else:
        medio = pd.Series(dtype=str)
    ventas = pd.DataFrame({
        'fecha': vd.fecha_hora_creacion,
        'nombre_producto': vd.producto_carta.fillna(vd.nombre_fudo),
        'cantidad': vd.cantidad,
        'monto_venta': vd.monto_bruto,
        'medio_pago': vd.id_venta.map(medio).fillna('Sin informar'),
        'origen': vd.origen.fillna(vd.tipo_venta).fillna('Sin informar'),
    })

    return {'ventas': normalize(ventas, 'ventas')}
