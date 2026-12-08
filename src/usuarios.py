"""Gestión de usuarios (solo Gerente).

- Lectura y cambios de nombre/rol/estado: con la sesión del Gerente, así RLS y
  el trigger de la base (debe quedar al menos un Gerente activo) se aplican.
- Crear cuentas, cambiar correo y restablecer contraseña: requieren la service
  role key, y solo se ejecutan después de confirmar en la base que quien lo
  pide es un Gerente activo (es_gerente()).
- Eliminar: solo cuentas sin historial (no crearon cuentas, no hicieron cargas
  y no tienen cambios en la auditoría), p. ej. creadas por error. Las demás se
  desactivan: un usuario inactivo no puede iniciar sesión ni leer datos (RLS).
"""
from __future__ import annotations

import re
import secrets
import string

import pandas as pd

from src import db
from src.auth import ROLES, normalizar_rut, rut_valido

COLUMNAS = ['id', 'rut', 'nombre', 'correo', 'rol', 'activo', 'creado_en']
MIN_PASSWORD = 8
_CORREO = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class UsuarioError(ValueError):
    pass


def generar_password(largo: int = 12) -> str:
    """Contraseña inicial legible: letras y números sin caracteres confusos (0/O, 1/l/I)."""
    alfabeto = ''.join(c for c in string.ascii_letters + string.digits if c not in '0O1lI')
    while True:
        p = ''.join(secrets.choice(alfabeto) for _ in range(largo))
        if any(c.isdigit() for c in p) and any(c.isalpha() for c in p):
            return p


def listar(token: str) -> pd.DataFrame:
    return db.select(token, 'usuarios', COLUMNAS, order='rol,nombre')


def _exigir_gerente(token: str) -> None:
    if db.rpc(token, 'es_gerente', {}) is not True:
        raise UsuarioError('Solo un Gerente activo puede realizar esta acción.')


def _validar(rut: str, nombre: str, correo: str, rol: str) -> tuple[str, str, str]:
    rut = normalizar_rut(rut)
    if not rut_valido(rut):
        raise UsuarioError('El RUT no es válido (revisa el dígito verificador).')
    nombre = ' '.join((nombre or '').split())
    if len(nombre) < 3:
        raise UsuarioError('Ingresa el nombre completo.')
    if len(nombre) > 100:
        raise UsuarioError('El nombre es demasiado largo (máximo 100 caracteres).')
    correo = (correo or '').strip().lower()
    if not _CORREO.match(correo) or len(correo) > 150:
        raise UsuarioError('El correo no es válido.')
    if rol not in ROLES:
        raise UsuarioError('Rol no válido.')
    return rut, nombre, correo


def _validar_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise UsuarioError(f'La contraseña debe tener al menos {MIN_PASSWORD} caracteres.')


def crear(token: str, gerente_id: str, rut: str, nombre: str, correo: str, rol: str,
          password: str) -> dict:
    rut, nombre, correo = _validar(rut, nombre, correo, rol)
    _validar_password(password)
    _exigir_gerente(token)

    actuales = listar(token)
    if (actuales.rut == rut).any():
        raise UsuarioError(f'Ya existe un usuario con el RUT {rut}.')
    if (actuales.correo.str.lower() == correo).any():
        raise UsuarioError(f'Ya existe un usuario con el correo {correo}.')

    try:
        user_id = db.admin_create_user(correo, password)
    except db.SupabaseError as e:
        if 'already' in str(e).lower() or 'registered' in str(e).lower() or 'exists' in str(e).lower():
            raise UsuarioError(f'El correo {correo} ya tiene una cuenta en Supabase Auth.') from e
        raise
    try:
        return db.insert_service('usuarios', {'id': user_id, 'rut': rut, 'nombre': nombre,
                                              'correo': correo, 'rol': rol, 'activo': True,
                                              'creado_por': gerente_id})
    except db.SupabaseError:
        db.admin_delete_user(user_id)  # no dejar cuentas huérfanas
        raise


def editar(token: str, user_id: str, nombre: str, rol: str, activo: bool) -> dict:
    """Nombre, rol y estado: con la sesión del Gerente (RLS + trigger de último Gerente)."""
    nombre = ' '.join((nombre or '').split())
    if len(nombre) < 3:
        raise UsuarioError('Ingresa el nombre completo.')
    if rol not in ROLES:
        raise UsuarioError('Rol no válido.')
    try:
        return db.update(token, 'usuarios', {'id': f'eq.{user_id}'},
                         {'nombre': nombre, 'rol': rol, 'activo': bool(activo)})[0]
    except db.SupabaseError as e:
        if 'al menos un Gerente' in str(e):
            raise UsuarioError('Debe quedar al menos un Gerente activo.') from e
        raise


def cambiar_correo(token: str, user_id: str, correo_actual: str, correo_nuevo: str) -> None:
    correo_nuevo = (correo_nuevo or '').strip().lower()
    if not _CORREO.match(correo_nuevo) or len(correo_nuevo) > 150:
        raise UsuarioError('El correo no es válido.')
    if correo_nuevo == (correo_actual or '').lower():
        return
    _exigir_gerente(token)
    if (listar(token).correo.str.lower() == correo_nuevo).any():
        raise UsuarioError(f'Ya existe un usuario con el correo {correo_nuevo}.')
    db.admin_update_user(user_id, {'email': correo_nuevo})
    try:
        db.update_service('usuarios', {'id': f'eq.{user_id}'}, {'correo': correo_nuevo})
    except db.SupabaseError:
        db.admin_update_user(user_id, {'email': correo_actual})  # deshacer en Auth
        raise


def restablecer_password(token: str, user_id: str, password: str) -> None:
    _validar_password(password)
    _exigir_gerente(token)
    db.admin_update_user(user_id, {'password': password})


def historial(token: str, user_id: str) -> dict[str, bool]:
    """Qué dejó registrado la cuenta (basta con saber si hay al menos un registro)."""
    def hay(tabla, col_id, col_usuario):
        return not db.select(token, tabla, [col_id], filters={col_usuario: f'eq.{user_id}'}, limit=1).empty
    return {
        'cuentas creadas': hay('usuarios', 'id', 'creado_por'),
        'cargas de planillas': hay('cargas', 'id_carga', 'creado_por'),
        'cambios en la auditoría': hay('auditoria_cambios', 'id_auditoria', 'usuario_id'),
    }


def eliminar(token: str, gerente_id: str, user_id: str) -> None:
    if user_id == gerente_id:
        raise UsuarioError('No puedes eliminar tu propia cuenta.')
    _exigir_gerente(token)
    tiene = [k for k, v in historial(token, user_id).items() if v]
    if tiene:
        raise UsuarioError('Esta cuenta tiene historial (' + ', '.join(tiene) +
                           '). Desactívala en lugar de eliminarla.')
    try:
        db.admin_delete_user(user_id)  # borra en Auth; la fila de usuarios cae en cascada
    except db.SupabaseError as e:
        raise UsuarioError('No se pudo eliminar la cuenta: tiene registros asociados. '
                           'Desactívala en su lugar.') from e
