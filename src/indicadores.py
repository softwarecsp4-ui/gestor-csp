"""Indicadores del día a día de cada módulo (totales, pendientes, alertas).

No son los KPIs de gestión: esos van en el informe de Data Studio (Dashboard).
Todo se lee con la sesión del usuario (RLS).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from src import db


def _num(s) -> pd.Series:
    return pd.to_numeric(s, errors='coerce').fillna(0.0)


def _fecha(s) -> pd.Series:
    return pd.to_datetime(s, errors='coerce').dt.date


def _periodo(desde: date, hasta: date, columna: str) -> dict:
    return {'and': f'({columna}.gte.{desde},{columna}.lte.{hasta})'}


def dias_alerta(token: str) -> int:
    p = db.select(token, 'parametros', ['clave', 'valor'], filters={'clave': 'eq.DIAS_ALERTA_VENCIMIENTO'})
    return int(float(p.valor.iloc[0])) if not p.empty else 7


# ---------------------------------------------------------------- Ventas
@dataclass
class Ventas:
    total: float
    ventas: int
    ticket_promedio: float | None
    producto_top: str | None
    producto_top_unidades: float


def ventas(token: str, desde: date, hasta: date) -> Ventas:
    """Ventas FUDO no canceladas del período (total de las boletas, sin propina)."""
    v = db.select(token, 'ventas', ['id_venta', 'estado', 'total'], filters=_periodo(desde, hasta, 'fecha'))
    v = v[~v.estado.fillna('').str.lower().str.startswith(('cancel', 'anul'))]
    total, n = float(_num(v.total).sum()), len(v)
    top, unidades = None, 0.0
    if n:
        lin = db.select(token, 'v_ventas_detalle', ['id_venta', 'nombre_fudo', 'producto_carta', 'cantidad'],
                        filters={**_periodo(desde, hasta, 'fecha'), 'origen_item': 'eq.PRODUCTO',
                                 'cancelada': 'eq.false'})
        lin = lin[lin.id_venta.isin(v.id_venta)]
        if not lin.empty:
            s = lin.assign(p=lin.producto_carta.fillna(lin.nombre_fudo), c=_num(lin.cantidad)).groupby('p').c.sum()
            top, unidades = s.idxmax(), float(s.max())
    return Ventas(total, n, total / n if n else None, top, unidades)


# ---------------------------------------------------------------- Compras y cuentas por pagar
SITUACION = {'VENCIDO': 'Vencido', 'POR_VENCER': 'Por vencer', 'AL_DIA': 'Al día', 'SIN_VENCIMIENTO': 'Sin vencimiento'}
TIPO_DOC = {'FACTURA': 'Factura', 'BOLETA': 'Boleta', 'GUIA_DESPACHO': 'Guía de despacho',
            'SIN_DOCUMENTO': 'Sin documento', 'OTRO': 'Otro'}


@dataclass
class Compras:
    total_periodo: float
    documentos_periodo: int
    con_diferencias: int          # recepción con faltantes/sobrantes (período)
    por_pagar: float
    docs_por_pagar: int
    vencido: float
    docs_vencidos: int
    por_vencer: float
    docs_por_vencer: int
    dias_alerta: int
    cuentas: pd.DataFrame         # pendientes de pago, la más urgente primero


def cuentas_por_pagar(token: str) -> pd.DataFrame:
    c = db.select(token, 'v_cuentas_por_pagar', ['origen', 'id_documento', 'rut_proveedor', 'proveedor',
                                                 'tipo_documento', 'folio', 'fecha_emision', 'fecha_vencimiento',
                                                 'monto_total', 'dias_para_vencer', 'situacion'])
    c['monto_total'] = _num(c.monto_total)
    c['fecha_emision'] = _fecha(c.fecha_emision)
    c['fecha_vencimiento'] = _fecha(c.fecha_vencimiento)
    c['dias_para_vencer'] = pd.to_numeric(c.dias_para_vencer, errors='coerce')
    orden = {'VENCIDO': 0, 'POR_VENCER': 1, 'AL_DIA': 2, 'SIN_VENCIMIENTO': 3}
    return (c.assign(_o=c.situacion.map(orden)).sort_values(['_o', 'fecha_vencimiento', 'fecha_emision'])
            .drop(columns='_o').reset_index(drop=True))


def compras(token: str, desde: date, hasta: date) -> Compras:
    p = db.select(token, 'compras', ['id_compra', 'monto_total', 'estado_recepcion'],
                  filters=_periodo(desde, hasta, 'fecha_emision'))
    cxp = cuentas_por_pagar(token)
    sit = lambda s: cxp[cxp.situacion == s]  # noqa: E731
    return Compras(
        total_periodo=float(_num(p.monto_total).sum()), documentos_periodo=len(p),
        con_diferencias=int((p.estado_recepcion == 'CON_DIFERENCIAS').sum()),
        por_pagar=float(cxp.monto_total.sum()), docs_por_pagar=len(cxp),
        vencido=float(sit('VENCIDO').monto_total.sum()), docs_vencidos=len(sit('VENCIDO')),
        por_vencer=float(sit('POR_VENCER').monto_total.sum()), docs_por_vencer=len(sit('POR_VENCER')),
        dias_alerta=dias_alerta(token), cuentas=cxp)


# ---------------------------------------------------------------- Inventario
@dataclass
class Inventario:
    activos: int
    reponer: int                  # bajo el mínimo (incluye sin stock)
    sin_stock: int
    valor: float
    ultimo_ajuste: date | None


def inventario(stock: pd.DataFrame) -> Inventario:
    """`stock` = src.inventario.stock_actual()."""
    act = stock[stock.activo]
    valor = act.stock_valorizado.where(act.stock_teorico > 0).fillna(0).sum()
    ult = act.fecha_ultimo_conteo.dropna()
    return Inventario(len(act), int(act.estado.isin(['Reponer', 'Sin stock']).sum()),
                      int((act.estado == 'Sin stock').sum()), float(valor), max(ult) if len(ult) else None)


# ---------------------------------------------------------------- Proveedores
@dataclass
class Proveedores:
    activos: int
    con_compras: int
    principal: str | None
    principal_pct: float | None
    tabla: pd.DataFrame


def proveedores(token: str, desde: date, hasta: date) -> Proveedores:
    prov = db.select(token, 'proveedores', ['rut_proveedor', 'nombre', 'telefono', 'activo'], order='nombre')
    p = db.select(token, 'compras', ['rut_proveedor', 'monto_total', 'estado_recepcion'],
                  filters=_periodo(desde, hasta, 'fecha_emision'))
    p['monto_total'] = _num(p.monto_total)
    cxp = cuentas_por_pagar(token)
    g = p.groupby('rut_proveedor').agg(documentos=('monto_total', 'size'), comprado=('monto_total', 'sum'),
                                        con_diferencias=('estado_recepcion', lambda s: int((s == 'CON_DIFERENCIAS').sum())))
    deuda = cxp.groupby('rut_proveedor').monto_total.sum()
    vencido = cxp[cxp.situacion == 'VENCIDO'].groupby('rut_proveedor').monto_total.sum()
    t = prov.set_index('rut_proveedor')
    t['documentos'] = g.documentos.reindex(t.index).fillna(0).astype(int)
    t['comprado'] = g.comprado.reindex(t.index).fillna(0.0)
    t['con_diferencias'] = g.con_diferencias.reindex(t.index).fillna(0).astype(int)
    t['por_pagar'] = deuda.reindex(t.index).fillna(0.0)
    t['vencido'] = vencido.reindex(t.index).fillna(0.0)
    t['activo'] = t.activo.astype(bool)
    t = t.reset_index().sort_values(['comprado', 'por_pagar', 'nombre'], ascending=[False, False, True])
    total = t.comprado.sum()
    principal = t.iloc[0] if total > 0 else None
    return Proveedores(int(t.activo.sum()), int((t.documentos > 0).sum()),
                       principal.nombre if principal is not None else None,
                       100 * principal.comprado / total if principal is not None else None,
                       t.reset_index(drop=True))
