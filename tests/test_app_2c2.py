"""Integración 2c-2 (Cargar a la base, historial, revertir). Reusa el proxy de test_app_2b."""
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

import pandas as pd
from streamlit.testing.v1 import AppTest
from src import plantillas as P, importador


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)


def login(at, rut, pwd=PASSWORD):
    at.text_input[0].input(rut); at.text_input[1].input(pwd); at.button[0].click().run(); return at


def textos(at):
    return ' | '.join(str(x.value) for x in list(at.markdown) + list(at.error) + list(at.info) + list(at.success)
                      + list(at.warning) + list(at.caption))


def boton(at, label):
    return [b for b in at.button if b.label == label]


def cargar_grillas(at, datos):
    v = dict(at.session_state['importar_version']) if 'importar_version' in at.session_state else {}
    at.session_state['importar_base'] = datos
    at.session_state['importar_version'] = {k: v.get(k, 0) + 1 for k in datos}
    at.run()


def q(sql):
    return psql(sql)


base_cargas = int(q("SELECT COALESCE(max(id_carga), 0) FROM cargas"))
prov_existente = q("SELECT rut_proveedor || ' · ' || nombre FROM proveedores WHERE activo ORDER BY nombre LIMIT 1")
ing_existente, uni_existente = q("SELECT nombre || '|' || cod_unidad FROM ingredientes WHERE activo AND cod_receta IS NULL ORDER BY nombre LIMIT 1").split('|')

print('\n== Pantalla')
at = app(); at.run(); login(at, '11111111-1')
at.session_state['nav_page'] = 'Importación de datos'; at.run()
check('pestañas "Nueva carga" y "Cargas anteriores"', {'Nueva carga', 'Cargas anteriores'} <= {t.label for t in at.tabs})
check('historial (con la carga FUDO de los datos de prueba)', 'Ventas FUDO' in str([d.value for d in at.dataframe]))
# rev10: las cargas de ventas de FUDO ahora sí se pueden revertir
check('carga FUDO se ofrece para revertir (rev10)', bool(boton(at, 'Revertir carga')) and
      any('ventas.xlsx' in str(o) for o in at.selectbox(key='importar_revertir_sel').options))

print('\n== Cargar a la base (proveedor, ingrediente con envase y compras en el mismo archivo)')
at.multiselect[0].set_value(['compras', 'ingredientes', 'proveedores']).run()
prov = pd.DataFrame([{'rut_proveedor': '77.555.111-9', 'nombre': 'Feria Lo Valledor', 'giro': 'Verdulería'}])
ingr = pd.DataFrame([{'nombre': 'Papa amarilla', 'cod_unidad': 'KG', 'es_elaborado': 'No', 'envase': 'SACO', 'contenido_envase': 20.0}])
comp = pd.DataFrame([
    {'rut_proveedor': '77555111-9 · Feria Lo Valledor', 'tipo_documento': 'Sin documento', 'fecha_emision': pd.Timestamp('2026-12-05'),
     'estado_pago': 'Pagado', 'medio_pago': 'Efectivo', 'ingrediente': 'Papa amarilla', 'cod_unidad': 'SACO',
     'cantidad_facturada': 2.0, 'precio_unitario': 18000.0},
    {'rut_proveedor': prov_existente, 'tipo_documento': 'Factura', 'folio': '0009988776655', 'fecha_emision': pd.Timestamp('2026-12-05'),
     'ingrediente': ing_existente, 'cod_unidad': uni_existente, 'cantidad_facturada': 3.0, 'precio_unitario': 1500.0,
     'cantidad_recibida': 2.0, 'observacion': 'faltó 1'},
])
cargar_grillas(at, {'proveedores': prov, 'ingredientes': ingr, 'compras': comp})
check('vista previa sin problemas', 'sin problemas' in textos(at) and not at.exception, textos(at)[-400:])
b = boton(at, 'Cargar a la base')
check('"Cargar a la base" habilitado', b and not b[0].disabled)
b[0].click().run()
check('mensaje de carga lista', any('lista:' in str(s.value) and '1 proveedor' in str(s.value) for s in at.success),
      [s.value for s in at.success] + [e.value for e in at.error])
id1 = int(q(f"SELECT max(id_carga) FROM cargas WHERE id_carga > {base_cargas}") or 0)
check('carga registrada como LIBRO_COMPLETO por el Administrador',
      q(f"SELECT tipo_planilla || '|' || estado || '|' || nombre_archivo || '|' || creado_por FROM cargas WHERE id_carga = {id1}")
      == 'LIBRO_COMPLETO|COMPLETADA|Planilla llenada en la app|00000000-0000-0000-0000-00000000000b')
check('proveedor, ingrediente (ING-) con equivalencia y 2 compras creados',
      q("SELECT count(*) FROM proveedores WHERE rut_proveedor = '77555111-9'") == '1'
      and q("SELECT cod_ingrediente ~ '^ING-' FROM ingredientes WHERE nombre = 'Papa amarilla'") == 't'
      and q("SELECT factor::int FROM conversiones_ingrediente c JOIN ingredientes i USING (cod_ingrediente) WHERE i.nombre = 'Papa amarilla'") == '20'
      and q(f"SELECT count(*) FROM compras WHERE id_carga = {id1}") == '2')
check('stock de la papa: 2 sacos = 40 KG', q("""SELECT convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_recibida, d.cod_unidad)::int
    FROM compra_detalle d JOIN ingredientes i USING (cod_ingrediente) WHERE i.nombre = 'Papa amarilla'""") == '40')
check('recepción con diferencia y N° con ceros intacto', q("SELECT estado_recepcion FROM compras WHERE folio = '0009988776655'") == 'CON_DIFERENCIAS')
check('la planilla queda vacía después de cargar', 'Aún no hay datos en la planilla' in textos(at))
check('las listas ya incluyen lo nuevo (proveedor e ingrediente)',
      any(p.startswith('77555111-9') for p in at.session_state['importar_listas'].proveedores)
      and 'Papa amarilla' in at.session_state['importar_listas'].ingredientes)

print('\n== Lo ya cargado se rechaza; con errores no se puede cargar')
at.multiselect[0].set_value(['compras', 'ingredientes', 'proveedores']).run()
cargar_grillas(at, {'proveedores': prov, 'ingredientes': ingr, 'compras': comp.iloc[[1]]})
check('vista previa marca proveedor, ingrediente y boleta ya existentes',
      all(t in str([d.value.to_dict('records') for d in at.dataframe if 'Problema' in getattr(d.value, 'columns', [])])
          for t in ('Este proveedor ya existe', 'Este ingrediente ya existe', 'ya está cargada')))
check('"Cargar a la base" deshabilitado con errores', boton(at, 'Cargar a la base')[0].disabled)

print('\n== Alguien cargó lo mismo mientras tanto (listas en caché desactualizadas)')
cargar_grillas(at, {'proveedores': pd.DataFrame([{'rut_proveedor': '12.345.678-5', 'nombre': 'Proveedor carrera'}]),
                    'ingredientes': pd.DataFrame(), 'compras': pd.DataFrame()})
check('vista previa limpia antes de la "carrera"', not boton(at, 'Cargar a la base')[0].disabled)
q("INSERT INTO proveedores (rut_proveedor, nombre) VALUES ('12345678-5', 'Otro usuario lo creó')")
antes = q("SELECT count(*) FROM cargas")
boton(at, 'Cargar a la base')[0].click().run()
check('se revisa de nuevo contra la base: error claro y no se carga nada',
      any('no se cargó nada' in str(e.value).lower() for e in at.error) and q("SELECT count(*) FROM cargas") == antes,
      [e.value for e in at.error])

print('\n== Revertir')
at.session_state['importar_base'] = {}; at.session_state['importar_version'] = {k: 99 for k in P.MODULOS}
at.run()
# Segunda carga que usa el ingrediente nuevo de la primera
at.multiselect[0].set_value(['compras']).run()
cargar_grillas(at, {'compras': pd.DataFrame([{'rut_proveedor': prov_existente, 'tipo_documento': 'Factura', 'folio': 'R-2',
    'fecha_emision': pd.Timestamp('2026-12-06'), 'ingrediente': 'Papa amarilla', 'cod_unidad': 'KG',
    'cantidad_facturada': 5.0, 'precio_unitario': 900.0}])})
boton(at, 'Cargar a la base')[0].click().run()
id2 = int(q(f"SELECT max(id_carga) FROM cargas WHERE id_carga > {id1}") or 0)
check('segunda carga (solo Compras → tipo COMPRAS)', q(f"SELECT tipo_planilla FROM cargas WHERE id_carga = {id2}") == 'COMPRAS')
sel = at.selectbox(key='importar_revertir_sel')
check('ambas cargas se ofrecen para revertir', {id1, id2} <= set(sel.options and [int(str(o).split()[1]) for o in sel.options]), sel.options)
sel.set_value(id1).run()
check('"Revertir carga" deshabilitado hasta confirmar', boton(at, 'Revertir carga')[0].disabled)
at.checkbox(key=f'importar_revertir_ok_{id1}').check().run()
boton(at, 'Revertir carga')[0].click().run()
check('no revierte la 1 mientras su ingrediente se use en la 2 (mensaje claro, nada borrado)',
      any('ya se usan' in str(e.value) for e in at.error) and q(f"SELECT estado FROM cargas WHERE id_carga = {id1}") == 'COMPLETADA'
      and q("SELECT count(*) FROM proveedores WHERE rut_proveedor = '77555111-9'") == '1', [e.value for e in at.error])
at.selectbox(key='importar_revertir_sel').set_value(id2).run()
at.checkbox(key=f'importar_revertir_ok_{id2}').check().run()
boton(at, 'Revertir carga')[0].click().run()
check('revierte la 2', q(f"SELECT estado FROM cargas WHERE id_carga = {id2}") == 'REVERTIDA'
      and q("SELECT count(*) FROM compras WHERE folio = 'R-2'") == '0'
      and any('revertida' in str(s.value) for s in at.success))
at.selectbox(key='importar_revertir_sel').set_value(id1).run()
at.checkbox(key=f'importar_revertir_ok_{id1}').check().run()
boton(at, 'Revertir carga')[0].click().run()
check('ahora sí revierte la 1: proveedor, ingrediente, equivalencia y compras borrados',
      q(f"SELECT estado FROM cargas WHERE id_carga = {id1}") == 'REVERTIDA'
      and q("SELECT count(*) FROM proveedores WHERE rut_proveedor = '77555111-9'") == '0'
      and q("SELECT count(*) FROM ingredientes WHERE nombre = 'Papa amarilla'") == '0'
      and q(f"SELECT count(*) FROM compras WHERE id_carga = {id1}") == '0')
check('cargas revertidas ya no se ofrecen para revertir (solo queda la de FUDO)',
      all(str(id1) not in str(o) for o in at.selectbox(key='importar_revertir_sel').options))

print('\n== Formulario de boleta: IVA y totales')
at.multiselect[0].set_value(['compras']).run()
n = at.session_state['importar_n_boletas'] if 'importar_n_boletas' in at.session_state else 0
k = lambda x: f'boleta_{x}_{n}'
check('Factura: selector de IVA en "No" por defecto', at.selectbox(key=k('iva_FACTURA')).value == 'No')
at.selectbox(key=k('tipo')).set_value('Boleta').run()
check('Boleta: IVA fijo en "Sí"', at.selectbox(key=k('iva_boleta')).value == 'Sí' and at.selectbox(key=k('iva_boleta')).disabled)
at.selectbox(key=k('tipo')).set_value('Sin documento').run()
check('Sin documento: no hay selector de IVA', not [x for x in at.selectbox if 'iva' in (x.key or '')])

print('\n== Factura con precios con IVA: se guarda neto')
cargar_grillas(at, {'compras': pd.DataFrame([{'rut_proveedor': prov_existente, 'tipo_documento': 'Factura', 'folio': 'IVA-1',
    'fecha_emision': pd.Timestamp('2026-12-06'), 'precios_con_iva': 'Sí', 'total_documento': 2380.0,
    'ingrediente': ing_existente, 'cod_unidad': uni_existente, 'cantidad_facturada': 2.0, 'precio_unitario': 1190.0}])})
tot = [d.value for d in at.dataframe if 'Total calculado' in getattr(d.value, 'columns', [])]
check('vista previa muestra totales por documento (neto 2.000, IVA 380, total 2.380, coincide)',
      bool(tot) and tot[0].iloc[0][['Neto', 'IVA', 'Total calculado']].tolist() == ['$2.000', '$380', '$2.380']
      and tot[0].iloc[0]['Diferencia'].startswith('✅'), tot and tot[0].to_dict('records'))
boton(at, 'Cargar a la base')[0].click().run()
check('en la base: precio neto 1.000 y total 2.380 (igual a lo mostrado)',
      q("SELECT d.precio_unitario::int || '|' || c.monto_total::int FROM compras c JOIN compra_detalle d USING (id_compra) WHERE c.folio = 'IVA-1'") == '1000|2380')
cargar_grillas(at, {'compras': pd.DataFrame([{'rut_proveedor': prov_existente, 'tipo_documento': 'Boleta', 'folio': 'IVA-2',
    'fecha_emision': pd.Timestamp('2026-12-06'), 'total_documento': 5000.0,
    'ingrediente': ing_existente, 'cod_unidad': uni_existente, 'cantidad_facturada': 2.0, 'precio_unitario': 1190.0}])})
check('total del documento distinto → error y no se puede cargar',
      boton(at, 'Cargar a la base')[0].disabled and 'no coincide' in str([d.value.to_dict('records') for d in at.dataframe]))
print('\n== Funcionario')
at = app(); at.run(); login(at, '22222222-2')
check('Funcionario no ve Importación', 'Importación de datos' not in [b.label for b in at.button])
tf = db.sign_in(db.rpc_service('correo_por_rut', {'p_rut': '22222222-2'}), PASSWORD)['access_token']
try:
    importador.cargar(tf, {'proveedores': pd.DataFrame([{'rut_proveedor': '15555555-6', 'nombre': 'X', '_fila': 4}])}, 'x', None)
    check('Funcionario no puede cargar ni llamando directo a la base', False)
except importador.ImportacionError as e:
    check('Funcionario no puede cargar ni llamando directo a la base', 'Solo el Gerente' in str(e), str(e))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
