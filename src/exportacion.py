"""Centro de exportación: Planilla de salida (formato de Planilla_Salida.xlsx) para un período.

Hojas:
- Control_Inventario_Bodega: por ingrediente, stock al inicio, entradas por compras,
  salidas por ventas (recetas), mermas, ajuste por conteo físico y stock al cierre.
- Resumen_Ventas_y_Compras: ventas por canal y medio de pago; compras por estado de pago.
- Origen_Datos: de dónde sale cada columna (trazabilidad).

Todo se lee con la sesión del usuario (RLS). El stock usa la misma regla que la vista
v_stock_actual: último conteo físico + movimientos posteriores (los del mismo día del
conteo ya están incluidos en lo contado).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from io import BytesIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src import db

ROJO, GRIS = 'B62F46', '74676C'
BORDE = Border(bottom=Side(style='thin', color='E9E2E5'))
LOTE = 150                                   # ids por consulta (largo de la URL)


@dataclass
class Salida:
    desde: date
    hasta: date
    inventario: pd.DataFrame
    ventas: pd.DataFrame
    compras: pd.DataFrame


# ---------------------------------------------------------------- Lectura y cálculo
def _num(s) -> pd.Series:
    return pd.to_numeric(s, errors='coerce').fillna(0.0)


def _stock_al(dia: date, conteos: pd.DataFrame, mov: pd.DataFrame, codigos) -> pd.Series:
    """Stock teórico al cierre de `dia` por ingrediente (último conteo ≤ día + movimientos posteriores ≤ día)."""
    c = conteos[conteos.fecha <= dia].sort_values('fecha').drop_duplicates('cod_ingrediente', keep='last')
    base = c.set_index('cod_ingrediente')
    fecha_conteo = base.fecha.reindex(codigos)
    stock = base.cantidad_contada.reindex(codigos).fillna(0.0)
    m = mov[mov.fecha <= dia]
    if not m.empty:
        corte = m.cod_ingrediente.map(fecha_conteo)
        m = m[corte.isna() | (m.fecha > corte)]
        stock = stock.add(m.groupby('cod_ingrediente').cantidad.sum().reindex(codigos).fillna(0.0))
    return stock


def datos_stock(token: str, hasta: date) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Ingredientes base (sin receta), conteos/ajustes y movimientos hasta `hasta` (para _stock_al)."""
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'categoria', 'cod_unidad', 'stock_minimo',
                                            'activo', 'cod_receta'], order='nombre')
    ing = ing[ing.cod_receta.isna()]                        # los elaborados con receta se controlan por sus ingredientes
    cab = db.select(token, 'conteos_inventario', ['id_conteo', 'fecha'], filters={'fecha': f'lte.{hasta}'})
    det = db.select(token, 'conteo_detalle', ['id_conteo', 'cod_ingrediente', 'cantidad_contada'])
    conteos = det.merge(cab, on='id_conteo')
    conteos['fecha'] = pd.to_datetime(conteos.fecha).dt.date
    conteos['cantidad_contada'] = _num(conteos.cantidad_contada)
    mov = db.select(token, 'v_movimientos_inventario', ['fecha', 'cod_ingrediente', 'tipo', 'cantidad'],
                    filters={'fecha': f'lte.{hasta}'})
    mov['fecha'] = pd.to_datetime(mov.fecha).dt.date
    mov['cantidad'] = _num(mov.cantidad)
    return ing, conteos, mov


def _inventario(token: str, desde: date, hasta: date) -> pd.DataFrame:
    ing, conteos, mov = datos_stock(token, hasta)
    cods = ing.cod_ingrediente.tolist()
    inicial = _stock_al(desde - timedelta(days=1), conteos, mov, cods)
    final = _stock_al(hasta, conteos, mov, cods)
    periodo = mov[(mov.fecha >= desde) & (mov.fecha <= hasta)]
    por_tipo = periodo.pivot_table(index='cod_ingrediente', columns='tipo', values='cantidad', aggfunc='sum')
    tipo = lambda t: por_tipo[t].reindex(cods).fillna(0.0) if t in por_tipo else pd.Series(0.0, index=cods)  # noqa: E731
    entradas, ventas, mermas = tipo('COMPRA'), -tipo('CONSUMO_VENTAS'), -tipo('MERMA')
    ajuste = final - inicial - entradas + ventas + mermas  # diferencia que dejó un conteo físico del período

    x = ing.set_index('cod_ingrediente')
    minimo = _num(x.stock_minimo)
    out = pd.DataFrame({
        'cod_ingrediente': cods,
        'nombre_ingrediente': x.nombre.values,
        'unidad': x.cod_unidad.values,
        'stock_inicial': inicial.values,
        'entradas_compras': entradas.values,
        'salidas_ventas': ventas.values,
        'mermas': mermas.values,
        'ajuste_conteo': ajuste.values,
        'stock_actual_teorico': final.values,
        'stock_minimo': minimo.values,
        'activo': x.activo.astype(bool).values,
    })
    num = ['stock_inicial', 'entradas_compras', 'salidas_ventas', 'mermas', 'ajuste_conteo', 'stock_actual_teorico',
           'stock_minimo']
    out[num] = out[num].round(3).where(out[num].abs() >= 0.0005, 0.0)
    # Desactivados sin movimientos en el período: no aportan al control
    hubo = out[['entradas_compras', 'salidas_ventas', 'mermas', 'ajuste_conteo']].ne(0).any(axis=1)
    out = out[out.activo | hubo | out.stock_actual_teorico.ne(0)].copy()
    out['estado_reposicion'] = [
        'INACTIVO' if not a else ('REPONER' if s <= m else 'STOCK SUFICIENTE')
        for a, s, m in zip(out.activo, out.stock_actual_teorico, out.stock_minimo)]
    return out.drop(columns='activo').reset_index(drop=True)


def _ventas(token: str, desde: date, hasta: date) -> pd.DataFrame:
    """Ventas no canceladas del período por canal y medio de pago."""
    v = db.select(token, 'ventas', ['id_venta', 'estado', 'sala', 'tipo_venta', 'origen'],
                  filters={'and': f'(fecha.gte.{desde},fecha.lte.{hasta})'})
    v = v[~v.estado.fillna('').str.lower().str.startswith(('cancel', 'anul'))]
    cols = ['canal', 'medio_pago', 'transacciones', 'monto']
    if v.empty:
        return pd.DataFrame(columns=cols)
    ids = v.id_venta.astype('int64').tolist()
    pagos = pd.concat([db.select(token, 'venta_pagos', ['id_venta', 'medio_pago', 'monto', 'cancelado'],
                                 filters={'id_venta': 'in.(' + ','.join(map(str, ids[i:i + LOTE])) + ')'})
                       for i in range(0, len(ids), LOTE)], ignore_index=True)
    pagos = pagos[~pagos.cancelado.astype(bool)]
    vacio = lambda s: s.where(s.notna() & s.astype(str).str.strip().ne(''))  # noqa: E731
    v['canal'] = vacio(v.origen).fillna(vacio(v.sala)).fillna(vacio(v.tipo_venta)).fillna('Sin canal')
    x = pagos.merge(v[['id_venta', 'canal']], on='id_venta')
    x['monto'] = _num(x.monto)
    out = (x.groupby(['canal', 'medio_pago'], as_index=False)
           .agg(transacciones=('id_venta', 'nunique'), monto=('monto', 'sum'))
           .sort_values(['canal', 'monto'], ascending=[True, False]))
    return out[cols].reset_index(drop=True)


def _compras(token: str, desde: date, hasta: date, hoy: date) -> pd.DataFrame:
    """Compras emitidas en el período por situación de pago (vencido = pendiente con vencimiento pasado)."""
    c = db.select(token, 'compras', ['estado_pago', 'fecha_vencimiento', 'monto_total'],
                  filters={'and': f'(fecha_emision.gte.{desde},fecha_emision.lte.{hasta})'})
    venc = pd.to_datetime(c.fecha_vencimiento, errors='coerce').dt.date
    c['estado'] = [
        'PAGADO' if e == 'PAGADO' else ('VENCIDO' if isinstance(f, date) and not pd.isna(f) and f < hoy else 'PENDIENTE')
        for e, f in zip(c.estado_pago, venc)]
    c['monto_total'] = _num(c.monto_total)
    g = c.groupby('estado').agg(boletas=('estado', 'size'), monto=('monto_total', 'sum'))
    orden = ['PAGADO', 'PENDIENTE', 'VENCIDO']
    return (g.reindex(orden).fillna(0).reset_index()
            .astype({'boletas': int}).rename(columns={'estado': 'estado_pago'}))


def calcular(token: str, desde: date, hasta: date, hoy: date | None = None) -> Salida:
    if desde > hasta:
        raise ValueError('La fecha "desde" es posterior a "hasta".')
    return Salida(desde, hasta, _inventario(token, desde, hasta), _ventas(token, desde, hasta),
                  _compras(token, desde, hasta, hoy or date.today()))


# ---------------------------------------------------------------- Excel
ETIQUETA_ESTADO = {'PAGADO': 'PAGADO', 'PENDIENTE': 'PENDIENTE (Por pagar)', 'VENCIDO': 'VENCIDO (Pendiente con plazo vencido)'}

ORIGEN = [
    # Pestaña, Columna, Tabla (Supabase), Columna origen, Cálculo / lógica, Rol
    ('Control_Inventario_Bodega', 'cod_ingrediente', 'ingredientes', 'cod_ingrediente', 'Código del ingrediente (automático, ING-0001)'),
    ('Control_Inventario_Bodega', 'nombre_ingrediente', 'ingredientes', 'nombre', 'Nombre del insumo'),
    ('Control_Inventario_Bodega', 'unidad', 'ingredientes', 'cod_unidad', 'Unidad en que se lleva el stock'),
    ('Control_Inventario_Bodega', 'stock_inicial', 'conteo_detalle + v_movimientos_inventario', 'cantidad_contada, cantidad',
     'Stock al cierre del día anterior al período: último conteo físico + movimientos posteriores'),
    ('Control_Inventario_Bodega', 'entradas_compras', 'compra_detalle (v_movimientos_inventario)', 'cantidad_recibida',
     'SUMA de lo RECIBIDO en el período, convertido a la unidad del ingrediente (equivalencias)'),
    ('Control_Inventario_Bodega', 'salidas_ventas', 'ventas FUDO + recetas (v_consumo_teorico)', 'cantidad',
     'SUMA(cantidad vendida × ingrediente de la receta ÷ rendimiento) en el período'),
    ('Control_Inventario_Bodega', 'mermas', 'mermas', 'cantidad', 'SUMA de mermas registradas en el período'),
    ('Control_Inventario_Bodega', 'ajuste_conteo', 'conteo_detalle', 'cantidad_contada',
     'Diferencia que dejó un conteo físico del período (lo contado reemplaza al teórico)'),
    ('Control_Inventario_Bodega', 'stock_actual_teorico', 'v_movimientos_inventario', '-',
     'Stock al cierre del período = inicial + entradas − salidas − mermas + ajuste'),
    ('Control_Inventario_Bodega', 'stock_minimo', 'ingredientes', 'stock_minimo', 'Mínimo definido para el ingrediente'),
    ('Control_Inventario_Bodega', 'estado_reposicion', '-', '-', 'SI(stock al cierre ≤ mínimo; "REPONER"; "STOCK SUFICIENTE")'),
    ('Resumen_Ventas_y_Compras', 'Canal / Origen', 'ventas', 'origen, sala, tipo_venta',
     'App de delivery si existe; si no, la sala; si no, el tipo de venta (FUDO)'),
    ('Resumen_Ventas_y_Compras', 'Medio de Pago', 'venta_pagos', 'medio_pago', 'Pagos no cancelados de ventas no canceladas'),
    ('Resumen_Ventas_y_Compras', 'Cantidad Transacciones', 'ventas', 'id_venta', 'CONTAR ventas distintas por canal y medio'),
    ('Resumen_Ventas_y_Compras', 'Monto Total Recaudado', 'venta_pagos', 'monto', 'SUMA(monto) por canal y medio de pago'),
    ('Resumen_Ventas_y_Compras', 'Estado de Pago', 'compras', 'estado_pago, fecha_vencimiento',
     'Compras emitidas en el período; VENCIDO = pendiente con vencimiento anterior a hoy'),
    ('Resumen_Ventas_y_Compras', 'Monto Compromiso', 'compras', 'monto_total', 'SUMA(monto_total) por estado (IVA incluido)'),
]


def _titulo(ws, texto: str, sub: str) -> None:
    ws['A1'] = texto
    ws['A1'].font = Font(bold=True, size=14, color=ROJO)
    ws['A2'] = sub
    ws['A2'].font = Font(italic=True, size=9, color=GRIS)


def _encabezado(ws, fila: int, nombres: list[str]) -> None:
    for j, n in enumerate(nombres, start=1):
        c = ws.cell(fila, j, n)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor=ROJO)
        c.alignment = Alignment(wrap_text=True, vertical='center')


def _filas(ws, fila: int, df: pd.DataFrame, formatos: dict[str, str]) -> int:
    for r in df.itertuples(index=False):
        for j, (col, v) in enumerate(zip(df.columns, r), start=1):
            c = ws.cell(fila, j, None if pd.isna(v) else (v.item() if hasattr(v, 'item') else v))
            c.border = BORDE
            if col in formatos:
                c.number_format = formatos[col]
        fila += 1
    return fila


def _total(ws, fila: int, valores: list) -> None:
    for j, v in enumerate(valores, start=1):
        c = ws.cell(fila, j, v)
        c.font = Font(bold=True)
        c.border = Border(top=Side(style='thin', color=ROJO))


def _anchos(ws, anchos: list[int]) -> None:
    for j, a in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(j)].width = a


def generar_excel(s: Salida, generado_por: str = '') -> bytes:
    sub = (f'Período: {s.desde:%d-%m-%Y} a {s.hasta:%d-%m-%Y} · Generado el {datetime.now():%d-%m-%Y %H:%M}'
           + (f' por {generado_por}' if generado_por else '') + ' · Gestor CSP')
    cant, clp = '#,##0.###', '"$"#,##0'
    wb = Workbook()

    ws = wb.active
    ws.title = 'Control_Inventario_Bodega'
    _titulo(ws, 'REPORTE DE CONTROL DE INVENTARIO Y BODEGA', sub)
    cols = list(s.inventario.columns)
    _encabezado(ws, 4, cols)
    fin = _filas(ws, 5, s.inventario, {c: cant for c in cols[3:10]})
    if s.inventario.empty:
        ws.cell(5, 1, 'Sin ingredientes registrados.').font = Font(italic=True, color=GRIS)
    ws.freeze_panes = 'C5'
    if fin > 5:
        ws.auto_filter.ref = f'A4:{get_column_letter(len(cols))}{fin - 1}'
    _anchos(ws, [15, 28, 8, 13, 13, 13, 11, 12, 15, 12, 19])

    ws = wb.create_sheet('Resumen_Ventas_y_Compras')
    _titulo(ws, 'RESUMEN DE VENTAS Y CUENTAS POR PAGAR', sub)
    ws['A4'] = '1. CONSOLIDADO DE VENTAS POR CANAL / MEDIO DE PAGO'
    ws['A4'].font = Font(bold=True, color=ROJO)
    _encabezado(ws, 5, ['Canal / Origen', 'Medio de Pago', 'Cantidad Transacciones', 'Monto Total Recaudado (CLP)'])
    fila = _filas(ws, 6, s.ventas, {'transacciones': '#,##0', 'monto': clp})
    if s.ventas.empty:
        ws.cell(fila, 1, 'Sin ventas en el período (se cargan desde FUDO).').font = Font(italic=True, color=GRIS)
        fila += 1
    _total(ws, fila, ['TOTAL INGRESOS VENTAS', None, int(s.ventas.transacciones.sum()) if not s.ventas.empty else 0,
                      float(s.ventas.monto.sum()) if not s.ventas.empty else 0])
    ws.cell(fila, 3).number_format, ws.cell(fila, 4).number_format = '#,##0', clp
    ws.cell(fila + 1, 1, 'Una venta pagada con dos medios cuenta como transacción en ambos.').font = \
        Font(italic=True, size=9, color=GRIS)

    fila += 3
    ws.cell(fila, 1, '2. ESTADO DE COMPRAS Y CUENTAS POR PAGAR (PROVEEDORES)').font = Font(bold=True, color=ROJO)
    _encabezado(ws, fila + 1, ['Estado de Pago', 'Cantidad Boletas', 'Monto Compromiso (CLP)'])
    comp = s.compras.assign(estado_pago=s.compras.estado_pago.map(ETIQUETA_ESTADO))
    fin = _filas(ws, fila + 2, comp, {'boletas': '#,##0', 'monto': clp})
    _total(ws, fin, ['TOTAL EGRESOS / COMPRAS', int(s.compras.boletas.sum()), float(s.compras.monto.sum())])
    ws.cell(fin, 2).number_format, ws.cell(fin, 3).number_format = '#,##0', clp
    _anchos(ws, [38, 26, 22, 28])

    ws = wb.create_sheet('Origen_Datos')
    _titulo(ws, 'MAPEO Y TRAZABILIDAD DE DATOS DE SALIDA', sub)
    _encabezado(ws, 4, ['Pestaña Reporte', 'Columna en Reporte', 'Tabla Origen (Supabase)', 'Columna Origen',
                        'Cálculo / Lógica Aplicada', 'Rol Autorizado'])
    origen = pd.DataFrame([(*o, 'GERENTE, ADMINISTRADOR') for o in ORIGEN])
    _filas(ws, 5, origen, {})
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical='top')
    _anchos(ws, [26, 22, 32, 24, 60, 24])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
