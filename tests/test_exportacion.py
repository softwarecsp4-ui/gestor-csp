"""2d: Exportación (Planilla de salida). Reusa el proxy de test_app_2b."""
import io, os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from datetime import date
import openpyxl
import pandas as pd
from streamlit.testing.v1 import AppTest
from src import exportacion as X


def q(sql):
    return psql(sql)


token = db.sign_in(db.rpc_service('correo_por_rut', {'p_rut': '11111111-1'}), PASSWORD)['access_token']

print('\n== Escenario controlado (ingrediente nuevo)')
q("INSERT INTO ingredientes (nombre, nombre_normalizado, cod_unidad, stock_minimo) VALUES ('Exp prueba', 'exp prueba', 'KG', 20)")
C = q("SELECT cod_ingrediente FROM ingredientes WHERE nombre = 'Exp prueba'")
q("INSERT INTO proveedores (rut_proveedor, nombre) VALUES ('77555111-9', 'Feria') ON CONFLICT DO NOTHING")
# conteo antes del período: 10 · compra en el período: 8 (recibe 5) · merma 2 · conteo dentro del período: 12
q("INSERT INTO conteos_inventario (fecha) VALUES ('2031-01-05'), ('2031-01-20') ON CONFLICT DO NOTHING")
q(f"""INSERT INTO conteo_detalle (id_conteo, cod_ingrediente, cantidad_contada)
      SELECT id_conteo, '{C}', CASE fecha WHEN '2031-01-05' THEN 10 ELSE 12 END FROM conteos_inventario WHERE fecha IN ('2031-01-05', '2031-01-20')""")
q("""INSERT INTO compras (rut_proveedor, tipo_documento, folio, fecha_emision, fecha_vencimiento, estado_pago, fecha_pago) VALUES
     ('77555111-9', 'FACTURA', 'X-1', '2031-02-03', '2031-02-10', 'PENDIENTE', NULL),
     ('77555111-9', 'FACTURA', 'X-2', '2031-02-04', NULL, 'PAGADO', '2031-02-04'),
     ('77555111-9', 'FACTURA', 'X-3', '2031-02-05', '2099-01-01', 'PENDIENTE', NULL)""")
q(f"""INSERT INTO compra_detalle (id_compra, cod_ingrediente, cod_unidad, cantidad_facturada, cantidad_recibida, precio_unitario)
      SELECT id_compra, '{C}', 'KG', 8, 5, 1000 FROM compras WHERE folio = 'X-1'
      UNION ALL SELECT id_compra, '{C}', 'KG', 1, 1, 500 FROM compras WHERE folio IN ('X-2', 'X-3')""")
q("INSERT INTO conteos_inventario (fecha) VALUES ('2031-02-15')")
q(f"INSERT INTO conteo_detalle (id_conteo, cod_ingrediente, cantidad_contada) SELECT id_conteo, '{C}', 12 FROM conteos_inventario WHERE fecha = '2031-02-15'")

s = X.calcular(token, date(2031, 2, 1), date(2031, 2, 28), hoy=date(2031, 3, 1))
r = s.inventario.set_index('cod_ingrediente').loc[C]
check('stock inicial = último conteo antes del período (12 del 20-ene)', r.stock_inicial == 12, r.to_dict())
check('entradas = lo RECIBIDO (5 + 1 + 1 = 7), no lo facturado', r.entradas_compras == 7, r.to_dict())
check('sin columna de mermas (ya no existe la tabla)', 'mermas' not in s.inventario.columns, list(s.inventario.columns))
check('stock al cierre = conteo del 15-feb (12)', r.stock_actual_teorico == 12, r.to_dict())
check('ajuste por conteo cuadra: 12 + 7 − 0 + ajuste = 12 → −7', r.ajuste_conteo == -7, r.to_dict())
check('bajo el mínimo (12 ≤ 20) → REPONER', r.estado_reposicion == 'REPONER')
comp = s.compras.set_index('estado_pago')
check('compras: 1 pagada, 1 pendiente al día, 1 vencida (al 01-03-2031)',
      comp.boletas.to_dict() == {'PAGADO': 1, 'PENDIENTE': 1, 'VENCIDO': 1}, comp.to_dict())
check('montos con IVA: vencida 8 × 1000 × 1,19 = 9.520', comp.monto['VENCIDO'] == 9520, comp.to_dict())

s2 = X.calcular(token, date(2031, 1, 6), date(2031, 1, 31), hoy=date(2031, 3, 1))
r2 = s2.inventario.set_index('cod_ingrediente').loc[C]
check('otro período: inicial 10 (conteo 05-ene), cierre 12 (conteo 20-ene), ajuste +2',
      (r2.stock_inicial, r2.stock_actual_teorico, r2.ajuste_conteo) == (10, 12, 2), r2.to_dict())

print('\n== Contra la base (datos de prueba completos)')
s = X.calcular(token, date(2020, 1, 1), date(2040, 12, 31))
inv = s.inventario.set_index('cod_ingrediente')
v = pd.DataFrame([l.split('|') for l in q("SELECT cod_ingrediente || '|' || round(stock_teorico, 3) FROM v_stock_actual").split()],
                 columns=['cod', 'stock']).set_index('cod').stock.astype(float)
comunes = inv.index.intersection(v.index)
dif = (inv.loc[comunes, 'stock_actual_teorico'] - v[comunes]).abs()
check(f'stock al cierre = vista v_stock_actual en los {len(comunes)} ingredientes', len(comunes) >= 5 and (dif < 0.001).all(),
      dif[dif >= 0.001].head().to_dict())
ident = inv.stock_inicial + inv.entradas_compras - inv.salidas_ventas + inv.ajuste_conteo - inv.stock_actual_teorico
check('identidad inicial + entradas − salidas + ajuste = cierre en todas las filas', (ident.abs() < 0.002).all())
check('hay salidas por ventas (recetas de las ventas FUDO de prueba)', (inv.salidas_ventas > 0).any())
total_sql = float(q("""SELECT COALESCE(sum(p.monto), 0) FROM venta_pagos p JOIN ventas v USING (id_venta)
                       WHERE NOT p.cancelado AND v.estado NOT ILIKE 'cancel%' AND v.estado NOT ILIKE 'anul%'"""))
check(f'ventas: total recaudado = SQL (${total_sql:,.0f})', abs(s.ventas.monto.sum() - total_sql) < 1 and total_sql > 0,
      (s.ventas.monto.sum(), total_sql))
check('compras: total = SQL', abs(s.compras.monto.sum() - float(q("SELECT sum(monto_total) FROM compras"))) < 1)
check('elaborados con receta no aparecen', not inv.index.isin(q("SELECT string_agg(cod_ingrediente, ' ') FROM ingredientes WHERE cod_receta IS NOT NULL").split()).any())

print('\n== Excel')
wb = openpyxl.load_workbook(io.BytesIO(X.generar_excel(s, 'Ana')))
check('3 hojas como Planilla_Salida', wb.sheetnames == ['Control_Inventario_Bodega', 'Resumen_Ventas_y_Compras', 'Origen_Datos'])
ws = wb['Control_Inventario_Bodega']
check('encabezados y período', ws['A1'].value.startswith('REPORTE DE CONTROL') and 'Período: 01-01-2020 a 31-12-2040' in ws['A2'].value
      and 'por Ana' in ws['A2'].value and ws['A4'].value == 'cod_ingrediente' and ws['H4'].value == 'stock_actual_teorico')
check('una fila por ingrediente', ws.max_row - 4 == len(s.inventario))
ws = wb['Resumen_Ventas_y_Compras']
textos = [c.value for row in ws.iter_rows() for c in row if c.value is not None]
check('totales de ventas y compras escritos', 'TOTAL INGRESOS VENTAS' in textos and 'TOTAL EGRESOS / COMPRAS' in textos
      and round(s.ventas.monto.sum()) in [round(t) for t in textos if isinstance(t, (int, float))])
check('Origen_Datos con rol autorizado', wb['Origen_Datos'].max_row >= 20 and wb['Origen_Datos']['F5'].value == 'GERENTE, ADMINISTRADOR')
vacio = X.Salida(date(2031, 1, 1), date(2031, 1, 2), s.inventario.iloc[0:0], s.ventas.iloc[0:0], s.compras.assign(boletas=0, monto=0.0))
check('período sin datos → planilla válida con avisos', 'Sin ventas en el período' in str(
      [c.value for row in openpyxl.load_workbook(io.BytesIO(X.generar_excel(vacio)))['Resumen_Ventas_y_Compras'].iter_rows() for c in row]))

print('\n== Pantalla')
def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)
def login(at, rut):
    at.text_input[0].input(rut); at.text_input[1].input(PASSWORD); at.button[0].click().run(); return at
at = app(); at.run(); login(at, '11111111-1')
check('menú: "Exportación" en lugar de "Reportes"', 'Exportación' in [b.label for b in at.button] and 'Reportes' not in [b.label for b in at.button])
at.session_state['nav_page'] = 'Exportación'; at.run()
at.date_input(key='exp_desde').set_value(date(2020, 1, 1)); at.date_input(key='exp_hasta').set_value(date(2040, 12, 31))
[b for b in at.button if b.label == 'Generar planilla'][0].click().run()
check('genera la vista previa sin errores (3 tablas)', not at.exception and len(at.dataframe) == 3, [str(e.value)[:300] for e in at.exception])
check('botón de descarga', any('Descargar planilla Excel' in str(getattr(x, 'label', '')) for x in at.get('download_button')))
at.date_input(key='exp_hasta').set_value(date(2040, 12, 30)).run()
check('cambiar el período avisa que la vista previa es de otro período', any('Pulsa "Generar planilla"' in str(w.value) for w in at.warning))
at.date_input(key='exp_desde').set_value(date(2040, 12, 31)).run()
[b for b in at.button if b.label == 'Generar planilla'][0].click().run()
check('"Desde" posterior a "Hasta" → error claro', any('posterior' in str(e.value) for e in at.error))
at = app(); at.run(); login(at, '22222222-2')
check('Funcionario no ve "Exportación"', 'Exportación' not in [b.label for b in at.button])

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
