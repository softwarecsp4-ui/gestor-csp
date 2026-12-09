"""Entrega 2 del Paso 3: plantilla de recetas, carga, preparaciones, porciones, página Recetas.
Reusa el proxy de test_app_2b. Requiere rev10 y rev11."""
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from io import BytesIO
from datetime import date
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest
from src import fudo as F, recetas as R, inventario as INV

DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'Archivos no correspondientes', 'Documentos de proyecto')
PRODUCTOS = open(os.path.join(DOCS, 'Supabase - SQL files', 'productos.xlsx'), 'rb').read()


def q(sql):
    return psql(sql)


def tok(rut):
    return db.sign_in(db.rpc_service('correo_por_rut', {'p_rut': rut}), PASSWORD)['access_token']


def falla(fn):
    try:
        fn(); return None
    except R.RecetaError as e:
        return e


TA, TF = tok('11111111-1'), tok('22222222-2')
carta = F.leer(PRODUCTOS, 'productos.xlsx')
F.cargar_carta(TA, carta, F.comparar_carta(carta.datos['productos'], F.carta_actual(TA),
                                           db.select(TA, 'producto_alias', ['nombre_normalizado', 'cod_producto'])))

print('\n== Plantilla')
d = R.cargar_datos(TA)
cats = R.categorias_carta(d)
check('86 platos en la carta (80 activos) y sus categorías', len(d.platos) == 86 and len(cats) >= 10, (len(d.platos), cats))
wb = load_workbook(BytesIO(R.generar_plantilla(d, cats)))
hojas_cat = [ws for ws in wb.worksheets if ws.title not in R.RESERVADAS]
nombres = [c.value for ws in hojas_cat for c in ws['A'][3:] if c.value]
check('hojas: Instrucciones, Índice, una por categoría, Preparaciones, Ingredientes nuevos y Listas oculta',
      wb.sheetnames[:2] == ['Instrucciones', 'Índice'] and 'Preparaciones' in wb.sheetnames
      and 'Ingredientes nuevos' in wb.sheetnames and wb['Listas'].sheet_state == 'hidden' and len(hojas_cat) == len(cats),
      wb.sheetnames)
check('solo platos activos sin receta: 77 (80 activos; Lomo Saltado, Fetuccini y Jugo Maracuyá ya tienen)',
      len(nombres) == 77 and 'Lomo Saltado' not in nombres and 'Papas Fritas Grande' in nombres, len(nombres))
pp = wb['PARA PICAR']
fila_pf = [c.row for c in pp['A'] if c.value == 'Papas Fritas Grande'][0]
check('bloque de 8 filas con fórmula de estado', str(pp.cell(fila_pf, 5).value).startswith('=IF(COUNTA(B')
      and f'B{fila_pf + 7})' in pp.cell(fila_pf, 5).value)
idx = wb['Índice']
check('Índice con links a cada hoja y contador', str(idx['A4'].hyperlink.location if idx['A4'].hyperlink.location else idx['A4'].hyperlink.target).startswith("'")
      or '#' in str(idx['A4'].hyperlink.target) or idx['A4'].hyperlink is not None and 'COUNTIF' in str(idx['C4'].value), str(idx['C4'].value))
check('listas desplegables de ingrediente y unidad', any('L_INGREDIENTES' in str(v.formula1) for v in pp.data_validations.dataValidation)
      and any('L_UNIDADES' in str(v.formula1) for v in pp.data_validations.dataValidation))
w2 = load_workbook(BytesIO(R.generar_plantilla(d, ['CARNE Y SAZÓN'], incluir_con_receta=True)))
cs = w2[[n for n in w2.sheetnames if n not in R.RESERVADAS][0]]
fl = [c.row for c in cs['A'] if c.value == 'Lomo Saltado'][0]
check('con "incluir con receta": solo esa categoría y Lomo Saltado trae su receta',
      len([n for n in w2.sheetnames if n not in R.RESERVADAS]) == 1 and cs.cell(fl, 2).value == 'Lomo Liso'
      and cs.cell(fl + 2, 2).value is not None, [cs.cell(fl + i, 2).value for i in range(4)])


def llenar(wb, malos=False):
    pp = wb['PARA PICAR']
    def bloque(nombre):
        return [c.row for c in pp['A'] if c.value == nombre][0]
    f = bloque('Papas Fritas Grande')
    for i, (ing, cant, un) in enumerate([('Papa', 226, 'G'), ('Salsa criolla', 30, 'G'), ('Sal', 1, 'CDA')]):
        pp.cell(f + i, 2, ing); pp.cell(f + i, 3, cant); pp.cell(f + i, 4, un)
    f = bloque('Salchipapa Grande')
    pp.cell(f, 2, 'papa'); pp.cell(f, 3, '226'); pp.cell(f + 1, 2, 'Huevo'); pp.cell(f + 1, 3, 1)   # unidad vacía = la del ingrediente
    pe = wb['POLLO EN SU PUNTO']
    f = [c.row for c in pe['A'] if c.value == 'Pollo Broaster'][0]
    pe.cell(f, 2, 'Papa'); pe.cell(f, 3, 0.2); pe.cell(f, 4, 'KG')
    pr = wb['Preparaciones']
    for i, (a, b, c, ing, cant, un) in enumerate([('Salsa criolla', 'G', None, 'Cebolla morada', 500, 'G'),
                                                  (None, None, None, 'Jugo de limón', 100, 'ML'),
                                                  (None, None, None, 'Sal', 1, 'CDA')]):
        for j, v in enumerate((a, b, c, ing, cant, un), 1):
            pr.cell(4 + i, j, v)
    ni = wb['Ingredientes nuevos']
    for i, (n, u) in enumerate([('Papa', 'KG'), ('Jugo de limón', 'ML')]):
        ni.cell(4 + i, 1, n); ni.cell(4 + i, 3, u)
    if malos:
        f = bloque('Salchipollo')
        for i, (ing, cant, un) in enumerate([('Ingrediente fantasma', 1, 'G'), ('Papa', -5, 'G'), ('Huevo', 50, 'G'),
                                             ('Cebolla morada', 10, 'G'), ('Cebolla morada', 5, 'G')]):
            pp.cell(f + i, 2, ing); pp.cell(f + i, 3, cant); pp.cell(f + i, 4, un)
        pp.cell(f + 8 + 30, 1, 'Plato que no existe'); pp.cell(f + 8 + 30, 2, 'Papa'); pp.cell(f + 8 + 30, 3, 1)
    b = BytesIO(); wb.save(b); return b.getvalue()


print('\n== Lectura y validación')
malo = R.leer_plantilla(llenar(load_workbook(BytesIO(R.generar_plantilla(d, cats))), malos=True), d)
msgs = ' | '.join(e['mensaje'] for e in malo.errores)
check('errores: ingrediente inexistente, cantidad negativa, unidad sin conversión, repetido, plato inexistente',
      all(t in msgs for t in ('"Ingrediente fantasma" no existe', 'mayor a 0', 'No se puede pasar G a UN', 'está repetido',
                              'no es un plato de la carta')), msgs)
check('cada error indica hoja y fila', all(e['hoja'] == 'PARA PICAR' and e['fila'] >= 4 for e in malo.errores))
check('con errores no se carga', 'problemas' in str(falla(lambda: R.cargar(TA, malo, 'x.xlsx'))))

archivo = llenar(load_workbook(BytesIO(R.generar_plantilla(d, cats))))
lec = R.leer_plantilla(archivo, d)
check('plantilla buena: sin errores, 3 platos, 1 preparación, 2 ingredientes nuevos',
      not lec.errores and len(lec.platos) == 3 and len(lec.preparaciones) == 1 and len(lec.ingredientes) == 2, lec.errores)
sc = lec.preparaciones[0]
check('rendimiento estimado de la salsa = 500 g + 100 ml + 1 cda (15) = 615 G', sc['rendimiento'] == 615 and sc['rinde'] is None,
      sc.get('rendimiento'))
sp = [p for p in lec.platos if p['nombre'] == 'Salchipapa Grande'][0]
check('unidad vacía = la del ingrediente; "papa" en minúsculas se reconoce', [l['cod_unidad'] for l in sp['lineas']] == ['KG', 'UN']
      and sp['lineas'][0]['ingrediente'] == 'papa', sp['lineas'])
check('Funcionario no puede cargar', 'Solo el Gerente' in str(falla(lambda: R.cargar(TF, lec, 'recetas.xlsx'))))
res = R.cargar(TA, lec, 'recetas.xlsx')
check('carga: 3 platos, 1 preparación, 2 ingredientes, 9 líneas', res['platos'] == 3 and res['preparaciones'] == 1
      and res['ingredientes'] == 2 and res['lineas'] == 9, res)
check('salsa criolla = ingrediente elaborado con receta PREP-001 que rinde 615',
      q("SELECT i.es_elaborado || '|' || r.cod_receta || '|' || r.rendimiento_porciones::int FROM ingredientes i JOIN recetas r USING (cod_receta) WHERE i.nombre = 'Salsa criolla'") == 'true|PREP-001|615')
check('Papas Fritas Grande con 3 ingredientes y 1 porción',
      q("SELECT count(*) || '|' || max(r.rendimiento_porciones)::int FROM carta_productos c JOIN recetas r USING (cod_receta) JOIN detalle_receta d USING (cod_receta) WHERE c.nombre = 'Papas Fritas Grande'") == '3|1')
check('Papa necesaria por porción de Papas Fritas Grande = 0,226 KG',
      q("SELECT round(q.cantidad, 3) FROM v_requerimiento_producto q JOIN carta_productos c USING (cod_producto) JOIN ingredientes i ON i.cod_ingrediente = q.cod_ingrediente WHERE c.nombre = 'Papas Fritas Grande' AND i.nombre = 'Papa'") == '0.226')
check('la salsa se descompone: cebolla por porción = 500/615·30 ≈ 24,39 g',
      q("SELECT round(q.cantidad, 2) FROM v_requerimiento_producto q JOIN carta_productos c USING (cod_producto) JOIN ingredientes i ON i.cod_ingrediente = q.cod_ingrediente WHERE c.nombre = 'Papas Fritas Grande' AND i.nombre = 'Cebolla morada'") == '24.39')

print('\n== Porciones disponibles y consumo')
cod = dict(zip(*[db.select(TA, 'ingredientes', ['nombre', 'cod_ingrediente'])[c] for c in ('nombre', 'cod_ingrediente')]))
INV.ajustar(TA, date.today(), {cod['Papa']: 10, cod['Cebolla morada']: 100000, cod['Jugo de limón']: 100000, cod['Sal']: 100000})
check('Papas Fritas Grande: 10 kg / 0,226 = 44 porciones, limita Papa',
      q("SELECT porciones || '|' || ingrediente_limitante FROM v_porciones_disponibles p JOIN carta_productos c USING (cod_producto) WHERE c.nombre = 'Papas Fritas Grande'") == '44|Papa')
check('Salchipapa Grande: "papa 226" sin unidad = 226 KG → 0 porciones, limita Papa (y hubo aviso)',
      q("SELECT porciones || '|' || ingrediente_limitante FROM v_porciones_disponibles p JOIN carta_productos c USING (cod_producto) WHERE c.nombre = 'Salchipapa Grande'") == '0|Papa'
      and any('226 KG de papa' in a and '¿Era G?' in a for a in lec.avisos), lec.avisos)
vend = q("SELECT sum(cantidad) FROM venta_lineas WHERE producto_fudo = 'Pollo Broaster' AND NOT cancelada")
check('ventas descuentan stock: Pollo Broaster vendido × 0,2 kg de papa el 30-11',
      q(f"SELECT round(cantidad, 3) FROM v_consumo_teorico WHERE fecha = '2026-11-30' AND cod_ingrediente = '{cod['Papa']}'") == f'{float(vend) * 0.2:.3f}', vend)
check('modificador "Jugo Maracuyá" descuenta pulpa; "Jugos" (sin costeo) no',
      q("SELECT count(*) FROM v_consumo_teorico WHERE fecha = '2026-11-30' AND cod_ingrediente = 'ING-120'") == '1')

print('\n== Volver a cargar / tabla de la página')
res2 = R.cargar(TA, R.leer_plantilla(archivo, R.cargar_datos(TA)), 'recetas.xlsx')
check('re-cargar reemplaza (no duplica) y reutiliza la preparación',
      res2['lineas'] == 9 and q("SELECT count(*) FROM detalle_receta d JOIN carta_productos c USING (cod_receta) WHERE c.nombre = 'Papas Fritas Grande'") == '3'
      and q("SELECT count(*) FROM recetas WHERE cod_receta LIKE 'PREP-%'") == '1', res2)
d2 = R.cargar_datos(TA)
w3 = load_workbook(BytesIO(R.generar_plantilla(d2, R.categorias_carta(d2))))
n3 = [c.value for ws in w3.worksheets if ws.title not in R.RESERVADAS for c in ws['A'][3:] if c.value]
check('la próxima plantilla ya no trae los 3 platos cargados (74)', len(n3) == 74, len(n3))
t = R.tabla_carta(TA, date(2026, 11, 1), date(2026, 12, 31)).set_index('nombre')
check('estados: Menú del Dia sin costeo, Ceviche sin receta, Papas Fritas Grande falta costo (papa sin compras)',
      t.loc['Menú del Dia', 'estado'] == 'Sin costeo' and t.loc['Ceviche de Reineta', 'estado'] == 'Sin receta'
      and t.loc['Papas Fritas Grande', 'estado'] == 'Falta costo', t.loc[['Menú del Dia', 'Papas Fritas Grande'], 'estado'].to_dict())
check('vendidos del período (Lomo Saltado = 7)', t.loc['Lomo Saltado', 'vendidos'] == 7)
ok = t[t.estado == 'OK']
check('productos con costo completo tienen food cost = costo / precio neto',
      not ok.empty and ((ok.food_cost - ok.costo / ok.precio_neto * 100).abs() < 0.01).all(), str(ok[['costo', 'precio_neto', 'food_cost']].head()))
check('meta de food cost = 35', R.meta_food_cost(TA) == 35)

print('\n== Pantalla')


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)


def login(at, rut):
    at.text_input[0].input(rut); at.text_input[1].input(PASSWORD); at.button[0].click().run(); return at


def exc(at):
    return [str(x.value)[:300] for x in at.exception]


def txt(at):
    return ' | '.join(str(x.value) for k in ('markdown', 'caption', 'info', 'warning', 'success', 'error') for x in getattr(at, k))


at = app(); at.run(); login(at, '11111111-1')
at.session_state['nav_page'] = 'Recetas'; at.run()
check('Recetas (Admin): pestañas Platos y Cargar recetas, tarjetas', not at.exception
      and {'Platos', 'Cargar recetas'} <= {x.label for x in at.tabs} and 'Platos con receta' in txt(at)
      and 'Pocas porciones' in txt(at), exc(at))
check('sin opciones viejas (Confirmo unidades)', not [c for c in at.checkbox if 'Confirmo' in c.label])
check('tabla de productos y detalle de una receta', len(at.dataframe) >= 2 and at.selectbox(key='recetas_detalle_sel').options, len(at.dataframe))
at.segmented_control(key='recetas_estado').set_value('Sin receta').run()
check('filtro por estado', not at.exception and 'Sin receta' in str(at.dataframe[0].value.Estado.unique()), exc(at))
at.session_state['recetas_tabs_0'] = 'Cargar recetas'; at.run()  # solo se dibuja la pestaña abierta
check('descarga de la plantilla disponible', any(getattr(x, 'label', '') == 'Descargar plantilla de recetas' for x in at.get('download_button')))
at.session_state['recetas_leida'] = (('recetas.xlsx', 1), R.leer_plantilla(archivo, R.cargar_datos(TA))); at.run()
check('vista previa: 3 platos que reemplazan su receta', not at.exception and 'reemplazan su receta' in txt(at), (exc(at), txt(at)[:300]))
[b for b in at.button if b.label == 'Cargar recetas'][0].click().run()
check('cargar desde la pantalla → mensaje', not at.exception and 'Recetas cargadas' in txt(at), txt(at)[:300])
at.session_state['recetas_leida'] = (('malo.xlsx', 2), malo); at.run()
check('plantilla con errores: tabla de problemas y botón deshabilitado', 'problema(s)' in txt(at)
      and [b for b in at.button if b.label == 'Cargar recetas'][0].disabled)

at = app(); at.run(); login(at, '22222222-2')
at.session_state['nav_page'] = 'Recetas'; at.run()
check('Funcionario: ve la tabla, sin "Cargar recetas"', not at.exception and 'Cargar recetas' not in {x.label for x in at.tabs}
      and 'Platos con receta' in txt(at), exc(at))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
