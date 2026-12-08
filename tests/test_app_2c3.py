"""Integración 2c-3: editar y eliminar en Compras (Boletas), Proveedores e Inventario. Reusa el proxy de test_app_2b."""
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from streamlit.testing.v1 import AppTest


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)


def login(at, rut, pwd=PASSWORD):
    at.text_input[0].input(rut); at.text_input[1].input(pwd); at.button[0].click().run(); return at


def ir(at, pagina):
    at.session_state['nav_page'] = pagina; at.run(); return at


def boton(at, label):
    return [b for b in at.button if b.label == label]


def textos(at, cuales=('success', 'error', 'info', 'warning', 'markdown')):
    return ' | '.join(str(x.value) for c in cuales for x in getattr(at, c))


def q(sql):
    return psql(sql)


def tiene(at, key):
    try:
        at.session_state[key]; return True
    except (KeyError, Exception):
        return False


# Datos de prueba
q("""INSERT INTO compras (rut_proveedor, tipo_documento, folio, fecha_emision) VALUES
       ('76123456-8', 'FACTURA', 'T-1', '2026-12-01'), ('76123456-8', 'FACTURA', 'T-2', '2026-12-01')""")
q("""INSERT INTO compra_detalle (id_compra, cod_ingrediente, cod_unidad, cantidad_facturada, precio_unitario)
     SELECT id_compra, x.c, 'G', x.q, x.p FROM compras, (VALUES ('ING-102', 1000, 2), ('ING-110', 500, 4)) x(c, q, p)
      WHERE folio IN ('T-1', 'T-2')""")
T1 = int(q("SELECT id_compra FROM compras WHERE folio = 'T-1'"))
T2 = int(q("SELECT id_compra FROM compras WHERE folio = 'T-2'"))
N140 = q("SELECT nombre FROM ingredientes WHERE cod_ingrediente = 'ING-140'")
N150 = q("SELECT nombre FROM ingredientes WHERE cod_ingrediente = 'ING-150'")
N102 = q("SELECT nombre FROM ingredientes WHERE cod_ingrediente = 'ING-102'")

print('\n== Menú')
at = app(); at.run(); login(at, '11111111-1')
check('ya no existe la página vacía "Detalle de Boleta"', 'Detalle de Boleta' not in [b.label for b in at.button])
ir(at, 'Compras')
check('Compras tiene pestañas Resumen y Boletas', {'Resumen', 'Boletas'} <= {t.label for t in at.tabs} and not at.exception,
      [str(e.value)[:300] for e in at.exception])

print('\n== Editar una boleta (Administrador)')
at.session_state['tabs_compras'] = 'Boletas'; at.run()
at.text_input(key='boletas_buscar').input('T-1').run()
check('el filtro deja solo la T-1', at.selectbox(key='boletas_sel').value == T1, at.selectbox(key='boletas_sel').options)
k = f'{T1}_0'
check('resumen con neto 4.000 y total 4.760', any('Neto $4.000' in str(m.value) and 'Total $4.760' in str(m.value) for m in at.markdown))
at.text_input(key=f'bol_folio_{k}').input('T-1b')
at.selectbox(key=f'bol_estado_{k}').set_value('Pagado')
at.session_state[f'bol_lineas_{k}'] = {
    'edited_rows': {0: {'cantidad_facturada': 2000.0}}, 'deleted_rows': [1],
    'added_rows': [{'ingrediente': N140, 'cod_unidad': 'KG', 'cantidad_facturada': 1.0, 'precio_unitario': 3000.0}]}
at.run()
check('total calculado en vivo: neto 7.000 · IVA 1.330 · total 8.330',
      any('Neto $7.000' in str(m.value) and 'Total $8.330' in str(m.value) for m in at.markdown))
boton(at, 'Guardar cambios')[0].click().run()
check('mensaje "Compra guardada. Total $8.330"', 'Compra guardada. Total $8.330' in textos(at), textos(at))
check('en la base: N° T-1b, Pagado con fecha = emisión, 2 productos, total 8.330',
      q(f"SELECT folio || '|' || estado_pago || '|' || fecha_pago || '|' || monto_total::int FROM compras WHERE id_compra = {T1}")
      == 'T-1b|PAGADO|2026-12-01|8330'
      and q(f"SELECT string_agg(cod_ingrediente || ':' || cantidad_facturada::int, ',' ORDER BY cod_ingrediente) FROM compra_detalle WHERE id_compra = {T1}")
      == 'ING-102:2000,ING-140:1')
check('quedó en la auditoría', q(f"SELECT count(*) > 0 FROM auditoria_cambios WHERE tabla = 'compras'") == 't')

k = f'{T1}_1'
at.session_state['tabs_compras'] = 'Boletas'; at.run()
at.text_input(key='boletas_buscar').input('T-1b').run()
at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {}, 'deleted_rows': [],
    'added_rows': [{'ingrediente': N102, 'cod_unidad': 'G', 'cantidad_facturada': 5.0, 'precio_unitario': 1.0}]}
at.run()
boton(at, 'Guardar cambios')[0].click().run()
check('ingrediente repetido → error claro y nada cambia', 'aparece dos veces' in textos(at)
      and q(f"SELECT count(*) FROM compra_detalle WHERE id_compra = {T1}") == '2', textos(at))

at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {0: {'ingrediente': N150}}, 'deleted_rows': [], 'added_rows': []}
at.run()
boton(at, 'Guardar cambios')[0].click().run()
check('cambiar el ingrediente de una fila → se reemplaza la línea',
      q(f"SELECT string_agg(cod_ingrediente, ',' ORDER BY cod_ingrediente) FROM compra_detalle WHERE id_compra = {T1}") == 'ING-140,ING-150',
      textos(at))

k = f'{T1}_2'
at.session_state['tabs_compras'] = 'Boletas'; at.run()
at.text_input(key='boletas_buscar').input('T-1b').run()
at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {}, 'deleted_rows': [], 'added_rows': [
    {'ingrediente': N102, 'cod_unidad': 'CAJA', 'cantidad_facturada': 1.0, 'precio_unitario': 1.0}]}
at.text_input(key=f'bol_folio_{k}').input('T-1c')
at.run()
boton(at, 'Guardar cambios')[0].click().run()
check('unidad sin equivalencia → error claro y NADA cambia (ni el N°)',
      'falta su equivalencia' in textos(at) and q(f"SELECT folio FROM compras WHERE id_compra = {T1}") == 'T-1b', textos(at))

at.text_input(key=f'bol_folio_{k}').input('T-2')
at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {}, 'deleted_rows': [], 'added_rows': []}
at.run()
boton(at, 'Guardar cambios')[0].click().run()
check('N° que ya usa otra compra → error claro', 'Ya existe otra compra' in textos(at), textos(at))

at.text_input(key=f'bol_folio_{k}').input('T-1b')
at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {}, 'deleted_rows': [0, 1], 'added_rows': []}
at.run()
boton(at, 'Guardar cambios')[0].click().run()
check('quitar todos los productos → pide usar "Eliminar compra"', 'Eliminar compra' in textos(at), textos(at))

at.session_state[f'bol_lineas_{k}'] = {'edited_rows': {}, 'deleted_rows': [], 'added_rows': []}
at.run()
check('"Eliminar compra" deshabilitado hasta confirmar', boton(at, 'Eliminar compra')[0].disabled)
at.checkbox(key=f'boleta_{k}_seguro').check().run()
boton(at, 'Eliminar compra')[0].click().run()
check('compra eliminada con sus productos',
      q(f"SELECT count(*) FROM compras WHERE id_compra = {T1}") == '0'
      and q(f"SELECT count(*) FROM compra_detalle WHERE id_compra = {T1}") == '0' and 'Compra eliminada' in textos(at))

print('\n== Funcionario: solo confirma la recepción')
at = app(); at.run(); login(at, '22222222-2')
ir(at, 'Compras')
at.session_state['tabs_compras'] = 'Boletas'; at.run()
at.text_input(key='boletas_buscar').input('T-2').run()
kf = f'{T2}_0'
check('Funcionario no ve "Guardar cambios" ni "Eliminar compra"', not boton(at, 'Guardar cambios') and not boton(at, 'Eliminar compra'))
check('"Confirmar recepción" deshabilitado sin cambios', boton(at, 'Confirmar recepción')[0].disabled)
at.session_state[f'rec_lineas_{kf}'] = {'edited_rows': {0: {'cantidad_recibida': 600.0, 'observacion': 'llegó menos'}},
                                        'deleted_rows': [], 'added_rows': []}
at.run()
boton(at, 'Confirmar recepción')[0].click().run()
check('recepción guardada: línea FALTANTE y compra CON_DIFERENCIAS',
      q(f"SELECT estado_linea || '|' || observacion FROM compra_detalle WHERE id_compra = {T2} AND cod_ingrediente = 'ING-102'") == 'FALTANTE|llegó menos'
      and q(f"SELECT estado_recepcion FROM compras WHERE id_compra = {T2}") == 'CON_DIFERENCIAS', textos(at))
ir(at, 'Proveedores')
at.session_state['tabs_proveedores'] = 'Administrar'; at.run()  # solo se dibuja la pestaña abierta
check('Funcionario: Proveedores → Administrar solo informa', 'Solo el Gerente o el Administrador pueden editar proveedores' in textos(at))
ir(at, 'Inventario')
at.session_state['tabs_inventario'] = 'Ingredientes'; at.run()  # solo se dibuja la pestaña abierta
check('Funcionario: Inventario → Ingredientes solo informa', 'Solo el Gerente o el Administrador pueden editar ingredientes' in textos(at))

print('\n== Proveedores (Administrador)')
q("INSERT INTO proveedores (rut_proveedor, nombre) VALUES ('12345678-5', 'Proveedor de prueba')")
at = app(); at.run(); login(at, '11111111-1')
ir(at, 'Proveedores')
at.session_state['tabs_proveedores'] = 'Administrar'; at.run()  # solo se dibuja la pestaña abierta
check('pestañas Resumen y Administrar', {'Resumen', 'Administrar'} <= {t.label for t in at.tabs} and not at.exception)
at.selectbox(key='prov_sel').set_value('12345678-5').run()
kp = '12345678-5_0'
at.text_input(key=f'prov_email_{kp}').input('sin-arroba')
boton(at, 'Guardar cambios')[0].click().run()
check('email inválido → error claro', 'formato válido' in textos(at), textos(at))
at.text_input(key=f'prov_nombre_{kp}').input('  Feria   Central ')
at.text_input(key=f'prov_email_{kp}').input('ventas@feria.cl')
at.text_input(key=f'prov_giro_{kp}').input('Verdulería')
boton(at, 'Guardar cambios')[0].click().run()
check('proveedor guardado (espacios limpios)',
      q("SELECT nombre || '|' || email || '|' || giro FROM proveedores WHERE rut_proveedor = '12345678-5'") == 'Feria Central|ventas@feria.cl|Verdulería',
      textos(at))
at.selectbox(key='prov_sel').set_value('12345678-5').run()
boton(at, 'Desactivar')[0].click().run()
check('desactivado', q("SELECT activo FROM proveedores WHERE rut_proveedor = '12345678-5'") == 'f')
at.selectbox(key='prov_sel').set_value('12345678-5').run()
boton(at, 'Reactivar')[0].click().run()
check('reactivado', q("SELECT activo FROM proveedores WHERE rut_proveedor = '12345678-5'") == 't')
at.selectbox(key='prov_sel').set_value('76123456-8').run()
kp = f"76123456-8_{at.session_state['prov_version']}"
at.checkbox(key=f'prov_{kp}_seguro').check().run()
boton(at, 'Eliminar proveedor')[0].click().run()
check('proveedor con compras → no se elimina, sugiere desactivar', 'Desactívalo' in textos(at)
      and q("SELECT count(*) FROM proveedores WHERE rut_proveedor = '76123456-8'") == '1', textos(at))
at.selectbox(key='prov_sel').set_value('12345678-5').run()
kp = f"12345678-5_{at.session_state['prov_version']}"
at.checkbox(key=f'prov_{kp}_seguro').check().run()
boton(at, 'Eliminar proveedor')[0].click().run()
check('proveedor sin compras → eliminado', q("SELECT count(*) FROM proveedores WHERE rut_proveedor = '12345678-5'") == '0', textos(at))

print('\n== Ingredientes (Administrador)')
q("INSERT INTO ingredientes (nombre, nombre_normalizado, cod_unidad) VALUES ('Prueba sin uso', 'prueba sin uso', 'KG')")
CP = q("SELECT cod_ingrediente FROM ingredientes WHERE nombre = 'Prueba sin uso'")
ir(at, 'Inventario')
at.session_state['tabs_inventario'] = 'Ingredientes'; at.run()  # solo se dibuja la pestaña abierta
check('Inventario tiene la pestaña Ingredientes', 'Ingredientes' in {t.label for t in at.tabs} and not at.exception,
      [str(e.value)[:300] for e in at.exception])
at.selectbox(key='ing_sel').set_value(CP).run()
ki = f"{CP}_{at.session_state['ing_version'] if tiene(at, 'ing_version') else 0}"
check('ingrediente sin uso: la unidad se puede cambiar', not at.selectbox(key=f'ing_unidad_{ki}').disabled)
at.selectbox(key=f'ing_unidad_{ki}').set_value('G')
at.number_input(key=f'ing_minimo_{ki}').set_value(3.0)
at.text_input(key=f'ing_nombre_{ki}').input('prueba  renombrada')
boton(at, 'Guardar cambios')[0].click().run()
check('guardado: nombre con mayúscula, unidad G, mínimo 3',
      q(f"SELECT nombre || '|' || nombre_normalizado || '|' || cod_unidad || '|' || stock_minimo::int FROM ingredientes WHERE cod_ingrediente = '{CP}'")
      == 'Prueba renombrada|prueba renombrada|G|3', textos(at))
at.selectbox(key='ing_sel').set_value(CP).run()
ki = f"{CP}_{at.session_state['ing_version']}"
at.text_input(key=f'ing_nombre_{ki}').input(N102.upper())
boton(at, 'Guardar cambios')[0].click().run()
check('nombre de otro ingrediente (aunque cambien mayúsculas) → error claro', 'Ya existe otro ingrediente' in textos(at), textos(at))
at.selectbox(key='ing_sel').set_value('ING-102').run()
ki = f"ING-102_{at.session_state['ing_version']}"
check('ingrediente en uso: la unidad está bloqueada', at.selectbox(key=f'ing_unidad_{ki}').disabled)
at.checkbox(key=f'ing_{ki}_seguro').check().run()
boton(at, 'Eliminar ingrediente')[0].click().run()
check('ingrediente en uso → no se elimina, sugiere desactivar', 'Desactívalo' in textos(at)
      and q("SELECT count(*) FROM ingredientes WHERE cod_ingrediente = 'ING-102'") == '1', textos(at))
boton(at, 'Desactivar')[0].click().run()
check('ingrediente desactivado', q("SELECT activo FROM ingredientes WHERE cod_ingrediente = 'ING-102'") == 'f')
at.selectbox(key='ing_sel').set_value('ING-102').run()
boton(at, 'Reactivar')[0].click().run()
check('ingrediente reactivado', q("SELECT activo FROM ingredientes WHERE cod_ingrediente = 'ING-102'") == 't')
at.selectbox(key='ing_sel').set_value(CP).run()
ki = f"{CP}_{at.session_state['ing_version']}"
at.checkbox(key=f'ing_{ki}_seguro').check().run()
boton(at, 'Eliminar ingrediente')[0].click().run()
check('ingrediente sin uso → eliminado', q(f"SELECT count(*) FROM ingredientes WHERE cod_ingrediente = '{CP}'") == '0', textos(at))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
