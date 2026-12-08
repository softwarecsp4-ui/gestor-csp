"""Acceso a Supabase (PostgREST + Auth) vía HTTP.

Sin estado compartido: cada llamada recibe el token de la sesión del usuario
(guardado en st.session_state), así una sesión nunca usa el token de otra.
- Lecturas y escrituras de datos: anon key + JWT del usuario → aplica RLS.
- service_role: solo para operaciones de servidor explícitas (login por RUT).
"""
from __future__ import annotations

import threading
import time
from http.cookiejar import DefaultCookiePolicy

import pandas as pd
import requests

from src import config

TIMEOUT = 30
PAGE = 1000


# ---------------------------------------------------------------- HTTP
# Una conexión reutilizable por hilo (keep-alive): evita repetir la negociación TLS
# con Supabase en cada consulta. No guarda cookies ni encabezados entre llamadas:
# cada llamada sigue enviando su propio token, así una sesión nunca usa el de otra.
_hilo = threading.local()


def _http() -> requests.Session:
    sesion = getattr(_hilo, 'sesion', None)
    if sesion is None:
        sesion = requests.Session()
        sesion.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        _hilo.sesion = sesion
    return sesion


def _req(metodo: str, url: str, **kw) -> requests.Response:
    t0 = time.perf_counter()
    try:
        return _http().request(metodo, url, **kw)
    finally:
        m = getattr(_hilo, 'medicion', None)
        if m is not None:
            m[0] += 1
            m[1] += time.perf_counter() - t0


def medicion_iniciar() -> None:
    """Empieza a contar las consultas de esta ejecución de la página (n.º y segundos)."""
    _hilo.medicion = [0, 0.0]


def medicion_resultado() -> tuple[int, float]:
    m = getattr(_hilo, 'medicion', None) or [0, 0.0]
    return m[0], m[1]


class SupabaseError(RuntimeError):
    """codigo: código de PostgreSQL si lo hay (23505 duplicado, 23503 en uso / no existe,
    23514 regla de la tabla, 42501 sin permiso)."""
    def __init__(self, mensaje: str, codigo: str | None = None):
        super().__init__(mensaje)
        self.codigo = codigo


def _cfg() -> config.SupabaseConfig:
    cfg = config.supabase()
    if cfg is None:
        raise SupabaseError('Supabase no está configurado (falta SUPABASE_URL o SUPABASE_ANON_KEY).')
    return cfg


def _error(r: requests.Response, contexto: str) -> SupabaseError:
    codigo = None
    try:
        detalle = r.json()
        msg = detalle.get('message') or detalle.get('msg') or detalle.get('error_description') or str(detalle)
        codigo = detalle.get('code') if isinstance(detalle, dict) else None
    except ValueError:
        msg = r.text[:200]
    return SupabaseError(f'{contexto} (HTTP {r.status_code}): {msg}', codigo)


# ---------------------------------------------------------------- Auth
def sign_in(email: str, password: str) -> dict:
    """Devuelve la sesión de Supabase Auth: access_token, refresh_token, expires_at, user."""
    cfg = _cfg()
    r = _req('POST', f'{cfg.url}/auth/v1/token', params={'grant_type': 'password'},
                      headers={'apikey': cfg.anon_key},
                      json={'email': email, 'password': password}, timeout=TIMEOUT)
    if r.status_code in (400, 401):
        raise SupabaseError('credenciales')
    if not r.ok:
        raise _error(r, 'Error de autenticación')
    return _with_expiry(r.json())


def refresh(refresh_token: str) -> dict:
    cfg = _cfg()
    r = _req('POST', f'{cfg.url}/auth/v1/token', params={'grant_type': 'refresh_token'},
                      headers={'apikey': cfg.anon_key},
                      json={'refresh_token': refresh_token}, timeout=TIMEOUT)
    if not r.ok:
        raise _error(r, 'La sesión expiró')
    return _with_expiry(r.json())


def sign_out(access_token: str) -> None:
    cfg = _cfg()
    try:
        _req('POST', f'{cfg.url}/auth/v1/logout',
                      headers={'apikey': cfg.anon_key, 'Authorization': f'Bearer {access_token}'},
                      timeout=10)
    except requests.RequestException:
        pass


def _with_expiry(session: dict) -> dict:
    if 'expires_at' not in session:
        session['expires_at'] = int(time.time()) + int(session.get('expires_in', 3600))
    return session


# ---------------------------------------------------------------- PostgREST
def _headers(token: str, extra: dict | None = None) -> dict:
    cfg = _cfg()
    h = {'apikey': cfg.anon_key, 'Authorization': f'Bearer {token}'}
    if extra:
        h.update(extra)
    return h


def rpc_service(function: str, params: dict):
    """Llama una función SQL con la service role key (solo servidor)."""
    cfg = _cfg()
    if not cfg.service_role_key:
        raise SupabaseError('Falta SUPABASE_SERVICE_ROLE_KEY en la configuración.')
    key = cfg.service_role_key
    r = _req('POST', f'{cfg.url}/rest/v1/rpc/{function}', json=params, timeout=TIMEOUT,
                      headers={'apikey': key, 'Authorization': f'Bearer {key}'})
    if not r.ok:
        raise _error(r, f'Error en {function}')
    return r.json()


def rpc(token: str, function: str, params: dict):
    """Llama una función SQL con la sesión del usuario (aplica sus permisos)."""
    cfg = _cfg()
    r = _req('POST', f'{cfg.url}/rest/v1/rpc/{function}', json=params, timeout=TIMEOUT,
                      headers=_headers(token))
    if not r.ok:
        raise _error(r, f'Error en {function}')
    return r.json() if r.content else None


def select(token: str, table: str, columns: list[str], order: str | None = None,
           filters: dict[str, str] | None = None, limit: int | None = None) -> pd.DataFrame:
    """Lee una tabla o vista completa (paginando) con la sesión del usuario.

    filters usa la sintaxis de PostgREST, ej. {'cancelada': 'eq.false'}.
    """
    cfg = _cfg()
    params = {'select': ','.join(columns)}
    if order:
        params['order'] = order
    params.update(filters or {})
    rows: list[dict] = []
    start = 0
    while True:
        fin = start + (limit if limit is not None else PAGE) - 1
        r = _req('GET', f'{cfg.url}/rest/v1/{table}', params=params, timeout=TIMEOUT,
                         headers=_headers(token, {'Range-Unit': 'items', 'Range': f'{start}-{fin}'}))
        if not r.ok:
            raise _error(r, f'No se pudo leer {table}')
        batch = r.json()
        rows.extend(batch)
        if limit is not None:
            rows = rows[:limit]
            break
        if len(batch) < PAGE:
            break
        start += PAGE
    return pd.DataFrame(rows, columns=columns)


def update(token: str, table: str, filters: dict[str, str], data: dict) -> list[dict]:
    """PATCH con la sesión del usuario (RLS y triggers deciden si se permite)."""
    cfg = _cfg()
    r = _req('PATCH', f'{cfg.url}/rest/v1/{table}', params=filters, json=data, timeout=TIMEOUT,
                       headers=_headers(token, {'Prefer': 'return=representation'}))
    if not r.ok:
        raise _error(r, f'No se pudo actualizar {table}')
    filas = r.json()
    if not filas:
        raise SupabaseError(f'No se actualizó ninguna fila de {table} (sin permiso o no existe).')
    return filas


def insert(token: str, table: str, rows: dict | list[dict]) -> list[dict]:
    """POST con la sesión del usuario; devuelve las filas creadas (con sus valores por defecto)."""
    cfg = _cfg()
    r = _req('POST', f'{cfg.url}/rest/v1/{table}', json=rows, timeout=TIMEOUT,
                      headers=_headers(token, {'Prefer': 'return=representation'}))
    if not r.ok:
        raise _error(r, f'No se pudo guardar en {table}')
    return r.json()


def delete(token: str, table: str, filters: dict[str, str]) -> list[dict]:
    """DELETE con la sesión del usuario; falla si no se borró nada (sin permiso o no existe)."""
    if not filters:
        raise ValueError('delete() exige filtros')
    cfg = _cfg()
    r = _req('DELETE', f'{cfg.url}/rest/v1/{table}', params=filters, timeout=TIMEOUT,
                        headers=_headers(token, {'Prefer': 'return=representation'}))
    if not r.ok:
        raise _error(r, f'No se pudo eliminar de {table}')
    filas = r.json()
    if not filas:
        raise SupabaseError(f'No se eliminó ninguna fila de {table} (sin permiso o no existe).', '42501')
    return filas


# ---------------------------------------------------------------- Solo servidor (service role)
# Úsalas únicamente después de verificar que quien lo pide es Gerente activo.
def _service_headers(extra: dict | None = None) -> tuple[str, dict]:
    cfg = _cfg()
    if not cfg.service_role_key:
        raise SupabaseError('Falta SUPABASE_SERVICE_ROLE_KEY en la configuración.')
    key = cfg.service_role_key
    h = {'apikey': key, 'Authorization': f'Bearer {key}'}
    if extra:
        h.update(extra)
    return cfg.url, h


def insert_service(table: str, row: dict) -> dict:
    url, h = _service_headers({'Prefer': 'return=representation'})
    r = _req('POST', f'{url}/rest/v1/{table}', json=row, headers=h, timeout=TIMEOUT)
    if not r.ok:
        raise _error(r, f'No se pudo guardar en {table}')
    return r.json()[0]


def update_service(table: str, filters: dict[str, str], data: dict) -> None:
    url, h = _service_headers({'Prefer': 'return=minimal'})
    r = _req('PATCH', f'{url}/rest/v1/{table}', params=filters, json=data, headers=h, timeout=TIMEOUT)
    if not r.ok:
        raise _error(r, f'No se pudo actualizar {table}')


def admin_create_user(email: str, password: str) -> str:
    """Crea la cuenta en Supabase Auth con el correo ya confirmado (no envía correos). Devuelve el id."""
    url, h = _service_headers()
    r = _req('POST', f'{url}/auth/v1/admin/users', headers=h, timeout=TIMEOUT,
                      json={'email': email, 'password': password, 'email_confirm': True})
    if not r.ok:
        raise _error(r, 'No se pudo crear la cuenta')
    return r.json()['id']


def admin_update_user(user_id: str, data: dict) -> None:
    """data: {'email': ...} y/o {'password': ...}."""
    url, h = _service_headers()
    if 'email' in data:
        data = {**data, 'email_confirm': True}
    r = _req('PUT', f'{url}/auth/v1/admin/users/{user_id}', json=data, headers=h, timeout=TIMEOUT)
    if not r.ok:
        raise _error(r, 'No se pudo actualizar la cuenta')


def admin_delete_user(user_id: str) -> None:
    url, h = _service_headers()
    r = _req('DELETE', f'{url}/auth/v1/admin/users/{user_id}', headers=h, timeout=TIMEOUT)
    if not r.ok:
        raise _error(r, 'No se pudo eliminar la cuenta')
