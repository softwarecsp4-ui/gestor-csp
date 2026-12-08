"""Autenticación: RUT + contraseña contra Supabase Auth.

Flujo de login:
  1. Se normaliza y valida el RUT (dígito verificador, módulo 11).
  2. En el servidor, con la service role key, correo_por_rut() devuelve el
     correo de la cuenta (solo usuarios activos).
  3. Supabase Auth valida correo + contraseña y entrega la sesión (JWT).
  4. Con ese JWT se lee el perfil en `usuarios` (RLS: cada uno ve el suyo).

La sesión vive en st.session_state (una por navegador) y se renueva sola antes de
expirar. Para que sobreviva a recargar la página, el token de renovación se guarda en
una cookie del navegador por 12 horas (src/movil.py); "Cerrar sesión" la borra. No hay registro público: las cuentas las crea el Gerente.
"""
from __future__ import annotations

import re
import time

import streamlit as st

from src import config, db

ROLES = ('Gerente', 'Administrador', 'Funcionario')
_MSG_CREDENCIALES = 'RUT o contraseña incorrectos.'
_MSG_DESACTIVADA = 'Tu cuenta está desactivada. Contacta al Gerente.'


# ---------------------------------------------------------------- RUT
def normalizar_rut(rut: str) -> str:
    """'12.345.678-k' → '12345678-K'. Si viene sin guion, el último carácter es el DV."""
    limpio = re.sub(r'[^0-9kK]', '', rut or '').upper()
    if len(limpio) < 2:
        return limpio
    return f'{limpio[:-1]}-{limpio[-1]}'


def rut_valido(rut: str) -> bool:
    m = re.fullmatch(r'(\d{7,8})-([\dK])', rut or '')
    if not m:
        return False
    cuerpo, dv = m.groups()
    suma, factor = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    resto = 11 - suma % 11
    esperado = {11: '0', 10: 'K'}.get(resto, str(resto))
    return dv == esperado


# ---------------------------------------------------------------- Estado
def is_supabase_configured() -> bool:
    return config.supabase() is not None


def is_authenticated() -> bool:
    return st.session_state.get('auth_user') is not None


def get_current_user() -> dict:
    user = {'rut': '-', 'nombre': 'Usuario', 'correo': '-', 'rol': 'Funcionario'}
    user.update(st.session_state.get('auth_user') or {})
    return user


def get_access_token() -> str | None:
    """JWT vigente del usuario; lo renueva si vence en menos de 2 minutos."""
    session = st.session_state.get('auth_session')
    if not session:
        return None
    if session.get('expires_at', 0) - time.time() < 120:
        try:
            session = db.refresh(session['refresh_token'])
            st.session_state.auth_session = session
        except db.SupabaseError:
            _clear_session()
            st.warning('Tu sesión expiró. Vuelve a iniciar sesión.')
            st.stop()
    return session['access_token']


def _clear_session() -> None:
    for key in ('auth_user', 'auth_session'):
        st.session_state.pop(key, None)


# ---------------------------------------------------------------- Login / logout
def aviso_login(mensaje: str) -> None:
    """Error de acceso como aviso flotante: se cierra solo (o con la ×) y no queda
    fijo bajo el formulario mientras la persona vuelve a escribir."""
    st.toast(mensaje, icon=':material/error:', duration='long')


def _cuenta_por_rut(rut: str) -> dict | None:
    """{'correo', 'activo'} de la cuenta, o None si el RUT no existe.
    Si la base aún no tiene cuenta_por_rut (esquema anterior), usa correo_por_rut,
    que solo devuelve cuentas activas."""
    try:
        filas = db.rpc_service('cuenta_por_rut', {'p_rut': rut})
        return filas[0] if filas else None
    except db.SupabaseError as e:
        if 'HTTP 404' not in str(e):
            raise
    correo = db.rpc_service('correo_por_rut', {'p_rut': rut})
    return {'correo': correo, 'activo': True} if correo else None


def login_user(rut_ingresado: str, password: str) -> bool:
    rut = normalizar_rut(rut_ingresado)
    if not rut_valido(rut):
        aviso_login('El RUT no es válido. Revisa el número y el dígito verificador.')
        return False

    if not is_supabase_configured():
        st.error('La app no tiene configurado Supabase. Revisa .streamlit/secrets.toml.')
        return False

    try:
        cuenta = _cuenta_por_rut(rut)
        if not cuenta:
            aviso_login(_MSG_CREDENCIALES)
            return False
        session = db.sign_in(cuenta['correo'], password)
    except db.SupabaseError as e:
        aviso_login(_MSG_CREDENCIALES if str(e) == 'credenciales' else f'No se pudo iniciar sesión: {e}')
        return False

    # Contraseña correcta: recién aquí se puede decir que la cuenta está desactivada.
    if not cuenta['activo']:
        db.sign_out(session['access_token'])
        aviso_login(_MSG_DESACTIVADA)
        return False
    try:
        perfil = db.select(session['access_token'], 'usuarios',
                           ['id', 'rut', 'nombre', 'correo', 'rol', 'activo'],
                           filters={'id': f"eq.{session['user']['id']}"})
    except db.SupabaseError as e:
        aviso_login(f'No se pudo iniciar sesión: {e}')
        return False
    if perfil.empty or not bool(perfil.iloc[0]['activo']):
        db.sign_out(session['access_token'])
        aviso_login(_MSG_DESACTIVADA)
        return False

    fila = perfil.iloc[0]
    st.session_state.auth_session = session
    st.session_state.auth_user = {'id': fila['id'], 'rut': fila['rut'], 'nombre': fila['nombre'],
                                  'correo': fila['correo'], 'rol': fila['rol']}
    st.rerun()
    return True


def restaurar_sesion() -> bool:
    """Al recargar la página: retoma la sesión guardada en la cookie del navegador (src/movil.py).
    El token llega por la cookie (st.context) o, si el servidor no la recibe (Streamlit Cloud),
    desde el navegador por un campo oculto de la pantalla de acceso. Cada token se prueba una
    sola vez; si ya no sirve, se borra la cookie."""
    from src import movil
    ss = st.session_state
    if is_authenticated() or ss.get('_sin_restaurar'):
        return False
    token = movil.token_guardado() or movil.token_puente()
    if not token or ss.get('_token_probado') == token or not is_supabase_configured():
        return False
    ss['_token_probado'] = token
    try:
        session = db.refresh(token)
        perfil = db.select(session['access_token'], 'usuarios', ['id', 'rut', 'nombre', 'correo', 'rol', 'activo'],
                           filters={'id': f"eq.{session['user']['id']}"})
    except (db.SupabaseError, KeyError, TypeError):
        ss['_cookie_borrar'] = True
        return False
    if perfil.empty or not bool(perfil.iloc[0]['activo']):
        db.sign_out(session['access_token'])
        ss['_cookie_borrar'] = True
        return False
    fila = perfil.iloc[0]
    ss.auth_session = session
    ss.auth_user = {'id': fila['id'], 'rut': fila['rut'], 'nombre': fila['nombre'],
                    'correo': fila['correo'], 'rol': fila['rol']}
    return True


def logout_user() -> None:
    session = st.session_state.get('auth_session')
    if session and is_supabase_configured():
        db.sign_out(session['access_token'])
    st.session_state.clear()
    # la cookie se borra en la pantalla de inicio y no se vuelve a usar en esta conexión
    st.session_state['_sin_restaurar'] = True
    st.session_state['_cookie_borrar'] = True
    st.rerun()


# ---------------------------------------------------------------- Guardias
def require_auth() -> None:
    if not is_authenticated():
        st.warning('Debes iniciar sesión para acceder a este módulo.')
        st.stop()


def require_role(allowed_roles: list[str]) -> None:
    require_auth()
    if get_current_user().get('rol') not in allowed_roles:
        st.error('No tienes permisos para acceder a este módulo.')
        st.stop()
