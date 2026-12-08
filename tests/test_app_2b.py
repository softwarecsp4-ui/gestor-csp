"""Integración del sub-paso 2b (Gestión de usuarios) contra Supabase local simulado.
Uso: python test_app_2b.py <raiz_copia_sin_secrets>"""
import base64, hashlib, hmac, json, os, subprocess, sys, threading, time, uuid, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = sys.argv[1]; sys.path.insert(0, ROOT); os.chdir(ROOT)
assert not os.path.exists(os.path.join(ROOT, '.streamlit', 'secrets.toml')), 'la copia no debe tener secrets'
SECRET = b'secreto-de-prueba-local-de-32-caracteres-min'
REST = 'http://127.0.0.1:53000'


def jwt(p):
    b = lambda x: base64.urlsafe_b64encode(x).rstrip(b'=').decode()
    h = b(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode()); q = b(json.dumps(p).encode())
    return f'{h}.{q}.' + b(hmac.new(SECRET, f'{h}.{q}'.encode(), hashlib.sha256).digest())


SERVICE = jwt({'role': 'service_role'})
PASSWORD = 'clave123'
USERS = {'gerente@test.cl': '00000000-0000-0000-0000-00000000000a',
         'admin@test.cl': '00000000-0000-0000-0000-00000000000b',
         'func@test.cl': '00000000-0000-0000-0000-00000000000c'}
PWD = {uid: PASSWORD for uid in USERS.values()}
LOCK = threading.Lock()


def psql(sql):
    r = subprocess.run(['docker', 'exec', 'csp_pg_test', 'psql', '-U', 'postgres', '-tA', '-v', 'ON_ERROR_STOP=1', '-c', sql],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def session_for(uid):
    exp = int(time.time()) + 3600
    return {'access_token': jwt({'sub': uid, 'role': 'authenticated', 'exp': exp}), 'refresh_token': 'rt-' + uid,
            'expires_in': 3600, 'expires_at': exp, 'user': {'id': uid}}


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body=None):
        data = json.dumps(body if body is not None else {}).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else None

    def _rest(self, method):
        body = self._body()
        req = urllib.request.Request(REST + self.path[len('/rest/v1'):], data=body, method=method)
        for h in ('Authorization', 'Content-Type', 'Range', 'Range-Unit', 'Prefer'):
            if self.headers.get(h): req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req) as r: code, data = r.status, r.read()
        except urllib.error.HTTPError as e: code, data = e.code, e.read()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def _admin(self, method):
        if self.headers.get('Authorization') != 'Bearer ' + SERVICE:
            self._body(); return self._send(401, {'msg': 'not admin'})
        body = json.loads(self._body() or b'{}')
        with LOCK:
            if method == 'POST':
                if body['email'] in USERS:
                    return self._send(422, {'msg': 'A user with this email address has already been registered'})
                uid = str(uuid.uuid4())
                psql(f"INSERT INTO auth.users(id, email) VALUES ('{uid}', '{body['email']}')")
                USERS[body['email']] = uid; PWD[uid] = body['password']
                return self._send(200, {'id': uid, 'email': body['email']})
            uid = self.path.rsplit('/', 1)[-1]
            if method == 'PUT':
                if 'email' in body:
                    old = [e for e, u in USERS.items() if u == uid][0]
                    del USERS[old]; USERS[body['email']] = uid
                    psql(f"UPDATE auth.users SET email = '{body['email']}' WHERE id = '{uid}'")
                if 'password' in body:
                    PWD[uid] = body['password']
                return self._send(200, {'id': uid})
            if method == 'DELETE':
                psql(f"DELETE FROM auth.users WHERE id = '{uid}'")
                for e, u in list(USERS.items()):
                    if u == uid: del USERS[e]
                return self._send(200, {})

    def do_GET(self): self._rest('GET')
    def do_PATCH(self): self._rest('PATCH')
    def do_PUT(self): self._admin('PUT') if self.path.startswith('/auth/v1/admin/') else self._send(404)
    def do_DELETE(self): self._admin('DELETE') if self.path.startswith('/auth/v1/admin/') else self._rest('DELETE')

    def do_POST(self):
        if self.path.startswith('/auth/v1/admin/users'):
            return self._admin('POST')
        if self.path.startswith('/auth/v1/token'):
            body = json.loads(self._body())
            if 'refresh_token' in self.path:
                return self._send(200, session_for(body['refresh_token'][3:]))
            uid = USERS.get(body.get('email'))
            if not uid or PWD.get(uid) != body.get('password'):
                return self._send(400, {'error': 'invalid_grant'})
            return self._send(200, session_for(uid))
        if self.path.startswith('/auth/v1/logout'):
            self._body(); return self._send(204)
        self._rest('POST')


srv = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ['SUPABASE_URL'] = f'http://127.0.0.1:{srv.server_port}'
os.environ['SUPABASE_ANON_KEY'] = jwt({'role': 'anon'})
os.environ['SUPABASE_SERVICE_ROLE_KEY'] = SERVICE
os.environ.pop('DEMO_MODE', None)

from src import db, usuarios as svc  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

RESULTS = []


def check(name, cond, detail=''):
    RESULTS.append((name, bool(cond)))
    print(('  OK   ' if cond else '  FALLA') + f' {name}' + (f' — {detail}' if detail and not cond else ''))


def raises(fn, texto):
    try:
        fn()
    except (svc.UsuarioError, db.SupabaseError) as e:
        return texto.lower() in str(e).lower(), str(e)
    return False, 'no lanzó error'


def token_de(rut, pwd=PASSWORD):
    correo = db.rpc_service('correo_por_rut', {'p_rut': rut})
    if not correo:
        return None
    try:
        return db.sign_in(correo, pwd)['access_token']
    except db.SupabaseError:
        return None


G = '00000000-0000-0000-0000-00000000000a'
tg = token_de('12345678-5')
ta = token_de('11111111-1')

print('\n== Crear')
nuevo = svc.crear(tg, G, '15.555.555-6', '  María   López ', 'Maria.Lopez@Test.cl', 'Funcionario', 'Inicial123')
check('crea usuario (RUT y correo normalizados)', nuevo['rut'] == '15555555-6' and nuevo['correo'] == 'maria.lopez@test.cl'
      and nuevo['nombre'] == 'María López' and nuevo['creado_por'] == G, nuevo)
check('la nueva cuenta puede iniciar sesión', token_de('15555555-6', 'Inicial123') is not None)
check('RUT repetido', *raises(lambda: svc.crear(tg, G, '15555555-6', 'Otra Persona', 'otra@test.cl', 'Funcionario', 'Inicial123'), 'Ya existe un usuario con el RUT'))
check('correo repetido', *raises(lambda: svc.crear(tg, G, '16666666-K', 'Otra Persona', 'maria.lopez@test.cl', 'Funcionario', 'Inicial123'), 'Ya existe un usuario con el correo'))
check('RUT inválido', *raises(lambda: svc.crear(tg, G, '16666666-1', 'Otra Persona', 'otra@test.cl', 'Funcionario', 'Inicial123'), 'RUT no es válido'))
check('contraseña corta', *raises(lambda: svc.crear(tg, G, '16666666-K', 'Otra Persona', 'otra@test.cl', 'Funcionario', 'corta'), 'al menos 8'))
check('correo inválido', *raises(lambda: svc.crear(tg, G, '16666666-K', 'Otra Persona', 'otra-test.cl', 'Funcionario', 'Inicial123'), 'correo no es válido'))
check('Administrador no puede crear', *raises(lambda: svc.crear(ta, G, '16666666-K', 'Otra Persona', 'otra@test.cl', 'Funcionario', 'Inicial123'), 'Solo un Gerente'))
check('...y no quedó la cuenta', psql("SELECT count(*) FROM auth.users WHERE email='otra@test.cl'") == '0')

orig = db.insert_service
db.insert_service = lambda *a, **k: (_ for _ in ()).throw(db.SupabaseError('falla simulada'))
ok, _ = raises(lambda: svc.crear(tg, G, '16666666-K', 'Otra Persona', 'huerfana@test.cl', 'Funcionario', 'Inicial123'), 'falla simulada')
db.insert_service = orig
check('si falla usuarios, se borra la cuenta de Auth (sin huérfanas)', ok and
      psql("SELECT count(*) FROM auth.users WHERE email='huerfana@test.cl'") == '0')

print('\n== Editar')
uid = nuevo['id']
r = svc.editar(tg, uid, 'María López Soto', 'Administrador', True)
check('cambia nombre y rol', r['rol'] == 'Administrador' and r['nombre'] == 'María López Soto')
check('Administrador no puede editar usuarios (RLS)', *raises(lambda: svc.editar(ta, uid, 'X Y Z', 'Gerente', True), 'ninguna fila'))
svc.editar(tg, uid, 'María López Soto', 'Administrador', False)
check('desactivada: ya no puede iniciar sesión', token_de('15555555-6', 'Inicial123') is None)
t_vieja = db.sign_in('maria.lopez@test.cl', 'Inicial123')['access_token']
check('desactivada: un token vigente ya no lee datos (RLS)', db.select(t_vieja, 'ventas', ['id_venta']).empty)
svc.editar(tg, uid, 'María López Soto', 'Administrador', True)
check('reactivada: vuelve a entrar', token_de('15555555-6', 'Inicial123') is not None)
check('único Gerente no puede dejar de serlo', *raises(lambda: svc.editar(tg, G, 'Gerente', 'Funcionario', True), 'al menos un Gerente'))
check('único Gerente no puede desactivarse', *raises(lambda: svc.editar(tg, G, 'Gerente', 'Gerente', False), 'al menos un Gerente'))
check('el correo no se cambia por la vía normal (trigger)',
      *raises(lambda: db.update(tg, 'usuarios', {'id': f'eq.{uid}'}, {'correo': 'hack@test.cl'}), 'solo se cambia'))

print('\n== Correo y contraseña')
svc.cambiar_correo(tg, uid, 'maria.lopez@test.cl', 'MLopez@test.cl')
check('correo cambiado en usuarios y Auth', psql(f"SELECT correo FROM usuarios WHERE id='{uid}'") == 'mlopez@test.cl'
      and psql(f"SELECT email FROM auth.users WHERE id='{uid}'") == 'mlopez@test.cl')
check('entra con su RUT tras el cambio de correo', token_de('15555555-6', 'Inicial123') is not None)
check('correo ya usado por otro', *raises(lambda: svc.cambiar_correo(tg, uid, 'mlopez@test.cl', 'func@test.cl'), 'Ya existe'))
svc.restablecer_password(tg, uid, 'NuevaClave99')
check('contraseña restablecida: la nueva sirve', token_de('15555555-6', 'NuevaClave99') is not None)
check('...y la anterior no', token_de('15555555-6', 'Inicial123') is None)
check('Administrador no puede restablecer', *raises(lambda: svc.restablecer_password(ta, G, 'Hackeo1234'), 'Solo un Gerente'))
p = svc.generar_password()
check('contraseña generada: 12 caracteres, letras y números', len(p) == 12 and any(c.isdigit() for c in p) and any(c.isalpha() for c in p))

print('== Eliminar')
sin = svc.crear(tg, G, '16666666-K', 'Cuenta Errónea', 'error@test.cl', 'Funcionario', 'Inicial123')
check('cuenta nueva no tiene historial', not any(svc.historial(tg, sin['id']).values()), svc.historial(tg, sin['id']))
check('Administrador no puede eliminar', *raises(lambda: svc.eliminar(ta, '00000000-0000-0000-0000-00000000000b', sin['id']), 'Solo un Gerente'))
svc.eliminar(tg, G, sin['id'])
check('cuenta sin historial eliminada (usuarios y Auth)', psql(f"SELECT count(*) FROM usuarios WHERE id='{sin['id']}'") == '0'
      and psql(f"SELECT count(*) FROM auth.users WHERE id='{sin['id']}'") == '0')
check('no puede eliminarse a sí mismo', *raises(lambda: svc.eliminar(tg, G, G), 'propia cuenta'))
check('con historial (creó cuentas) → no se elimina', *raises(lambda: svc.eliminar(tg, uid, G), 'tiene historial'))
check('...el Gerente sigue existiendo', psql(f"SELECT count(*) FROM usuarios WHERE id='{G}'") == '1')
psql("INSERT INTO auditoria_cambios(tabla, registro, operacion, cambios, usuario_id) VALUES ('compras', '1', 'UPDATE', '{}', '00000000-0000-0000-0000-00000000000b')")
h = svc.historial(tg, '00000000-0000-0000-0000-00000000000b')
check('historial detecta cargas/auditoría del Administrador', any(h.values()), h)

print('\n== Pantalla (AppTest)')


def app():
    return AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=90)


def login(at, rut, pwd=PASSWORD):
    at.text_input[0].input(rut); at.text_input[1].input(pwd); at.button[0].click().run(); return at


def textos(at):
    return ' | '.join(str(x.value) for x in list(at.markdown) + list(at.error) + list(at.info) + list(at.success)
                      + list(at.warning) + list(at.caption) + list(at.code))


at = app(); at.run(); login(at, '12345678-5')
at.session_state['nav_page'] = 'Usuarios'; at.run()
check('página carga sin errores', not at.exception, at.exception)
check('tabla con los usuarios', len(at.dataframe) >= 1 and len(at.dataframe[0].value) == 4, len(at.dataframe[0].value) if at.dataframe else '-')
check('pestañas Usuarios / Crear / Editar', [t.label for t in at.tabs] == ['Usuarios', 'Crear usuario', 'Editar usuario'])
at.session_state['tabs_usuarios'] = 'Crear usuario'; at.run()  # solo se dibuja la pestaña abierta
ti = {}
for t in at.text_input:
    ti.setdefault(t.label, t)
ti['RUT'].input('17.777.777-3'); ti['Nombre completo'].input('Pedro Rojas'); ti['Correo'].input('pedro@test.cl')
[b for b in at.button if b.label == 'Crear usuario'][0].click().run()
check('crear desde la pantalla, contraseña generada visible una vez',
      not at.exception and 'creado como Funcionario' in textos(at) and len(at.code) == 1, at.exception or textos(at)[-300:])
pwd_generada = at.code[0].value if at.code else ''
check('el nuevo usuario entra con la contraseña generada', token_de('17777777-3', pwd_generada) is not None)
at.session_state['nav_page'] = 'Ventas'; at.run(); at.session_state['nav_page'] = 'Usuarios'; at.run()
check('la contraseña ya no se vuelve a mostrar', len(at.code) == 0)
at.session_state['tabs_usuarios'] = 'Editar usuario'; at.run()  # solo se dibuja la pestaña abierta
sel = [s for s in at.selectbox if s.label == 'Usuario'][0]
sel.select([o for o in sel.options if '12345678-5' in o][0]).run()
sb = [s for s in at.selectbox if s.label == 'Rol']
check('editándose a sí mismo: rol y estado bloqueados', sb and sb[-1].disabled and
      [c for c in at.checkbox if c.label == 'Cuenta activa'][0].disabled)
sel = [s for s in at.selectbox if s.label == 'Usuario'][0]
sel.select([o for o in sel.options if '17777777-3' in o][0]).run()
[s for s in at.selectbox if s.label == 'Rol'][-1].select('Administrador')
[c for c in at.checkbox if c.label == 'Cuenta activa'][0].uncheck()
[b for b in at.button if b.label == 'Guardar cambios'][0].click().run()
check('editar otro usuario desde la pantalla', 'Cambios guardados' in textos(at) and
      psql("SELECT rol || ',' || activo FROM usuarios WHERE rut='17777777-3'") == 'Administrador,false', textos(at)[-200:])
at.run()
sel = [s for s in at.selectbox if s.label == 'Usuario'][0]
sel.select([o for o in sel.options if '17777777-3' in o][0]).run()
check('cuenta sin historial: botón Eliminar bloqueado hasta confirmar',
      [b for b in at.button if b.label == 'Eliminar cuenta'][0].disabled)
[c for c in at.checkbox if c.label.startswith('Confirmo que quiero eliminar')][0].check().run()
[b for b in at.button if b.label == 'Eliminar cuenta'][0].click().run()
check('eliminar desde la pantalla', not at.exception and 'eliminada' in textos(at) and
      psql("SELECT count(*) FROM usuarios WHERE rut='17777777-3'") == '0', at.exception or textos(at)[-200:])
sel = [s for s in at.selectbox if s.label == 'Usuario'][0]
sel.select([o for o in sel.options if '12345678-5' in o][0]).run()
check('propia cuenta: sin botón Eliminar', not [b for b in at.button if b.label == 'Eliminar cuenta']
      and 'No puedes eliminar tu propia cuenta' in textos(at))
sel = [s for s in at.selectbox if s.label == 'Usuario'][0]
sel.select([o for o in sel.options if '11111111-1' in o][0]).run()
check('cuenta con historial: explica y no ofrece Eliminar', not [b for b in at.button if b.label == 'Eliminar cuenta']
      and 'tiene historial' in textos(at), textos(at)[-250:])

at = app(); at.run(); login(at, '11111111-1')
at.session_state['nav_page'] = 'Usuarios'; at.run()
check('Administrador no accede a la página', 'No tienes permisos' in textos(at) or at.session_state['nav_page'] != 'Usuarios')



fallas = [n for n, ok in RESULTS if not ok]
print(f'\nRESULTADO: {len(RESULTS) - len(fallas)}/{len(RESULTS)} OK' + (f' — fallas: {fallas}' if fallas else ''))
srv.shutdown()
