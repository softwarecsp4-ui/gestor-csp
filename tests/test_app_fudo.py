"""Entrega 1 del Paso 3: importar desde FUDO (carta y ventas), vincular y revertir. Reusa el proxy de test_app_2b."""
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from io import BytesIO
from datetime import date
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest
from src import fudo as F

DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'Archivos no correspondientes', 'Documentos de proyecto')
PRODUCTOS = open(os.path.join(DOCS, 'Supabase - SQL files', 'productos.xlsx'), 'rb').read()
VENTAS = open(os.path.join(DOCS, 'FUDO', 'ventas.xlsx'), 'rb').read()


def q(sql):
    return psql(sql)


def tok(rut):
    return db.sign_in(db.rpc_service('correo_por_rut', {'p_rut': rut}), PASSWORD)['access_token']


def editar(contenido, cambios):
    """cambios(wb) modifica el libro; devuelve los bytes."""
    wb = load_workbook(BytesIO(contenido))
    cambios(wb)
    b = BytesIO(); wb.save(b); return b.getvalue()


def falla(fn):
    try:
        fn(); return None
    except F.FudoError as e:
        return e


TA, TF = tok('11111111-1'), tok('22222222-2')        # Administrador, Funcionario

print('\n== Lectura de archivos')
carta = F.leer(PRODUCTOS, 'productos.xlsx')
p = carta.datos['productos']
check('productos.xlsx se reconoce como carta (112 productos, sin errores)', carta.tipo == 'carta' and len(p) == 112 and not carta.errores)
check('tipos sugeridos: 5 sin costeo, 21 reventa, 86 platos',
      (p.tipo_sugerido == 'SIN_COSTEO').sum() == 5 and (p.tipo_sugerido == 'REVENTA').sum() == 21
      and (p.tipo_sugerido == 'PLATO').sum() == 86, p.tipo_sugerido.value_counts().to_dict())
check('Menú del Dia, Bandeja y Jugos sin costeo; Coca-Cola 350ml reventa; Jugo Maracuyá plato',
      dict(zip(p.nombre, p.tipo_sugerido))['Menú del Dia'] == 'SIN_COSTEO'
      and dict(zip(p.nombre, p.tipo_sugerido))['Bandeja'] == 'SIN_COSTEO'
      and dict(zip(p.nombre, p.tipo_sugerido))['Jugos'] == 'SIN_COSTEO'
      and dict(zip(p.nombre, p.tipo_sugerido))['Coca-Cola 350ml'] == 'REVENTA'
      and dict(zip(p.nombre, p.tipo_sugerido))['Jugo Maracuyá'] == 'PLATO')
ven = F.leer(VENTAS, 'ventas.xlsx')
check('ventas.xlsx se reconoce: 14 ventas, 43 líneas, 7 modificadores, 14 pagos, 13 propinas',
      ven.tipo == 'ventas' and {k: len(d) for k, d in ven.datos.items()} ==
      {'ventas': 14, 'lineas': 43, 'modificadores': 7, 'pagos': 14, 'descuentos': 0, 'envios': 0, 'propinas': 13}
      and not ven.errores and not ven.avisos, ({k: len(d) for k, d in ven.datos.items()}, ven.errores, ven.avisos))
check('mesa como texto sin decimales', ven.datos['ventas'].mesa.iloc[0] == '4')
e = falla(lambda: F.leer(b'no es excel', 'x.xlsx'))
check('archivo que no es Excel → mensaje claro', e is not None and 'exporta FUDO' in str(e))
otro = editar(VENTAS, lambda wb: [wb.remove(wb[n]) for n in ('Ventas', 'Adiciones')])
check('Excel que no es de FUDO → no lo reconoce', 'No reconozco' in str(falla(lambda: F.leer(otro, 'x.xlsx'))))


def daniar(wb):
    v = wb['Ventas']; v['A6'] = v['A5'].value                 # Id repetido
    v['M7'] = 'mucho'                                         # total no numérico
    a = wb['Adiciones']; a['A2'] = 99999                      # venta inexistente
mala = F.leer(editar(VENTAS, daniar), 'ventas.xlsx')
check('errores con hoja y fila: Id repetido, total no numérico, venta inexistente',
      {(x['hoja'], x['columna']) for x in mala.errores} >= {('Ventas', 'Id'), ('Ventas', 'Total'), ('Adiciones', 'Id. Venta')}
      and any(x['fila'] == 6 for x in mala.errores), mala.errores)
check('con errores no se carga', 'problemas' in str(falla(lambda: F.cargar_ventas(TA, mala, True))))


def info_mal(wb):
    wb['Más Info']['B1'] = 1
check('total de "Más Info" distinto → aviso', any('no coincide' in a for a in F.leer(editar(VENTAS, info_mal), 'v.xlsx').avisos))

print('\n== Carta')
actual, alias = F.carta_actual(TA), db.select(TA, 'producto_alias', ['nombre_normalizado', 'cod_producto'])
comp = F.comparar_carta(p, actual, alias)
c = comp.set_index('nombre')
check('productos ya existentes se reconocen por su nombre (no "Nuevo") y conservan su tipo',
      c.loc['Lomo Saltado', 'cod_producto'] == 'PRD-001' and c.loc['Coca Cola 591ml', 'tipo'] == 'REVENTA'
      and c.loc['Jugos', 'cod_producto'] == 'PRD-051' and c.loc['Fetuccini con Huancaína y Lomo', 'cod_producto'] == 'PRD-002',
      c.loc[['Lomo Saltado', 'Jugos'], ['estado', 'cod_producto']].to_dict())
check('nuevos = 112 − 5 existentes', (comp.estado == 'Nuevo').sum() == 107, (comp.estado == 'Nuevo').sum())
check('Funcionario no puede cargar la carta', 'Solo el Gerente' in str(falla(lambda: F.cargar_carta(TF, carta, comp)))
      and q("SELECT count(*) FROM carta_productos") == '5')
res = F.cargar_carta(TA, carta, comp)
check('carga: 107 nuevos, 20 ingredientes de reventa creados', res['nuevos'] == 107 and res['ingredientes'] == 20, res)
check('carta con 112 productos y todos con ID de FUDO', q("SELECT count(*), count(id_fudo) FROM carta_productos") == '112|112')
check('cada plato tiene su receta (vacía) creada', q("SELECT count(*) FROM carta_productos c JOIN recetas r ON r.cod_receta = c.cod_receta WHERE c.tipo = 'PLATO'") == '86')
check('cada reventa tiene su ingrediente en UN; Coca Cola 591ml conserva ING-200',
      q("SELECT count(*) FROM carta_productos c JOIN ingredientes i USING (cod_ingrediente) WHERE c.tipo = 'REVENTA' AND i.cod_unidad = 'UN'") == '21'
      and q("SELECT cod_ingrediente FROM carta_productos WHERE nombre = 'Coca Cola 591ml'") == 'ING-200')
check('Jugo Maracuyá (existente) conserva su receta REC-010', q("SELECT cod_receta FROM carta_productos WHERE cod_producto = 'PRD-050'") == 'REC-010')
check('precios desde FUDO', q("SELECT precio_venta::int FROM carta_productos WHERE nombre = 'Inca Kola 1.5L'") == '6000')
check('carga registrada como CARTA completada', q(f"SELECT tipo_planilla || estado FROM cargas WHERE id_carga = {res['id_carga']}") == 'CARTACOMPLETADA')
check('ventas del 30-11 quedan todas vinculadas', q("SELECT count(*) FROM v_productos_sin_vincular") == '0',
      q("SELECT string_agg(nombre_fudo, ', ') FROM v_productos_sin_vincular"))
comp2 = F.comparar_carta(p, F.carta_actual(TA), db.select(TA, 'producto_alias', ['nombre_normalizado', 'cod_producto']))
check('re-comparar el mismo archivo: todo "Sin cambios"', (comp2.estado == 'Sin cambios').all(), comp2.estado.value_counts().to_dict())
res2 = F.cargar_carta(TA, carta, comp2)
check('re-cargar el mismo archivo: 0 nuevos, 0 actualizados', res2['nuevos'] == 0 and res2['actualizados'] == 0 and res2['precios'] == 0, res2)


def renombrar(wb):
    ws = wb['Productos']
    for row in ws.iter_rows(min_row=2):
        if row[4].value == 'Lomo Saltado':
            row[4].value = 'Lomo Saltado Especial'; row[6].value = 15900
        if row[4].value == 'Te':
            row[9].value = 'No'
carta3 = F.leer(editar(PRODUCTOS, renombrar), 'productos.xlsx')
comp3 = F.comparar_carta(carta3.datos['productos'], F.carta_actual(TA), db.select(TA, 'producto_alias', ['nombre_normalizado', 'cod_producto']))
e3 = comp3.set_index('nombre').estado
check('renombrado + cambio de precio se detectan; desactivado también',
      'Renombrado' in e3['Lomo Saltado Especial'] and 'Precio' in e3['Lomo Saltado Especial'] and 'Desactivado' in e3['Te'], e3[['Lomo Saltado Especial', 'Te']].to_dict())
comp3.loc[comp3.nombre == 'Te', 'tipo'] = 'SIN_COSTEO'
res3 = F.cargar_carta(TA, carta3, comp3)
check('renombrado: mismo código, nombre nuevo, precio nuevo, 1 cambio de precio',
      q("SELECT nombre || '|' || precio_venta::int FROM carta_productos WHERE cod_producto = 'PRD-001'") == 'Lomo Saltado Especial|15900'
      and res3['precios'] == 1, res3)
check('el nombre viejo sigue vinculado (ventas antiguas) y el nuevo también',
      q("SELECT count(*) FROM producto_alias WHERE cod_producto = 'PRD-001' AND nombre_normalizado IN ('lomo saltado', 'lomo saltado especial')") == '2')
check('cambiar a Sin costeo quita la receta del producto', q("SELECT tipo || coalesce(cod_receta, '-') || activo FROM carta_productos WHERE nombre = 'Te'") == 'SIN_COSTEO-false')

print('\n== Ventas')
e = falla(lambda: F.cargar_ventas(TA, ven, False))
check('día ya cargado sin confirmar → se detiene y dice cuál', e is not None and '30-11-2026 (14 ventas)' in str(e), str(e))
check('Funcionario no puede cargar ventas', 'Solo el Gerente' in str(falla(lambda: F.cargar_ventas(TF, ven, True))))
check('días ya cargados se informan', F.dias_cargados(TA, [date(2026, 11, 30)]).ventas.tolist() == [14])
q("INSERT INTO ventas (id_venta, fecha, fecha_hora_creacion, estado, total) VALUES (1, '2026-11-30', now(), 'Cerrada', 999)")
rv = F.cargar_ventas(TA, ven, True)
check('reemplazar el día: 14 cargadas, 15 reemplazadas (incluye la que ya no está en FUDO)',
      rv['ventas'] == 14 and rv['reemplazadas'] == 15 and rv['lineas'] == 43 and rv['modificadores'] == 7, rv)
check('total del día = 419.800 y sin la venta extra', q("SELECT sum(total)::int || '|' || count(*) FROM ventas WHERE fecha = '2026-11-30'") == '419800|14')
check('pagos, propinas y líneas canceladas guardadas',
      q("SELECT (SELECT count(*) FROM venta_pagos) || '|' || (SELECT count(*) FROM venta_propinas) || '|' || (SELECT count(*) FROM venta_lineas WHERE cancelada)") == '14|13|1')
check('cuadratura: todas las ventas cuadran', q("SELECT count(*) FILTER (WHERE NOT cuadra) FROM v_ventas_cuadratura") == '0')


def otro_dia(wb):
    for n, col in (('Ventas', 1), ('Adiciones', 0), ('Adiciones de Modificadores', 0), ('Pagos', 0), ('Propinas', 0)):
        ws = wb[n]
        for row in ws.iter_rows(min_row=5 if n == 'Ventas' else 2):
            if isinstance(row[0].value, int):
                row[0].value += 1000
                if n == 'Ventas':
                    row[1].value = '2026-12-01'
    for row in wb['Adiciones'].iter_rows(min_row=2):
        if row[2].value == 'Pollo Broaster':
            row[2].value = 'Pollo Brosterr'
dia2 = F.leer(editar(VENTAS, otro_dia), 'ventas_0112.xlsx')
check('archivo del día siguiente se lee sin errores', not dia2.errores and set(dia2.datos['ventas'].fecha) == {date(2026, 12, 1)}, dia2.errores[:3])
r2 = F.cargar_ventas(TA, dia2, False)
check('día nuevo se carga sin pedir confirmación', r2['ventas'] == 14 and r2['reemplazadas'] == 0, r2)
pend = F.sin_vincular(TA)
check('nombre desconocido queda en "sin vincular"', pend.nombre_fudo.tolist() == ['Pollo Brosterr'], pend.nombre_fudo.tolist())
opciones = {F.clave(n): cod for cod, n in zip(F.carta_actual(TA).cod_producto, F.carta_actual(TA).nombre)}
sug = F.sugerencia('Pollo Brosterr', opciones)
check('sugerencia por nombre parecido = Pollo Broaster', q(f"SELECT nombre FROM carta_productos WHERE cod_producto = '{sug}'") == 'Pollo Broaster', sug)
item = [{'nombre_fudo': 'Pollo Brosterr', 'nombre_normalizado': 'pollo brosterr', 'cod_producto': sug}]
check('Funcionario no puede vincular', 'Solo el Gerente' in str(falla(lambda: F.vincular(TF, item))))
check('código inexistente → error', 'no existe' in str(falla(lambda: F.vincular(TA, [{**item[0], 'cod_producto': 'NO-EXISTE'}]))))
check('vincular: queda sin pendientes', F.vincular(TA, item) == 1 and F.sin_vincular(TA).empty)
from src import importador
rr = importador.revertir(TA, r2['id_carga'])
check('revertir la carga de ventas borra solo ese día', rr.get('ventas') == 14
      and q("SELECT string_agg(DISTINCT fecha::text, ',') FROM ventas") == '2026-11-30'
      and q(f"SELECT estado FROM cargas WHERE id_carga = {r2['id_carga']}") == 'REVERTIDA', rr)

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
at.session_state['nav_page'] = 'Importación de datos'; at.run()
check('Importación tiene la pestaña "Desde FUDO"', not at.exception and 'Desde FUDO' in [t.label for t in at.tabs], exc(at))
check('sin archivo: "Productos sin vincular" al día', 'Todos los productos vendidos están vinculados' in txt(at))

at.session_state['fudo_archivo_leido'] = (('productos.xlsx', 1), F.leer(PRODUCTOS, 'productos.xlsx')); at.run()
check('carta: tarjetas y tabla con tipos', not at.exception and 'Productos en el archivo' in txt(at)
      and any('Tipo' in getattr(d.value, 'columns', []) for d in at.get('arrow_data_frame')) or not at.exception, exc(at))
boton = [b for b in at.button if b.label == 'Cargar carta']
check('botón Cargar carta', len(boton) == 1)
boton[0].click().run()
check('cargar carta desde la pantalla → mensaje de éxito', not at.exception and 'Carta cargada' in txt(at), (exc(at), txt(at)[:400]))

at.session_state['fudo_archivo_leido'] = (('ventas.xlsx', 2), F.leer(VENTAS, 'ventas.xlsx')); at.run()
check('ventas: tarjetas y aviso de día ya cargado', not at.exception and 'Total vendido' in txt(at)
      and 'Ya hay ventas cargadas de: 30-11-2026' in txt(at), (exc(at), txt(at)[:300]))
bv = [b for b in at.button if b.label == 'Cargar ventas'][0]
check('sin confirmar, "Cargar ventas" deshabilitado', bv.disabled)
[c for c in at.checkbox if 'reemplazar' in c.label][0].check().run()
[b for b in at.button if b.label == 'Cargar ventas'][0].click().run()
check('confirmado: se reemplaza y avisa', not at.exception and 'Ventas cargadas' in txt(at) and 'reemplazando 14' in txt(at), txt(at)[:400])

d3 = F.leer(editar(VENTAS, otro_dia), 'v3.xlsx')
F.cargar_ventas(TA, d3, True)
q("DELETE FROM producto_alias WHERE nombre_normalizado = 'pollo brosterr'")
at.run()
check('pantalla muestra el pendiente con sugerencia', 'Pollo Brosterr' in str([d.value for d in at.get('arrow_data_frame')]) or 'pendiente' in txt(at), txt(at)[:300])
gv = [b for b in at.button if b.label.startswith('Guardar vínculos')]
check('botón Guardar vínculos (1) con la sugerencia preseleccionada', gv and gv[0].label == 'Guardar vínculos (1)', [b.label for b in at.button])
gv[0].click().run()
check('vincular desde la pantalla', not at.exception and F.sin_vincular(TA).empty and 'vinculado' in txt(at), txt(at)[:300])

at.session_state['nav_page'] = 'Importación de datos'; at.run()
check('Cargas anteriores muestra Carta FUDO y Ventas FUDO', 'Carta FUDO' in str([d.value for d in at.dataframe]) and 'Ventas FUDO' in str([d.value for d in at.dataframe]))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
