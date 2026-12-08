"""2e: Dashboard (Looker Studio), indicadores por módulo y Ajustar stock. Reusa el proxy de test_app_2b."""
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from datetime import date, timedelta
import pandas as pd
from streamlit.testing.v1 import AppTest
from src import catalogos as C, indicadores as I, inventario as INV


def q(sql):
    return psql(sql)


def tok(rut):
    return db.sign_in(db.rpc_service('correo_por_rut', {'p_rut': rut}), PASSWORD)['access_token']


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)


def login(at, rut):
    at.text_input[0].input(rut); at.text_input[1].input(PASSWORD); at.button[0].click().run(); return at


def ir(at, pagina):
    at.session_state['nav_page'] = pagina; at.run(); return at


def boton(at, label):
    return [b for b in at.button if b.label == label]


def textos(at, cuales=('success', 'error', 'info', 'warning', 'markdown')):
    return ' | '.join(str(x.value) for c in cuales for x in getattr(at, c))


def md(at):
    return ' '.join(str(m.value) for m in at.markdown)


TA, TF = tok('11111111-1'), tok('22222222-2')        # Administrador, Funcionario
HOY = date.today()

print('\n== Link de Looker Studio')
L = C.link_insercion
check('link normal → link de inserción',
      L('https://lookerstudio.google.com/reporting/ab-1/page/p_x') == 'https://lookerstudio.google.com/embed/reporting/ab-1/page/p_x')
check('link nuevo de Data Studio (datastudio.google.com) → inserción',
      L('https://datastudio.google.com/u/0/reporting/ab-1/page/p_x/edit') == 'https://datastudio.google.com/embed/reporting/ab-1/page/p_x',
      L('https://datastudio.google.com/u/0/reporting/ab-1/page/p_x/edit'))
check('link de edición con /u/0/ y /edit → inserción',
      L('https://lookerstudio.google.com/u/0/reporting/ab-1/page/p_x/edit') == 'https://lookerstudio.google.com/embed/reporting/ab-1/page/p_x')
check('código <iframe> pegado → toma el src',
      L('<iframe width="600" src="https://lookerstudio.google.com/embed/reporting/ab-1/page/p_x" frameborder="0"></iframe>')
      == 'https://lookerstudio.google.com/embed/reporting/ab-1/page/p_x')
check('datastudio.google.com con parámetros → sin parámetros',
      L('https://datastudio.google.com/reporting/zz?s=1') == 'https://datastudio.google.com/embed/reporting/zz')
check('vacío → None (quitar)', L('  ') is None)
for t, txt in [('https://lookerstudio.google.com/s/abc', 'link corto'), ('https://evil.com/reporting/x', 'Data Studio'),
               ('javascript:alert(1)', 'Data Studio')]:
    try:
        L(t); ok, e = False, 'no lanzó error'
    except C.CatalogoError as ex:
        ok, e = txt in str(ex), str(ex)
    check(f'rechaza {t[:35]}', ok, e)
check('abrir en pestaña nueva = link sin /embed/',
      C.link_normal('https://lookerstudio.google.com/embed/reporting/ab-1') == 'https://lookerstudio.google.com/reporting/ab-1')
check('al inicio no hay informe', C.leer_looker(TA) is None)
try:
    C.guardar_looker(TF, 'https://lookerstudio.google.com/reporting/ab-1'); ok = False
except C.CatalogoError as e:
    ok = 'permiso' in str(e)
check('Funcionario no puede guardar el link', ok and C.leer_looker(TA) is None)

print('\n== Ajustar stock (funciones)')
ING = q("SELECT cod_ingrediente || '|' || nombre FROM ingredientes WHERE cod_receta IS NULL AND activo ORDER BY nombre LIMIT 2").splitlines()
(C1, N1), (C2, N2) = [x.split('|', 1) for x in ING]
st0 = INV.stock_actual(TA)
check('stock_actual: solo ingredientes base, con estado', len(st0) == int(q("SELECT count(*) FROM ingredientes WHERE cod_receta IS NULL"))
      and set(st0.estado) <= {'OK', 'Reponer', 'Sin stock', 'Inactivo'})
sa = INV.stock_al(TA, HOY).set_index('cod_ingrediente').stock_sistema
vs = st0.set_index('cod_ingrediente').stock_teorico
comunes = sa.index.intersection(vs.index)
check('stock_al(hoy) = vista v_stock_actual', len(comunes) > 3 and (sa[comunes] - vs[comunes]).abs().max() < 0.001)
for fn, txt in [(lambda: INV.ajustar(TA, HOY, {}), 'No ingresaste'),
                (lambda: INV.ajustar(TA, HOY + timedelta(days=1), {C1: 1}), 'futura'),
                (lambda: INV.ajustar(TA, HOY, {C1: -1}), 'negativo'),
                (lambda: INV.ajustar(TF, HOY, {C1: 1}), 'Solo el Gerente')]:
    try:
        fn(); ok, e = False, 'no lanzó error'
    except INV.InventarioError as ex:
        ok, e = txt in str(ex), str(ex)
    check(f'error claro: {txt}', ok, e)
ayer = HOY - timedelta(days=1)
check('ajuste de ayer para 2 ingredientes', INV.ajustar(TA, ayer, {C1: 12.5, C2: 0}, 'conteo prueba') == 2)
st1 = INV.stock_actual(TA).set_index('cod_ingrediente')
mov_hoy = float(q(f"SELECT COALESCE(sum(cantidad), 0) FROM v_movimientos_inventario WHERE cod_ingrediente = '{C1}' AND fecha > '{ayer}'"))
check('stock de hoy = ajuste de ayer + movimientos de hoy', abs(st1.stock_teorico[C1] - (12.5 + mov_hoy)) < 0.001,
      (st1.stock_teorico[C1], mov_hoy))
check('último ajuste = ayer', st1.fecha_ultimo_conteo[C1] == ayer)
h = INV.historial(TA)
fila = h[(h.fecha == ayer) & (h.cod_ingrediente == C1)]
check('historial: ajuste manual con responsable y observación', len(fila) == 1 and fila.origen.iloc[0] == 'Ajuste manual'
      and fila.observacion.iloc[0] == 'conteo prueba' and isinstance(fila.responsable.iloc[0], str), fila.to_dict('records'))
INV.deshacer(TA, ayer, C2)
check('deshacer uno: el otro sigue', q(f"SELECT count(*) FROM conteo_detalle d JOIN conteos_inventario c USING (id_conteo) WHERE fecha = '{ayer}'") == '1')
try:
    INV.deshacer(TF, ayer, C1); ok = False
except INV.InventarioError as e:
    ok = 'Solo el Gerente' in str(e)
check('Funcionario no puede deshacer', ok)
INV.deshacer(TA, ayer, C1)
check('deshacer el último: el día desaparece', q(f"SELECT count(*) FROM conteos_inventario WHERE fecha = '{ayer}'") == '0')

print('\n== Indicadores contra la base')
D0, D1 = date(2020, 1, 1), date(2040, 12, 31)
c = I.compras(TA, D0, D1)
check('compras del período = suma SQL', abs(c.total_periodo - float(q("SELECT COALESCE(sum(monto_total),0) FROM compras"))) < 1
      and c.documentos_periodo == int(q("SELECT count(*) FROM compras")))
check('por pagar = v_cuentas_por_pagar', abs(c.por_pagar - float(q("SELECT COALESCE(sum(monto_total),0) FROM v_cuentas_por_pagar"))) < 1)
check('vencido y por vencer = SQL',
      c.docs_vencidos == int(q("SELECT count(*) FROM v_cuentas_por_pagar WHERE situacion = 'VENCIDO'"))
      and c.docs_por_vencer == int(q("SELECT count(*) FROM v_cuentas_por_pagar WHERE situacion = 'POR_VENCER'")))
check('cuentas: la más urgente primero', c.cuentas.empty or list(c.cuentas.situacion) == sorted(
      c.cuentas.situacion, key=['VENCIDO', 'POR_VENCER', 'AL_DIA', 'SIN_VENCIMIENTO'].index))
k = I.inventario(INV.stock_actual(TA))
check('inventario: activos y para reponer = SQL',
      k.activos == int(q("SELECT count(*) FROM v_stock_actual WHERE activo"))
      and k.reponer == int(q("SELECT count(*) FROM v_stock_actual WHERE activo AND stock_teorico <= stock_minimo")),
      (k.activos, k.reponer))
p = I.proveedores(TA, D0, D1)
check('proveedores: comprado total y deuda = SQL (la deuda solo de documentos con proveedor)',
      abs(p.tabla.comprado.sum() - c.total_periodo) < 1
      and abs(p.tabla.por_pagar.sum() - float(q("SELECT COALESCE(sum(monto_total),0) FROM v_cuentas_por_pagar WHERE rut_proveedor IS NOT NULL"))) < 1,
      (p.tabla.comprado.sum(), c.total_periodo, p.tabla.por_pagar.sum()))
check('proveedores: principal y % coherentes', p.principal == p.tabla.iloc[0].nombre and 0 < p.principal_pct <= 100)

print('\n== Pantallas (Administrador)')
at = app(); at.run(); login(at, '11111111-1')
check('Dashboard sin informe: aviso y botón a Configuración', 'Aún no hay un informe' in textos(at) and boton(at, 'Ir a Configuración'),
      textos(at)[:300])
boton(at, 'Ir a Configuración')[0].click().run()
check('el botón lleva a Configuración', at.session_state['nav_page'] == 'Configuración' and not at.exception)
at.session_state['tabs_config'] = 'Dashboard'; at.run()  # solo se dibuja la pestaña abierta
at.text_input(key='looker_link').input('https://otro-sitio.com/x')
[b for b in at.button if b.label == 'Guardar link'][0].click().run()
check('link inválido: error y no se guarda', any('Data Studio' in str(e.value) for e in at.error) and C.leer_looker(TA) is None,
      textos(at)[:300])
at.text_input(key='looker_link').input('https://lookerstudio.google.com/u/0/reporting/ab-1/page/p_x/edit')
[b for b in at.button if b.label == 'Guardar link'][0].click().run()
check('link válido: se guarda convertido a inserción',
      C.leer_looker(TA) == 'https://lookerstudio.google.com/embed/reporting/ab-1/page/p_x', (C.leer_looker(TA), textos(at)[:200]))
ir(at, 'Dashboard')
check('Dashboard con informe: sin errores y con "Ver en pantalla completa"', not at.exception
      and any('Ver en pantalla completa' in str(getattr(x, 'label', '')) for x in at.get('link_button')),
      [str(e.value)[:300] for e in at.exception])
check('el informe se inserta (iframe)', 'embed/reporting/ab-1' in str(at.get('iframe')) or any(
      'embed/reporting/ab-1' in str(x.proto) for x in at.get('iframe')), str(at.get('iframe'))[:300])

ir(at, 'Compras')
check('Compras → Resumen: tarjetas', not at.exception and all(t in md(at) for t in ('Por pagar', 'Vencidas', 'Por vencer',
      'Recepciones con diferencias')), [str(e.value)[:300] for e in at.exception])
ir(at, 'Ventas')
check('Ventas: sin las tarjetas que ya están en Data Studio, con gráficos y registro', not at.exception
      and 'Ticket promedio' not in md(at) and 'Más vendido' not in md(at) and 'Registro de ventas' in md(at),
      [str(e.value)[:300] for e in at.exception])
ir(at, 'Proveedores')
check('Proveedores → Resumen: tarjetas y tabla', not at.exception and 'Proveedor principal' in md(at) and len(at.dataframe) >= 1,
      [str(e.value)[:300] for e in at.exception])

ir(at, 'Inventario')
check('Inventario → Stock: tarjetas y botón Guardar ajuste (deshabilitado sin datos)', not at.exception
      and 'Para reponer' in md(at) and boton(at, 'Guardar ajuste') and boton(at, 'Guardar ajuste')[0].disabled,
      [str(e.value)[:300] for e in at.exception])
from views.indicadores import _clave_editor
check('Ajustar stock: sin ingredientes elegidos pide buscarlos (no muestra los 28 de una vez)',
      'Busca y elige los ingredientes' in textos(at), textos(at)[:300])
at.multiselect(key='ajuste_elegidos_0').set_value([C1]).run()
key = _clave_editor(HOY, 0, [C1])
at.session_state[key] = {'edited_rows': {0: {'Stock real': 4.25}}, 'added_rows': [], 'deleted_rows': []}
at.run()
check('al escribir un stock real: resumen de lo que se ajustará', any('Vas a ajustar 1 ingrediente' in str(x.value) for x in at.caption))
at.multiselect(key='ajuste_elegidos_0').set_value([C1, C2]).run()
check('al agregar otro ingrediente no se pierde lo escrito', any('Vas a ajustar 1 ingrediente' in str(x.value) for x in at.caption)
      and at.session_state['ajuste_valores_0'] == {C1: 4.25}, at.session_state['ajuste_valores_0'])
boton(at, 'Agregar todos')[0].click().run()
check('"Agregar todos" pone todos los ingredientes activos', len(at.multiselect(key='ajuste_elegidos_0').value) >= 2
      and C1 in at.multiselect(key='ajuste_elegidos_0').value)
at.multiselect(key='ajuste_elegidos_0').set_value([C1]).run()
boton(at, 'Guardar ajuste')[0].click().run()
check('Guardar ajuste: queda en la base con el stock escrito',
      q(f"SELECT cantidad_contada FROM conteo_detalle d JOIN conteos_inventario c USING (id_conteo) WHERE fecha = '{HOY}' AND cod_ingrediente = '{C1}'") == '4.250',
      textos(at)[:300])
check('mensaje de éxito', 'Stock ajustado: 1 ingrediente' in textos(at), textos(at)[:300])
check('stock de hoy = 4,25 (ajuste de cierre de hoy)', abs(INV.stock_actual(TA).set_index('cod_ingrediente').stock_teorico[C1] - 4.25) < 0.001)
at.checkbox(key='ajuste_deshacer_ok_1').check().run()
boton(at, 'Deshacer ajuste')[0].click().run()
check('Deshacer desde la pantalla', q(f"SELECT count(*) FROM conteos_inventario WHERE fecha = '{HOY}'") == '0'
      and 'Se deshizo el ajuste' in textos(at), textos(at)[:300])

print('\n== Pantallas (Funcionario)')
at = app(); at.run(); login(at, '22222222-2')
check('Funcionario ve el informe en el Dashboard', not at.exception and any(
      'Ver en pantalla completa' in str(getattr(x, 'label', '')) for x in at.get('link_button')))
check('Funcionario no ve Configuración', 'Configuración' not in [b.label for b in at.button])
ir(at, 'Inventario')
check('Funcionario ve el stock pero no puede ajustar ni deshacer', not at.exception and 'Para reponer' in md(at)
      and not boton(at, 'Guardar ajuste') and not boton(at, 'Deshacer ajuste'))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
