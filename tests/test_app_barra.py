"""Barra lateral limpia + barra de período/actualizar bajo el título. Reusa el proxy de test_app_2b."""
import re
import os, sys
ROOT = sys.argv[1]
src = open(os.path.join(os.path.dirname(__file__), 'test_app_2b.py'), encoding='utf-8').read()
exec(compile(src[:src.index("G = '00000000-0000-0000-0000-00000000000a'")], 'test_app_2b_cabecera', 'exec'))

from datetime import date, timedelta
from streamlit.testing.v1 import AppTest
from src import periodo as PER

HOY = date.today()

print('\n== Cálculo de períodos')
d = date(2026, 3, 15)
check('Este mes', PER.rango('Este mes', hoy=d) == (date(2026, 3, 1), d))
check('Mes anterior (febrero)', PER.rango('Mes anterior', hoy=d) == (date(2026, 2, 1), date(2026, 2, 28)))
check('Mes anterior en enero → diciembre', PER.rango('Mes anterior', hoy=date(2026, 1, 10)) == (date(2025, 12, 1), date(2025, 12, 31)))
check('Últimos 30 días incluye hoy', PER.rango('Últimos 30 días', hoy=d) == (d - timedelta(days=29), d))
check('Este año', PER.rango('Este año', hoy=d) == (date(2026, 1, 1), d))
check('Personalizado', PER.rango('Personalizado', date(2025, 5, 1), date(2025, 5, 31), hoy=d) == (date(2025, 5, 1), date(2025, 5, 31)))


def md(at):
    """Texto de los markdown sin etiquetas HTML (las fechas de las tarjetas van en <span>)."""
    return re.sub(r'<[^>]+>', '', ' '.join(str(m.value) for m in at.markdown))


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=120)


def login(at, rut):
    at.text_input[0].input(rut); at.text_input[1].input(PASSWORD); at.button[0].click().run(); return at


def ir(at, pagina):
    at.session_state['nav_page'] = pagina; at.run(); return at


def exc(at):
    return [str(e.value)[:300] for e in at.exception]


def actualizar(at):
    return [b for b in at.button if b.label == '' and (b.help or '') == 'Actualizar datos']


print('\n== Barra lateral')
at = app(); at.run(); login(at, '11111111-1')
check('sin errores al entrar', not at.exception, exc(at))
check('sin período, checkbox ni meta en la barra lateral',
      not at.sidebar.date_input and not at.sidebar.checkbox and not at.sidebar.number_input
      and not [b for b in at.sidebar.button if 'Actualizar' in b.label])
check('sin el aviso "SUPABASE"', not any('<div class="csp-source"' in str(m.value) for m in at.markdown))
check('Dashboard sin barra de período', not [s for s in at.selectbox if s.label == 'Período'])

print('\n== Período por página')
for pagina in ('Ventas', 'Compras', 'Proveedores', 'Recetas'):
    ir(at, pagina)
    sel = [s for s in at.selectbox if s.label == 'Período']
    check(f'{pagina}: barra con período y botón actualizar', not at.exception and len(sel) == 1 and len(actualizar(at)) == 1,
          exc(at))
ir(at, 'Inventario')
check('Inventario: solo botón actualizar (sin período)', not at.exception and not [s for s in at.selectbox if s.label == 'Período']
      and len(actualizar(at)) == 1, exc(at))

ir(at, 'Ventas')
sel = [s for s in at.selectbox if s.label == 'Período'][0]
check('por defecto "Este mes"', sel.value == 'Este mes')
ini = HOY.replace(day=1)
check('rango de fechas junto al selector', any(f'{ini:%d-%m-%Y} al {HOY:%d-%m-%Y}' in str(c.value) for c in at.markdown))

sel.set_value('Personalizado').run()
check('Personalizado muestra Desde y Hasta', not at.exception and {'Desde', 'Hasta'} <= {x.label for x in at.date_input}, exc(at))
at.date_input(key='_w_periodo_desde').set_value(date(2020, 1, 1)).run()
at.date_input(key='_w_periodo_hasta').set_value(date(2020, 1, 31)).run()
check('el rango personalizado se muestra', not at.exception, exc(at))

ir(at, 'Compras')
check('las tarjetas (Compras) usan el rango personalizado', '01-01-2020 a 31-01-2020' in md(at))
ir(at, 'Proveedores')
sel = [s for s in at.selectbox if s.label == 'Período'][0]
check('el período se mantiene al cambiar de página', sel.value == 'Personalizado'
      and at.date_input(key='_w_periodo_desde').value == date(2020, 1, 1)
      and at.date_input(key='_w_periodo_hasta').value == date(2020, 1, 31), (sel.value,))
ir(at, 'Inventario'); ir(at, 'Compras')
check('se mantiene incluso pasando por una página sin período',
      [s for s in at.selectbox if s.label == 'Período'][0].value == 'Personalizado'
      and '01-01-2020 a 31-01-2020' in md(at))

at.date_input(key='_w_periodo_desde').set_value(date(2020, 2, 1)).run()
check('Desde > Hasta → error claro', any('no puede ser posterior' in str(e.value) for e in at.error), exc(at))
at.date_input(key='_w_periodo_desde').set_value(date(2020, 1, 1)).run()

[s for s in at.selectbox if s.label == 'Período'][0].set_value('Mes anterior').run()
fin = HOY.replace(day=1) - timedelta(days=1)
check('Mes anterior aplicado', f'{fin.replace(day=1):%d-%m-%Y} a {fin:%d-%m-%Y}' in md(at))

print('\n== Actualizar datos')
ir(at, 'Ventas')
at.session_state['live_data']['ventas'] = at.session_state['live_data']['ventas'].iloc[0:0]   # simula datos viejos
marca = id(at.session_state['live_data'])
actualizar(at)[0].click().run()
check('Actualizar recarga los datos desde la base', not at.exception and id(at.session_state['live_data']) != marca, exc(at))

print('\n== Recetas (página nueva, Paso 3)')
ir(at, 'Recetas')
textos_rec = ' '.join(str(x.value) for x in list(at.caption) + list(at.info))
check('Recetas: sin la casilla vieja de unidades; meta de food cost desde la base (o aviso de carta vacía)',
      not at.exception and not any('Confirmo unidades' in c.label for c in at.checkbox)
      and ('Meta de food cost' in textos_rec or 'Aún no hay carta' in textos_rec), (exc(at), textos_rec[:200]))

print('\n== Funcionario')
at = app(); at.run(); login(at, '22222222-2')
ir(at, 'Ventas')
check('Funcionario también tiene período y actualizar', not at.exception and [s for s in at.selectbox if s.label == 'Período']
      and actualizar(at), exc(at))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
