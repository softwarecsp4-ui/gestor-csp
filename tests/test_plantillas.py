import os, sys
from datetime import date
from io import BytesIO
ROOT = sys.argv[1]; sys.path.insert(0, ROOT); os.chdir(ROOT)
import pandas as pd
from openpyxl import load_workbook, Workbook
from src import plantillas as P

R = []
def check(n, c, d=''):
    R.append((n, bool(c))); print(('  OK   ' if c else '  FALLA') + ' ' + n + (f' — {d}' if d and not c else ''))

L = P.Listas(
    proveedores=['76123456-0 · Distribuidora Sur'], ingredientes=['Cebolla', 'Lomo', 'Arroz'],
    unidades=['KG', 'G', 'L', 'UN', 'CAJA', 'SACO'], categorias=['Verduras', 'Carnes', 'Lácteos'],
    medios_pago=['Efectivo', 'Débito', 'Transferencia'],
    unidad_tipo={'KG': 'masa', 'G': 'masa', 'L': 'volumen', 'UN': 'unidad', 'CAJA': 'empaque', 'SACO': 'empaque'},
    ruts={'76123456-0': True, '96543210-8': False},
    ing_info={'cebolla': {'nombre': 'Cebolla', 'unidad': 'KG', 'activo': True, 'con_receta': False},
              'lomo': {'nombre': 'Lomo', 'unidad': 'KG', 'activo': True, 'con_receta': False},
              'arroz': {'nombre': 'Arroz', 'unidad': 'KG', 'activo': True, 'con_receta': False},
              'salsa huancaina': {'nombre': 'Salsa huancaína', 'unidad': 'G', 'activo': True, 'con_receta': True},
              'ajo viejo': {'nombre': 'Ajo viejo', 'unidad': 'KG', 'activo': False, 'con_receta': False}},
    conversiones={('arroz', 'SACO')},
    boletas={('76123456-0', 'FACTURA', '555')},
)

print('== Plantilla vacía')
x = P.generar_excel(['proveedores', 'compras', 'ingredientes'], listas=L)
wb = load_workbook(BytesIO(x))
check('hojas en orden de módulos + instrucciones + listas oculta',
      wb.sheetnames == ['Instrucciones', 'Compras', 'Ingredientes', 'Proveedores', 'Listas'] and wb['Listas'].sheet_state == 'hidden', wb.sheetnames)
ws = wb['Compras']
check('encabezados en fila 3 con * en obligatorias', ws['A3'].value == 'Proveedor *' and ws['C3'].value == 'N° Boleta/Factura')
check('N° Boleta/Factura con formato texto', ws['C4'].number_format == '@')
check('fechas dd-mm-aaaa', ws['D4'].number_format == 'DD-MM-YYYY')
dv = {str(d.sqref).split(':')[0]: d for d in ws.data_validations.dataValidation}
listas_estrictas = {k: d.formula1 for k, d in dv.items() if d.type == 'list'}
check('listas estrictas: proveedor, tipo, estado, medio, IVA, ingrediente, unidad',
      set(listas_estrictas) == {'A4', 'B4', 'F4', 'H4', 'I4', 'K4', 'L4'} and all(d.showErrorMessage for d in dv.values()), listas_estrictas)
check('fechas validadas', dv['D4'].type == 'date' and dv['G4'].type == 'date')
check('vencimiento ≥ emisión', dv['E4'].type == 'custom' and 'E4>=D4' in dv['E4'].formula1, dv['E4'].formula1)
check('cantidad > 0, precio ≥ 0, total del documento ≥ 0', dv['M4'].type == 'decimal' and dv['M4'].operator == 'greaterThan'
      and dv['N4'].operator == 'greaterThanOrEqual' and dv['J4'].type == 'decimal')
check('largo máximo del N° (30)', dv['C4'].type == 'textLength' and dv['C4'].formula1 == '30')
check('ayuda al seleccionar la celda', dv['K4'].showInputMessage and 'Ingredientes' in dv['K4'].prompt)
nombres = wb.defined_names
check('listas con nombre dinámico (OFFSET)', 'lista_proveedores' in nombres and 'OFFSET' in nombres['lista_proveedores'].attr_text)
lst = wb['Listas']
col_ing = [c for c in lst[1] if c.value == 'ingredientes'][0].column_letter
vals = [lst[f'{col_ing}{i}'].value for i in range(2, 7)]
check('lista de ingredientes = los de la base + fórmula a la hoja Ingredientes',
      vals[:3] == ['Cebolla', 'Lomo', 'Arroz'] and str(vals[3]).startswith('=IF(Ingredientes!$A4'), vals)
col_prov = [c for c in lst[1] if c.value == 'proveedores'][0].column_letter
check('lista de proveedores incluye los nuevos de la hoja Proveedores ("RUT · Nombre")',
      '&" · "&Proveedores!$B4' in str(lst[f'{col_prov}3'].value), lst[f'{col_prov}3'].value)
wi = wb['Ingredientes']
check('Ingredientes sin Código; nombres nuevos de columnas',
      [wi.cell(3, j).value for j in range(1, 8)] == ['Nombre *', 'Categoría', 'Unidad de stock *', 'Stock mínimo',
                                                     '¿Se prepara en cocina? (Sí/No)', 'Envase de compra (opcional)', 'Contenido de 1 envase (en unidad de stock)'],
      [wi.cell(3, j).value for j in range(1, 8)])
dvi = {str(d.sqref).split(':')[0]: d for d in wi.data_validations.dataValidation}
check('Ingredientes: categoría, unidad, elaborado y envase con lista', all(dvi[k].type == 'list' for k in ('B4', 'C4', 'E4', 'F4')))
wp = wb['Proveedores']
check('Proveedores: "Giro (actividad según SII)" y "Persona de contacto"', wp['C3'].value == 'Giro (actividad según SII)' and wp['D3'].value == 'Persona de contacto')
check('lectura de plantilla vacía = sin datos', P.leer_excel(x) == {})

print('== Ida y vuelta con datos')
compras = pd.DataFrame([
    {'rut_proveedor': '76.123.456-0', 'tipo_documento': 'Factura', 'folio': '0012345678901', 'fecha_emision': date(2026, 12, 2),
     'medio_pago': 'transferencia', 'ingrediente': 'cebolla', 'cod_unidad': 'KG', 'cantidad_facturada': 10, 'precio_unitario': 990},
    {'rut_proveedor': '76.123.456-0', 'tipo_documento': 'Factura', 'folio': '0012345678901', 'fecha_emision': date(2026, 12, 2),
     'medio_pago': 'transferencia', 'ingrediente': 'Arroz', 'cod_unidad': 'SACO', 'cantidad_facturada': 2, 'precio_unitario': 25000},
    {'rut_proveedor': '77.555.111-9', 'tipo_documento': 'Sin documento', 'folio': None, 'fecha_emision': date(2026, 12, 3),
     'estado_pago': 'Pagado', 'ingrediente': 'Cilantro', 'cod_unidad': 'UN', 'cantidad_facturada': 3, 'precio_unitario': 500},
    {'rut_proveedor': '77.555.111-9', 'tipo_documento': 'Sin documento', 'folio': None, 'fecha_emision': date(2026, 12, 3),
     'estado_pago': 'Pagado', 'ingrediente': 'Papa', 'cod_unidad': 'SACO', 'cantidad_facturada': 1, 'precio_unitario': 18000},
    {'rut_proveedor': '77.555.111-9', 'tipo_documento': 'Sin documento', 'folio': None, 'fecha_emision': date(2026, 12, 3),
     'estado_pago': 'Pagado', 'ingrediente': 'Lomo', 'cod_unidad': 'G', 'cantidad_facturada': 500, 'precio_unitario': 12},
])
prov = pd.DataFrame([{'rut_proveedor': '77555111-9', 'nombre': 'Feria Lo Valledor', 'giro': 'Verdulería'}])
ingr = pd.DataFrame([{'nombre': 'Cilantro', 'cod_unidad': 'UN', 'categoria': 'verduras', 'es_elaborado': 'No'},
                     {'nombre': 'Papa', 'cod_unidad': 'KG', 'envase': 'SACO', 'contenido_envase': 25}])
x = P.generar_excel(['compras', 'ingredientes', 'proveedores'], {'compras': compras, 'ingredientes': ingr, 'proveedores': prov}, L)
wb = load_workbook(BytesIO(x))
check('el RUT suelto se escribe como "RUT · Nombre" de la lista', wb['Compras']['A4'].value == '76123456-0 · Distribuidora Sur', wb['Compras']['A4'].value)
d = P.leer_excel(x)
check('lee las 3 hojas', set(d) == {'compras', 'ingredientes', 'proveedores'}, set(d))
check('filas reales del Excel', list(d['compras']['_fila']) == [4, 5, 6, 7, 8], list(d['compras']['_fila']))
check('N° largo con ceros a la izquierda intacto', d['compras']['folio'][0] == '0012345678901', d['compras']['folio'][0])
n, e = P.revisar(d, L)
check('todo válido (proveedor e ingredientes nuevos del mismo archivo, SACO con equivalencia, G→KG)', e == [], e)
c = n['compras']
check('RUT desde "RUT · Nombre"', c['rut_proveedor'][0] == '76123456-0')
check('tipo a código', list(c['tipo_documento'][:3]) == ['FACTURA', 'FACTURA', 'SIN_DOCUMENTO'])
check('medio de pago al nombre de la lista', c['medio_pago'][0] == 'Transferencia', c['medio_pago'][0])
check('ingrediente al nombre del catálogo', c['ingrediente'][0] == 'Cebolla')
check('Pagado sin fecha de pago → fecha de emisión', c['fecha_pago'][2] == date(2026, 12, 3), c['fecha_pago'][2])
check('estado por defecto PENDIENTE', c['estado_pago'][0] == 'PENDIENTE')
i = n['ingredientes']
check('categoría al nombre de la lista', i['categoria'][0] == 'Verduras', i['categoria'][0])
check('elaborado vacío → No', list(i['es_elaborado']) == [False, False])

print('== Errores de formato (hoja, fila, columna)')
malo = pd.DataFrame([
    {'rut_proveedor': '76.123.456-1', 'tipo_documento': 'Factura', 'folio': '', 'fecha_emision': '32-13-2026',
     'ingrediente': 'Cebolla', 'cod_unidad': 'kg', 'cantidad_facturada': 'diez', 'precio_unitario': -5, 'fecha_pago': '01-12-2026'},
    {'rut_proveedor': '76123456-0', 'tipo_documento': 'Factur', 'folio': '9', 'fecha_emision': '02-12-2026',
     'ingrediente': '', 'cod_unidad': 'KG', 'cantidad_facturada': 0, 'precio_unitario': 1},
    {'rut_proveedor': '76123456-0', 'tipo_documento': 'Boleta', 'folio': '9', 'fecha_emision': '02-12-2026', 'fecha_vencimiento': '01-12-2026',
     'ingrediente': 'Lomo', 'cod_unidad': 'KG', 'cantidad_facturada': '1,5', 'precio_unitario': '12.500'},
    {'rut_proveedor': '76123456-0', 'tipo_documento': 'Boleta', 'folio': '9', 'fecha_emision': '03-12-2026',
     'ingrediente': 'lomo', 'cod_unidad': 'KG', 'cantidad_facturada': 2, 'precio_unitario': 100, 'observacion': 'x' * 501},
])
n, e = P.normalizar('compras', malo)
msgs = {(x['fila'], x['columna']): x['mensaje'] for x in e}
esperados = {
    (4, 'Fecha de emisión'): 'Fecha no válida',
    (4, 'Cantidad facturada'): 'No es un número', (4, 'Precio unitario'): 'No puede ser negativo',
    (4, 'N° Boleta/Factura'): 'Falta el N°', (4, 'Fecha de pago'): 'estado es Pendiente',
    (5, 'Tipo de documento'): 'no es válido', (5, 'Ingrediente'): 'Campo obligatorio',
    (5, 'Cantidad facturada'): 'mayor que 0', (6, 'Fecha de vencimiento'): 'anterior a la emisión',
    (7, 'Fecha de emisión'): 'valores distintos', (6, 'Ingrediente'): 'aparece dos veces',
    (7, 'Observación'): 'Máximo 500',
}
for k, txt in esperados.items():
    check(f'fila {k[0]} · {k[1]} → "{txt}"', k in msgs and txt.lower() in msgs[k].lower(), msgs.get(k))
check('1,5 y 12.500 se leen bien', n['cantidad_facturada'][2] == 1.5 and n['precio_unitario'][2] == 12500)
check('unidad en mayúsculas', n['cod_unidad'][0] == 'KG')

p, e = P.normalizar('proveedores', pd.DataFrame([{'rut_proveedor': '77555111-9', 'nombre': 'A', 'email': 'malo'},
                                                  {'rut_proveedor': '77.555.111-9', 'nombre': 'B'}]))
check('proveedores: RUT repetido (con y sin puntos) y correo inválido',
      sum('repetido' in x['mensaje'] for x in e) == 2 and any('Correo' in x['mensaje'] for x in e), e)
i, e = P.normalizar('ingredientes', pd.DataFrame([{'nombre': 'Ají', 'cod_unidad': 'KG'}, {'nombre': 'aji', 'cod_unidad': 'KG', 'envase': 'SACO'},
                                                   {'nombre': 'Sal', 'cod_unidad': 'KG', 'envase': 'KG', 'contenido_envase': 1}]))
check('ingredientes: nombre repetido sin importar mayúsculas ni tildes', sum('repetido' in x['mensaje'] for x in e) == 2, e)
check('ingredientes: envase sin contenido y envase = unidad de stock',
      any('cuánto trae' in x['mensaje'] for x in e) and any('distinto a la unidad' in x['mensaje'] for x in e), e)

_, e = P.revisar({'compras': malo}, L)
check('Compras: RUT no registrado e inválido → "RUT no válido"',
      any(x['fila'] == 4 and x['columna'] == 'Proveedor' and 'RUT no válido' in x['mensaje'] for x in e))
L2 = P.Listas(**{**L.__dict__, 'ruts': {**L.ruts, '76123456-8': True}})
_, e = P.revisar({'compras': pd.DataFrame([{**malo.iloc[2].to_dict(), 'rut_proveedor': '76123456-8 · Antiguo', 'fecha_vencimiento': None}])}, L2)
check('Compras: proveedor ya registrado con DV inválido se acepta', not any(x['columna'] == 'Proveedor' for x in e), e)

print('== Revisión contra catálogos y entre hojas')
c = pd.DataFrame([
    {'rut_proveedor': '96.543.210-8', 'tipo_documento': 'Factura', 'folio': '1', 'fecha_emision': '02-12-2026',
     'ingrediente': 'Salsa huancaína', 'cod_unidad': 'G', 'cantidad_facturada': 1, 'precio_unitario': 1},
    {'rut_proveedor': '12.345.678-5', 'tipo_documento': 'Factura', 'folio': '2', 'fecha_emision': '02-12-2026', 'medio_pago': 'Bitcoin',
     'ingrediente': 'Tomate', 'cod_unidad': 'KG', 'cantidad_facturada': 1, 'precio_unitario': 1},
    {'rut_proveedor': '76.123.456-0', 'tipo_documento': 'Factura', 'folio': '555', 'fecha_emision': '02-12-2026',
     'ingrediente': 'Cebolla', 'cod_unidad': 'CAJA', 'cantidad_facturada': 1, 'precio_unitario': 1},
    {'rut_proveedor': '76.123.456-0', 'tipo_documento': 'Factura', 'folio': '556', 'fecha_emision': '02-12-2026',
     'ingrediente': 'Ajo viejo', 'cod_unidad': 'L', 'cantidad_facturada': 1, 'precio_unitario': 1},
])
ing = pd.DataFrame([{'nombre': 'Lomo', 'cod_unidad': 'KG', 'categoria': 'Inventada'}])
pr = pd.DataFrame([{'rut_proveedor': '76123456-0', 'nombre': 'Repetido'}])
_, e = P.revisar({'compras': c, 'ingredientes': ing, 'proveedores': pr}, L)
msgs = {(x['hoja'], x['fila'], x['columna']): x['mensaje'] for x in e}
esperados = {
    ('Compras', 4, 'Proveedor'): 'desactivado', ('Compras', 4, 'Ingrediente'): 'elaborado con receta',
    ('Compras', 5, 'Proveedor'): 'no está registrado', ('Compras', 5, 'Medio de pago'): 'no es un medio de pago activo',
    ('Compras', 5, 'Ingrediente'): 'no está registrado', ('Compras', 6, 'Unidad de compra'): 'cuántos KG trae 1 CAJA de Cebolla',
    ('Compras', 6, 'N° Boleta/Factura'): 'ya está cargada', ('Compras', 7, 'Ingrediente'): 'desactivado',
    ('Compras', 7, 'Unidad de compra'): 'cuántos KG trae 1 L',
    ('Ingredientes', 4, 'Nombre'): 'ya existe', ('Ingredientes', 4, 'Categoría'): 'no existe',
    ('Proveedores', 4, 'RUT'): 'ya existe',
}
for k, txt in esperados.items():
    check(f'{k[0]} fila {k[1]} · {k[2]} → "{txt}"', k in msgs and txt.lower() in msgs[k].lower(), msgs.get(k))
check('errores ordenados por hoja (Compras, Ingredientes, Proveedores)',
      [x['hoja'] for x in e] == sorted([x['hoja'] for x in e], key=['Compras', 'Ingredientes', 'Proveedores'].index))

print('== Archivos no válidos')
try:
    P.leer_excel(b'no es excel'); check('archivo corrupto rechazado', False)
except ValueError as ex:
    check('archivo corrupto → mensaje claro', 'No se pudo abrir' in str(ex))
wb = Workbook(); wb.active.title = 'Hoja1'; b = BytesIO(); wb.save(b)
try:
    P.leer_excel(b.getvalue()); check('Excel ajeno rechazado', False)
except ValueError as ex:
    check('Excel sin hojas de plantilla → mensaje claro', 'no tiene hojas' in str(ex))
wb = load_workbook(BytesIO(P.generar_excel(['proveedores']))); wb['Proveedores']['A3'] = 'Rut del proveedor'; b = BytesIO(); wb.save(b)
try:
    P.leer_excel(b.getvalue()); check('encabezado modificado rechazado', False)
except ValueError as ex:
    check('encabezado modificado → mensaje claro', 'encabezados' in str(ex))

f = [n for n, ok in R if not ok]
print(f'\nRESULTADO: {len(R) - len(f)}/{len(R)} OK' + (f' — fallas: {f}' if f else ''))

print('== Guías')
wb = load_workbook(BytesIO(P.generar_excel(['compras', 'ingredientes'], listas=L)))
texto = ' '.join(str(c.value) for c in wb['Instrucciones']['A'] if c.value)
check('Instrucciones con ejemplos (ají por kilo, papas por saco, peso variable, preparado en cocina)',
      all(t in texto for t in ('Ají amarillo', 'Papas', 'promedio', 'Se prepara en cocina')))
dvi = {str(d.sqref).split(':')[0]: d for d in wb['Ingredientes'].data_validations.dataValidation}
check('títulos de ayuda de Excel ≤ 32 caracteres', all(len(d.promptTitle or '') <= 32 and len(d.errorTitle or '') <= 32 for d in dvi.values()))
check('ayuda del envase explica "cobra por envase"', 'COBRA' in dvi['F4'].prompt, dvi['F4'].prompt)
print('== IVA y totales')
def fila(**k):
    base = {'rut_proveedor': '76123456-0', 'tipo_documento': 'Factura', 'folio': 'F1', 'fecha_emision': '05-12-2026',
            'ingrediente': 'Cebolla', 'cod_unidad': 'KG', 'cantidad_facturada': 1, 'precio_unitario': 1000}
    return {**base, **k}
n, e = P.revisar({'compras': pd.DataFrame([fila(), fila(folio='B1', tipo_documento='Boleta'), fila(folio=None, tipo_documento='Sin documento')])}, L)
check('IVA por defecto: Factura No, Boleta Sí, Sin documento no aplica', list(n['compras'].precios_con_iva) == [False, True, None]
      and e == [], (list(n['compras'].precios_con_iva), e))
t = P.totales(n['compras'], 0.19)
check('totales: factura 1000 neto → 1190; boleta 1000 con IVA → neto 840; sin documento 1000',
      [(r['neto'], r['iva'], r['total']) for r in t.to_dict('records')] == [(1000, 190, 1190), (840, 160, 1000), (1000, 0, 1000)],
      t[['neto', 'iva', 'total']].values.tolist())
n, e = P.revisar({'compras': pd.DataFrame([fila(precio_unitario=1190, precios_con_iva='Sí', cantidad_facturada=2)])}, L)
check('factura con precios con IVA: total 2380 y se guarda neto 1000', P.totales(n['compras'], 0.19).total[0] == 2380
      and P.precio_a_guardar('FACTURA', True, 1190, 0.19) == 1000.0)
_, e = P.revisar({'compras': pd.DataFrame([fila(folio='B2', tipo_documento='Boleta', precios_con_iva='No')])}, L)
check('boleta marcada "No incluye IVA" → error', any('siempre muestran los precios con IVA' in x['mensaje'] for x in e), e)
_, e = P.revisar({'compras': pd.DataFrame([fila(total_documento=1195)])}, L)
check('total del documento ±10 → sin aviso', e == [], e)
_, e = P.revisar({'compras': pd.DataFrame([fila(total_documento=11900)])}, L)
check('total del documento distinto → error en esa columna con ambos montos',
      any(x['columna'] == 'Total del documento' and '$1.190' in x['mensaje'] and '$11.900' in x['mensaje'] for x in e), e)
_, e = P.revisar({'compras': pd.DataFrame([fila(total_documento=1190), fila(ingrediente='Lomo', total_documento=2000)])}, L)
check('misma boleta con dos totales del documento distintos → error', any('valores distintos' in x['mensaje'] for x in e), e)
print('== Cantidades y precios inusuales (retroalimentación: factura con 6.456 kg y atún a $1)')
L3 = P.Listas(**{**L.__dict__, 'ultimo_precio': {('cebolla', 'KG'): 1000.0, ('lomo', 'KG'): 8000.0},
                 'vendedores': {'lomo': {'76123456-0'}}})
def rev(**kw):
    return P.revisar({'compras': pd.DataFrame([fila(**kw)])}, L3)[1]
def msg(e, col):
    return ' '.join(x['mensaje'] for x in e if x['columna'] == col)
e = rev(ingrediente='Cebolla', cod_unidad='KG', cantidad_facturada=3111, precio_unitario=1)
check('precio de $1 → error', 'Precio sospechoso' in msg(e, 'Precio unitario'), e)
check('3.111 kg → cantidad muy alta', 'Cantidad muy alta' in msg(e, 'Cantidad facturada'), e)
e = rev(ingrediente='Cebolla', cod_unidad='KG', cantidad_facturada=3111, precio_unitario=1000, observacion='Confirmado: compra grande')
check('"confirmado" en Observación acepta una cantidad alta', 'Cantidad muy alta' not in msg(e, 'Cantidad facturada'), e)
e = rev(ingrediente='Cebolla', cod_unidad='KG', cantidad_facturada=10, precio_unitario=9000)
check('precio 9 veces el de la última compra → error', 'muy distinto' in msg(e, 'Precio unitario'), e)
e = rev(ingrediente='Cebolla', cod_unidad='KG', cantidad_facturada=10, precio_unitario=1200)
check('precio cercano al anterior → sin error de precio', msg(e, 'Precio unitario') == '', e)
e = rev(ingrediente='Lomo', cod_unidad='KG', cantidad_facturada=10, precio_unitario=8000, rut_proveedor='96.543.210-8')
check('proveedor que nunca vendió ese ingrediente → error', 'nunca había vendido' in msg(e, 'Ingrediente'), e)
e = rev(ingrediente='Lomo', cod_unidad='KG', cantidad_facturada=10, precio_unitario=8000)
check('proveedor habitual → sin error', 'nunca había vendido' not in msg(e, 'Ingrediente'), e)
e = rev(ingrediente='Cebolla', cod_unidad='CAJA', cantidad_facturada=3.5, precio_unitario=5000)
check('3,5 cajas → debe ser entero', 'número entero' in msg(e, 'Cantidad facturada'), e)
e = rev(ingrediente='Cebolla', cod_unidad='KG', cantidad_facturada=3.5, precio_unitario=1000)
check('3,5 kg se acepta', 'entero' not in msg(e, 'Cantidad facturada'), e)
e = rev(ingrediente='Cebolla', cod_unidad='G', cantidad_facturada=500000, precio_unitario=1)
check('500.000 g = 500 kg no es "muy alto"', 'muy alta' not in msg(e, 'Cantidad facturada'), e)

print(f'\nRESULTADO FINAL: {sum(ok for _, ok in R)}/{len(R)} OK')
