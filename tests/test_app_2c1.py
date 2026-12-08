"""Integración 2c-1 (Importación: plantillas, vista previa). Reusa el proxy de test_app_2b."""
import os, sys, runpy
from datetime import date
ROOT = sys.argv[1]
# Levanta proxy + Auth falso + helpers (check, login, textos, psql…) sin ejecutar las pruebas de 2b
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
cabecera = src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")]
exec(compile(cabecera, 'test_app_2b_cabecera', 'exec'))

import pandas as pd
from io import BytesIO
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest
from src import plantillas as P


def token_admin():
    correo = db.rpc_service('correo_por_rut', {'p_rut': '11111111-1'})
    return db.sign_in(correo, PASSWORD)['access_token']


def sin_cache(at):
    for k in ('live_data', 'importar_listas'):
        if k in at.session_state:
            del at.session_state[k]


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=90)


def login(at, rut, pwd=PASSWORD):
    at.text_input[0].input(rut); at.text_input[1].input(pwd); at.button[0].click().run(); return at


def textos(at):
    return ' | '.join(str(x.value) for x in list(at.markdown) + list(at.error) + list(at.info) + list(at.success)
                      + list(at.warning) + list(at.caption))


def descargas(at):
    return [e for e in at.get('download_button')]


print('\n== Acceso')
at = app(); at.run(); login(at, '22222222-2')
check('Funcionario no ve Importación en el menú', 'Importación de datos' not in [b.label for b in at.button])
at.session_state['nav_page'] = 'Compras'; at.run()
check('Funcionario no ve el botón Importar en Compras', 'Importar' not in [b.label for b in at.button])

at = app(); at.run(); login(at, '11111111-1')
check('Administrador ve Importación', 'Importación de datos' in [b.label for b in at.button])

at = app(); at.run(); login(at, '12345678-5')
at.session_state['nav_page'] = 'Importación de datos'; at.run()
check('página carga sin errores', not at.exception, at.exception)
check('sin módulos → pide elegir', 'Elige uno o varios módulos' in textos(at))
listas = at.session_state['importar_listas']
check('listas desde la base: proveedores "RUT · Nombre"', listas.proveedores and '·' in listas.proveedores[0], listas.proveedores[:2])
check('listas: unidades del catálogo', 'KG' in listas.unidades and 'CAJA' in listas.unidades)
elaborados = psql("SELECT string_agg(nombre, '|') FROM ingredientes WHERE cod_receta IS NOT NULL").split('|')
check('listas: elaborados con receta NO se ofrecen para comprar',
      elaborados != [''] and not set(elaborados) & set(listas.ingredientes), elaborados)

print('\n== Atajo "Importar" desde Proveedores')
at.session_state['nav_page'] = 'Proveedores'; at.run()
[b for b in at.button if b.label == 'Importar'][0].click().run()
check('lleva a Importación con Proveedores marcado', at.session_state['nav_page'] == 'Importación de datos'
      and at.multiselect[0].value == ['proveedores'], (at.session_state['nav_page'], at.multiselect[0].value))

print('\n== Plantilla vacía multi-módulo')
at.multiselect[0].set_value(['proveedores', 'compras']).run()
check('sin errores al elegir 2 módulos', not at.exception, at.exception)
check('pestañas en orden de módulos (Compras, Proveedores)', [t.label for t in at.tabs if t.label not in ('Nueva carga', 'Cargas anteriores')][:2] == ['Compras', 'Proveedores'],
      [t.label for t in at.tabs])
d = descargas(at)
check('botón "Descargar plantilla vacía"', any(x.proto.label == 'Descargar plantilla vacía' for x in d), [x.proto.label for x in d])
check('vista previa vacía avisa', 'Aún no hay datos en la planilla' in textos(at))

print('\n== Vista previa con datos (cargados en la grilla)')
u0 = listas.ing_info[P.clave(listas.ingredientes[0])]['unidad']
u1 = listas.ing_info[P.clave(listas.ingredientes[1])]['unidad']
bueno = pd.DataFrame([
    {'rut_proveedor': listas.proveedores[0], 'tipo_documento': 'Factura', 'folio': '0098765432101', 'fecha_emision': pd.Timestamp('2026-12-02'),
     'ingrediente': listas.ingredientes[0], 'cod_unidad': u0, 'cantidad_facturada': 10.0, 'precio_unitario': 990.0, 'medio_pago': 'Transferencia'},
    {'rut_proveedor': '77.555.111-9', 'tipo_documento': 'Sin documento', 'fecha_emision': pd.Timestamp('2026-12-03'),
     'ingrediente': listas.ingredientes[1], 'cod_unidad': u1, 'cantidad_facturada': 3.0, 'precio_unitario': 500.0, 'estado_pago': 'Pagado'},
])
prov = pd.DataFrame([{'rut_proveedor': '77555111-9', 'nombre': 'Feria Lo Valledor'}])
def cargar(at, datos):
    v = dict(at.session_state['importar_version']) if 'importar_version' in at.session_state else {}
    at.session_state['importar_base'] = datos
    at.session_state['importar_version'] = {k: v.get(k, 0) + 1 for k in datos}
    at.run()
cargar(at, {'compras': bueno, 'proveedores': prov})
check('sin problemas → mensaje de éxito', 'sin problemas' in textos(at) and not at.exception, textos(at)[-300:])
d = {x.proto.label: x for x in descargas(at)}
check('botón "Descargar Excel"', 'Descargar Excel' in d)
check('"Cargar a la base" visible (se habilita solo sin problemas, ver test 2c-2)',
      bool([b for b in at.button if b.label == 'Cargar a la base']))

# El Excel que se descargaría: se genera igual que en la app
x = P.generar_excel(['compras', 'proveedores'], {'compras': bueno, 'proveedores': prov}, listas)
leido = P.leer_excel(x)
check('el Excel descargado se vuelve a leer igual', len(leido['compras']) == 2 and leido['compras']['folio'][0] == '0098765432101'
      and len(leido['proveedores']) == 1)
check('...y valida sin errores', P.revisar(leido, listas)[1] == [], P.revisar(leido, listas)[1])

malo = bueno.copy(); malo.loc[0, 'rut_proveedor'] = '76.123.456-1 · Inventado'; malo.loc[1, 'cantidad_facturada'] = 0.0
cargar(at, {'compras': malo, 'proveedores': prov})
check('con errores → mensaje y tabla de problemas', 'Hay 2 problema(s)' in textos(at) and not at.exception, textos(at)[-300:])
tabla = [df.value for df in at.dataframe if 'Problema' in getattr(df.value, 'columns', [])]
check('problemas con hoja, fila y columna', tabla and set(tabla[0]['Fila']) == {4, 5}
      and 'Proveedor' in set(tabla[0]['Columna']), str(tabla[0].to_dict('records')) if tabla else '-')

print('\n== Página "Compras" sigue funcionando con el botón')
at.session_state['nav_page'] = 'Compras'; at.run()
check('Compras abre sin errores y con botón Importar', not at.exception and 'Importar' in [b.label for b in at.button])
at.session_state['nav_page'] = 'Inventario'; at.run()
check('Inventario abre sin errores y con botón Importar', not at.exception and 'Importar' in [b.label for b in at.button])

print('\n== Configuración (medios de pago y envases)')
at = app(); at.run(); login(at, '22222222-2')
check('Funcionario no ve Configuración', 'Configuración' not in [b.label for b in at.button])
at.session_state['nav_page'] = 'Inventario'; at.run()
check('Funcionario ve Categorías y Equivalencias sin formularios',
      not at.exception and not [t for t in at.text_input if t.placeholder == 'Ej. Lácteos'])

at = app(); at.run(); login(at, '11111111-1')
check('Administrador ve Configuración', 'Configuración' in [b.label for b in at.button])
at.session_state['nav_page'] = 'Configuración'; at.run()
check('Configuración abre sin errores', not at.exception, at.exception)
def por_placeholder(at, ph):
    return [t for t in at.text_input if t.placeholder == ph][0]
def boton(at, label):
    return [b for b in at.button if b.label == label]
por_placeholder(at, 'Ej. Vale vista').input('  vale   vista ')
boton(at, 'Agregar')[0].click().run()
check('agrega medio de pago (limpia espacios y mayúscula)', psql("SELECT count(*) FROM medios_pago WHERE nombre = 'Vale vista'") == '1')
por_placeholder(at, 'Ej. Vale vista').input('VALE VISTA')
boton(at, 'Agregar')[0].click().run()
check('medio duplicado → mensaje claro', any('Ya existe el medio de pago' in str(e.value) for e in at.error), [e.value for e in at.error])
at.selectbox(key='medio_sel').select('Vale vista').run()
boton(at, 'Eliminar')[0].click().run()
check('elimina medio sin usos', psql("SELECT count(*) FROM medios_pago WHERE nombre = 'Vale vista'") == '0')
usado = psql("SELECT medio_pago FROM compras WHERE medio_pago IS NOT NULL LIMIT 1") or None
if not usado:
    psql("UPDATE compras SET medio_pago = 'Efectivo' WHERE id_compra = (SELECT min(id_compra) FROM compras)"); usado = 'Efectivo'
sin_cache(at); at.run()
at.selectbox(key='medio_sel').select(usado).run()
check('medio usado: "Eliminar" deshabilitado', boton(at, 'Eliminar')[0].disabled)
boton(at, 'Desactivar')[0].click().run()
check('medio usado se desactiva', psql(f"SELECT activo FROM medios_pago WHERE nombre = '{usado}'") == 'f')
check('...y deja de ofrecerse en las plantillas', usado not in P.cargar_listas(token_admin()).medios_pago)
psql(f"UPDATE medios_pago SET activo = true WHERE nombre = '{usado}'")

at.session_state['tabs_config'] = 'Envases y unidades'; at.run()  # solo se dibuja la pestaña abierta
por_placeholder(at, 'MALLA').input('malla'); por_placeholder(at, 'Malla').input('malla')
[b for b in at.button if b.label == 'Agregar'][0].click().run()  # Medios de pago no está dibujada
check('Administrador agrega envase con alias', psql("SELECT tipo FROM unidades_medida WHERE cod_unidad = 'MALLA'") == 'empaque'
      and psql("SELECT string_agg(alias, ',' ORDER BY alias) FROM unidad_alias WHERE cod_unidad = 'MALLA'") == 'malla,mallas')
at.selectbox(key='envase_sel').select('MALLA').run()
boton(at, 'Eliminar envase')[0].click().run()
check('elimina envase sin usos (y sus alias)', psql("SELECT count(*) FROM unidades_medida WHERE cod_unidad = 'MALLA'") == '0'
      and psql("SELECT count(*) FROM unidad_alias WHERE cod_unidad = 'MALLA'") == '0')
en_uso = psql("SELECT cod_unidad FROM compra_detalle d JOIN unidades_medida u USING (cod_unidad) WHERE u.tipo = 'empaque' LIMIT 1")
if en_uso:
    at.selectbox(key='envase_sel').select(en_uso).run()
    boton(at, 'Eliminar envase')[0].click().run()
    check('envase usado en compras → mensaje claro', any('no se puede eliminar' in str(e.value) for e in at.error))

print('\n== Inventario → Categorías y Equivalencias')
at.session_state['nav_page'] = 'Inventario'; at.run()
check('Inventario abre con pestañas', not at.exception and {'Stock', 'Categorías', 'Equivalencias'} <= {t.label for t in at.tabs})
at.session_state['tabs_inventario'] = 'Categorías'; at.run()  # solo se dibuja la pestaña abierta
por_placeholder(at, 'Ej. Lácteos').input('lácteos')
[b for b in at.button if b.label == 'Agregar'][0].click().run()
check('agrega categoría', psql("SELECT count(*) FROM categorias_ingrediente WHERE nombre = 'Lácteos'") == '1')
psql("UPDATE ingredientes SET categoria = 'Lácteos' WHERE cod_ingrediente = (SELECT min(cod_ingrediente) FROM ingredientes)")
sin_cache(at); at.run()
at.selectbox(key='categoria_sel').select('Lácteos').run()
check('categoría con ingredientes: "Eliminar" deshabilitado', boton(at, 'Eliminar')[0].disabled)
at.text_input(key='categoria_ren_Lácteos').input('Lácteos y huevos').run()
boton(at, 'Renombrar')[0].click().run()
check('renombrar categoría mueve sus ingredientes',
      psql("SELECT count(*) FROM ingredientes WHERE categoria = 'Lácteos y huevos'") == '1')
cod, uni = psql("SELECT cod_ingrediente || '|' || cod_unidad FROM ingredientes WHERE activo AND cod_receta IS NULL AND cod_unidad NOT IN ('SACO', 'CAJA') ORDER BY nombre LIMIT 1").split('|')
at.session_state['tabs_inventario'] = 'Equivalencias'; at.run()  # solo se dibuja la pestaña abierta
at.selectbox(key='eq_ing').set_value(cod).run()
at.selectbox(key='eq_unidad').select('SACO').run()
at.number_input(key='eq_factor').set_value(25.0).run()
boton(at, 'Guardar equivalencia')[0].click().run()
check('guarda equivalencia 1 SACO = 25 KG', psql(f"SELECT factor::float FROM conversiones_ingrediente WHERE cod_ingrediente = '{cod}' AND cod_unidad = 'SACO'") == '25')
at.number_input(key='eq_factor').set_value(30.0).run()
boton(at, 'Guardar equivalencia')[0].click().run()
check('volver a guardar la actualiza (30)', psql(f"SELECT factor::float FROM conversiones_ingrediente WHERE cod_ingrediente = '{cod}' AND cod_unidad = 'SACO'") == '30')
check('la equivalencia queda auditada', psql("SELECT count(*) FROM auditoria_cambios WHERE tabla = 'conversiones_ingrediente'") == '1')

print('\n== La plantilla usa los catálogos nuevos')
at.session_state['nav_page'] = 'Importación de datos'; at.run()
l2 = at.session_state['importar_listas']
check('categorías y medios de pago desde la base', 'Lácteos y huevos' in l2.categorias and 'Efectivo' in l2.medios_pago)
nombre = psql(f"SELECT nombre FROM ingredientes WHERE cod_ingrediente = '{cod}'")
compra_saco = pd.DataFrame([{'rut_proveedor': listas.proveedores[0], 'tipo_documento': 'Factura', 'folio': 'X-1',
                             'fecha_emision': pd.Timestamp('2026-12-04'), 'ingrediente': nombre, 'cod_unidad': 'SACO',
                             'cantidad_facturada': 2.0, 'precio_unitario': 20000.0},
                            {'rut_proveedor': listas.proveedores[0], 'tipo_documento': 'Factura', 'folio': 'X-1',
                             'fecha_emision': pd.Timestamp('2026-12-04'), 'ingrediente': nombre, 'cod_unidad': 'CAJA',
                             'cantidad_facturada': 1.0, 'precio_unitario': 1.0}])
at.multiselect[0].set_value(['compras']).run()
cargar(at, {'compras': compra_saco})
tabla = [df.value for df in at.dataframe if 'Problema' in getattr(df.value, 'columns', [])]
probs = tabla[0].to_dict('records') if tabla else []
check('SACO con equivalencia pasa; CAJA sin equivalencia se marca',
      not any(p['Fila'] == 4 and p['Columna'] == 'Unidad de compra' for p in probs)
      and any(p['Fila'] == 5 and 'trae 1 CAJA' in p['Problema'] for p in probs), probs)

at = app(); at.run(); login(at, '11111111-1')
at.session_state['nav_page'] = 'Importación de datos'; at.run()
at.multiselect[0].set_value(['ingredientes']).run()
cargar(at, {'ingredientes': pd.DataFrame([{'nombre': 'Quinoa', 'cod_unidad': 'KG', 'categoria': 'Inventada'}])})
check('ingrediente con categoría inexistente se marca', 'no existe' in textos(at) or any(
    'no existe' in str(r) for df in at.dataframe for r in getattr(df.value, 'values', [])))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
