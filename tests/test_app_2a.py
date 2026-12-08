"""Prueba de integración del sub-paso 2a contra un 'Supabase' local:
PostgREST real (puerto 53000) + proxy /rest/v1 + Auth falso que emite JWT HS256.
Ejecutar con el python del .venv, cwd = raíz del proyecto, argumento = raíz."""
from datetime import date
import base64, hashlib, hmac, json, os, sys, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
os.chdir(ROOT)
SECRET = b'secreto-de-prueba-local-de-32-caracteres-min'
REST = 'http://127.0.0.1:53000'


def jwt(payload):
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
    h = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())
    p = b64(json.dumps(payload).encode())
    sig = b64(hmac.new(SECRET, f'{h}.{p}'.encode(), hashlib.sha256).digest())
    return f'{h}.{p}.{sig}'


USERS = {'gerente@test.cl': '00000000-0000-0000-0000-00000000000a',
         'admin@test.cl': '00000000-0000-0000-0000-00000000000b',
         'func@test.cl': '00000000-0000-0000-0000-00000000000c'}
PASSWORD = 'clave123'
CALLS = []


def session_for(uid, ttl=3600):
    exp = int(time.time()) + ttl
    return {'access_token': jwt({'sub': uid, 'role': 'authenticated', 'exp': exp}),
            'refresh_token': 'rt-' + uid, 'expires_in': ttl, 'expires_at': exp, 'user': {'id': uid}}


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def _rest(self, method):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(REST + self.path[len('/rest/v1'):], data=body, method=method)
        for h in ('Authorization', 'Content-Type', 'Range', 'Range-Unit', 'Prefer'):
            if self.headers.get(h): req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req) as r: code, data = r.status, r.read()
        except urllib.error.HTTPError as e: code, data = e.code, e.read()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self): self._rest('GET')

    def do_POST(self):
        if self.path.startswith('/auth/v1/token'):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            CALLS.append(self.path.split('grant_type=')[-1])
            if 'refresh_token' in self.path:
                return self._send(200, session_for(body['refresh_token'][3:]))
            uid = USERS.get(body.get('email'))
            if not uid or body.get('password') != PASSWORD:
                return self._send(400, {'error': 'invalid_grant', 'error_description': 'Invalid login credentials'})
            return self._send(200, session_for(uid))
        if self.path.startswith('/auth/v1/logout'):
            CALLS.append('logout'); self.rfile.read(int(self.headers.get('Content-Length') or 0))
            return self._send(204, {})
        self._rest('POST')


srv = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ['SUPABASE_URL'] = f'http://127.0.0.1:{srv.server_port}'
os.environ['SUPABASE_ANON_KEY'] = jwt({'role': 'anon'})
os.environ['SUPABASE_SERVICE_ROLE_KEY'] = jwt({'role': 'service_role'})
os.environ.pop('DEMO_MODE', None)

from streamlit.testing.v1 import AppTest  # noqa: E402

RESULTS = []


def check(name, cond, detail=''):
    RESULTS.append((name, bool(cond)))
    print(('  OK   ' if cond else '  FALLA') + f' {name}' + (f' — {detail}' if detail and not cond else ''))


def textos(at):
    out = [m.value for m in at.markdown] + [e.value for e in at.error] + [i.value for i in at.info] \
        + [w.value for w in at.warning] + [c.value for c in at.caption] + [t.value for t in at.toast]
    return ' | '.join(str(x) for x in out)


def new_app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=90)


def login(at, rut, pwd):
    at.text_input[0].input(rut); at.text_input[1].input(pwd)
    at.button[0].click().run()
    return at


def ventas_todo(at):
    """Abre Ventas con un período que incluye todas las ventas de prueba."""
    at.session_state['periodo_opcion'] = 'Personalizado'
    at.session_state['periodo_desde'] = date(2020, 1, 1)
    at.session_state['periodo_hasta'] = date.today()
    at.session_state['nav_page'] = 'Ventas'
    at.run()


PAGES = ['Dashboard', 'Ventas', 'Compras', 'Recetas', 'Inventario',
         'Proveedores', 'Reportes', 'Importación de datos', 'Usuarios']

print('\n== Pantalla de acceso')
at = new_app(); at.run()
check('arranca sin excepciones', not at.exception, at.exception)
check('no existe la opción Registrarse', 'Registrarse' not in textos(at) and len(at.radio) == 0)
check('formulario con RUT y contraseña (+ campo oculto de sesión guardada)', [t.label for t in at.text_input] == ['RUT', 'Contraseña', 'Sesión guardada'])
check('autocomplete en RUT y contraseña', at.text_input[0].proto.autocomplete == 'username'
      and at.text_input[1].proto.autocomplete == 'current-password')

print('\n== Login: casos de error')
login(at, '12.345.678-9', PASSWORD)
check('RUT con DV inválido → mensaje', 'RUT no es válido' in textos(at))
login(at, '12.345.678-5', 'otra')
check('contraseña incorrecta → mensaje genérico', 'RUT o contraseña incorrectos' in textos(at))
login(at, '9.999.999-3', PASSWORD)
check('RUT no registrado → mismo mensaje genérico', 'RUT o contraseña incorrectos' in textos(at))
check('sigue sin sesión', at.session_state['auth_user'] is None if 'auth_user' in at.session_state else True)

print('\n== Login correcto como Gerente (RUT con puntos y sin guion)')
at = new_app(); at.run(); login(at, '12.345.6785', PASSWORD)
check('sesión iniciada', 'auth_user' in at.session_state and at.session_state['auth_user']['rol'] == 'Gerente',
      textos(at))
check('sin excepciones tras login', not at.exception, at.exception)
user = at.session_state['auth_user']
check('perfil leído de usuarios (RLS)', user['nombre'] == 'Gerente' and user['rut'] == '12345678-5')
check('las ventas no se leen hasta abrir la página Ventas', 'live_data' not in at.session_state)
ventas_todo(at)
data = at.session_state['live_data']
check('ventas desde v_ventas_detalle (sin canceladas)', round(data['ventas'].monto_venta.sum()) == 419800,
      data['ventas'].monto_venta.sum())
check('en memoria solo las ventas del período', set(data) == {'rango', 'ventas'}, set(data))
at.session_state['periodo_hasta'] = date(2020, 1, 2); at.run()
check('el filtro de período lo hace la base', at.session_state['live_data']['ventas'].empty
      and at.session_state['live_data']['rango'][1] == date(2020, 1, 2))
ventas_todo(at)
check('ventas con el nombre del plato de la carta', 'Lomo Saltado' in set(data['ventas'].nombre_producto))
check('medio de pago desde venta_pagos', 'Tarj. Débito' in set(data['ventas'].medio_pago))
menu = [b.label for b in at.button]
check('menú del Gerente con Configuración (catálogos) y Usuarios', 'Configuración' in menu and 'Usuarios' in menu, menu)

print('\n== Recorrido de páginas (Gerente)')
for p in PAGES:
    at.session_state['nav_page'] = p
    at.run()
    ok = not at.exception
    if p == 'Detalle de Boleta':
        ok = ok and 'se reconstruye sobre el esquema v2' in textos(at)
    check(f'página {p}', ok, at.exception or textos(at)[:200])

print('\n== Renovación automática del token')
before = at.session_state['auth_session']['access_token']
s = dict(at.session_state['auth_session']); s['expires_at'] = int(time.time()) + 30
at.session_state['auth_session'] = s
at.session_state['nav_page'] = 'Ventas'; at.run()
check('token renovado antes de expirar', 'refresh_token' in CALLS and
      at.session_state['auth_session']['expires_at'] > time.time() + 600)

print('\n== Cerrar sesión')
logout = [b for b in at.button if b.label.startswith('Cerrar sesión')][0]
logout.click().run()
check('vuelve a la pantalla de acceso', 'auth_user' not in at.session_state and len(at.text_input) == 2)
check('se llamó a logout de Supabase Auth', 'logout' in CALLS)

print('\n== Funcionario')
at = new_app(); at.run(); login(at, '22222222-2', PASSWORD)
menu = [b.label for b in at.button]
check('Funcionario no ve Usuarios en el menú', 'Usuarios' not in menu and 'Ventas' in menu, menu)
at.session_state['nav_page'] = 'Usuarios'; at.run()
check('y no puede forzar la página', 'Usuarios' != at.session_state['nav_page'] or 'No tienes permisos' in textos(at))
ventas_todo(at)
check('Funcionario lee ventas (RLS lectura)', round(at.session_state['live_data']['ventas'].monto_venta.sum()) == 419800)

print('\n== Usuario desactivado')
urllib.request.urlopen(urllib.request.Request(
    REST + '/usuarios?rut=eq.11111111-1', data=json.dumps({'activo': False}).encode(), method='PATCH',
    headers={'Authorization': 'Bearer ' + os.environ['SUPABASE_SERVICE_ROLE_KEY'], 'Content-Type': 'application/json'}))
at = new_app(); at.run(); login(at, '11.111.111-1', 'otra-clave')
check('desactivado + contraseña incorrecta → mensaje genérico', 'auth_user' not in at.session_state and
      'RUT o contraseña incorrectos' in textos(at) and 'desactivada' not in textos(at))
at = new_app(); at.run(); login(at, '11.111.111-1', PASSWORD)
check('desactivado + contraseña correcta → "cuenta desactivada"', 'auth_user' not in at.session_state and
      'Tu cuenta está desactivada' in textos(at), textos(at)[-200:])
check('los errores son avisos flotantes (toast), no fijos', len(at.toast) >= 1 and
      not any('desactivada' in str(e.value) for e in at.error))
import requests as _rq
_r = _rq.post(os.environ['SUPABASE_URL'] + '/rest/v1/rpc/cuenta_por_rut', json={'p_rut': '12345678-5'},
              headers={'Authorization': 'Bearer ' + jwt({'sub': '00000000-0000-0000-0000-00000000000a', 'role': 'authenticated'})})
check('authenticated no puede usar cuenta_por_rut', _r.status_code in (401, 403, 404), _r.status_code)
subprocess_ok = __import__('subprocess').run(['docker', 'exec', 'csp_pg_test', 'psql', '-U', 'postgres', '-q', '-c',
    "ALTER FUNCTION cuenta_por_rut(TEXT) RENAME TO cuenta_por_rut_x; NOTIFY pgrst, 'reload schema';"]).returncode == 0
time.sleep(2)
at = new_app(); at.run(); login(at, '12345678-5', PASSWORD)
check('sin cuenta_por_rut (esquema anterior): el login sigue funcionando', subprocess_ok and 'auth_user' in at.session_state)
__import__('subprocess').run(['docker', 'exec', 'csp_pg_test', 'psql', '-U', 'postgres', '-q', '-c',
    "ALTER FUNCTION cuenta_por_rut_x(TEXT) RENAME TO cuenta_por_rut; NOTIFY pgrst, 'reload schema';"])
time.sleep(2)

print('== Sin modo demo')
os.environ['DEMO_MODE'] = '1'
at = new_app(); at.run(); login(at, '12345678-5', '')
check('DEMO_MODE ya no permite entrar sin contraseña', 'auth_user' not in at.session_state and 'Modo demostración' not in textos(at))
os.environ.pop('DEMO_MODE')

print('\n== Sin configuración de Supabase')
for k in ('SUPABASE_URL', 'SUPABASE_ANON_KEY'): os.environ[k] = ''
at = new_app(); at.run()
check('muestra cómo configurarlo', 'Falta configurar Supabase' in textos(at))

fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
