"""Gestión de usuarios: el Gerente crea las cuentas del personal, cambia roles,
las desactiva, restablece contraseñas y elimina cuentas sin historial.
No hay registro público."""
import pandas as pd
import streamlit as st

from src import db, usuarios as svc
from src.auth import ROLES, get_access_token, get_current_user, require_role
from src.ui import heading, section, subtitulo

_DESC_ROL = {
    'Gerente': 'Todo, incluida la gestión de usuarios.',
    'Administrador': 'Carga planillas y edita estados (pagos, recepciones).',
    'Funcionario': 'Solo consulta.',
}


def _aviso_pendiente():
    """Mensaje que sobrevive al st.rerun() (ej. la contraseña inicial, que se muestra una sola vez)."""
    aviso = st.session_state.pop('usuarios_aviso', None)
    if not aviso:
        return
    st.success(aviso['texto'])
    if aviso.get('password'):
        st.markdown('**Contraseña inicial** (cópiala ahora, no se volverá a mostrar):')
        st.code(aviso['password'], language=None)
        st.caption('Entrégasela a la persona en privado; podrá ingresar con su RUT y esta contraseña.')


def _ok(texto, password=None):
    st.session_state.usuarios_aviso = {'texto': texto, 'password': password}
    st.rerun()


def _error(e):
    if isinstance(e, svc.UsuarioError):
        st.error(str(e))
    else:
        st.error(f'No se pudo completar la acción. {e}')


def _tabla(df):
    vista = pd.DataFrame({
        'RUT': df.rut, 'Nombre': df.nombre, 'Correo': df.correo, 'Rol': df.rol,
        'Estado': df.activo.map(lambda a: 'Activo' if a else 'Inactivo'),
        'Creado': pd.to_datetime(df.creado_en, errors='coerce', utc=True)
                    .dt.tz_convert('America/Santiago').dt.strftime('%d-%m-%Y'),
    })
    st.dataframe(vista, hide_index=True, use_container_width=True)


def _crear(token, yo):
    with st.form('crear_usuario', clear_on_submit=False):
        c1, c2 = st.columns(2)
        rut = c1.text_input('RUT', placeholder='12.345.678-5')
        nombre = c2.text_input('Nombre completo')
        correo = c1.text_input('Correo', help='Identifica la cuenta en Supabase. No se envían correos.')
        rol = c2.selectbox('Rol', ROLES, index=2, help=' · '.join(f'{k}: {v}' for k, v in _DESC_ROL.items()))
        password = st.text_input('Contraseña inicial (opcional)', type='password',
                                 help=f'Mínimo {svc.MIN_PASSWORD} caracteres. Si la dejas vacía, se genera una.')
        enviar = st.form_submit_button('Crear usuario', type='primary')
    if enviar:
        generada = not password
        pwd = password or svc.generar_password()
        try:
            nuevo = svc.crear(token, yo['id'], rut, nombre, correo, rol, pwd)
        except (svc.UsuarioError, db.SupabaseError) as e:
            _error(e)
            return
        _ok(f"Usuario {nuevo['nombre']} ({nuevo['rut']}) creado como {nuevo['rol']}.",
            pwd if generada else None)


def _editar(token, yo, df):
    etiquetas = {f"{r.nombre} · {r.rut}" + ('' if r.activo else ' (inactivo)'): r.id for r in df.itertuples()}
    elegido = st.selectbox('Usuario', list(etiquetas), key='usuario_editar')
    u = df.loc[df.id == etiquetas[elegido]].iloc[0]
    es_yo = u.id == yo['id']

    with st.form(f'editar_{u.id}'):
        c1, c2 = st.columns(2)
        nombre = c1.text_input('Nombre completo', value=u.nombre)
        rol = c2.selectbox('Rol', ROLES, index=ROLES.index(u.rol), disabled=es_yo,
                           help='No puedes cambiar tu propio rol.' if es_yo else None)
        activo = st.checkbox('Cuenta activa', value=bool(u.activo), disabled=es_yo,
                             help='No puedes desactivar tu propia cuenta.' if es_yo else
                             'Una cuenta inactiva no puede iniciar sesión ni ver datos.')
        guardar = st.form_submit_button('Guardar cambios', type='primary')
    if guardar:
        try:
            svc.editar(token, u.id, nombre, u.rol if es_yo else rol, True if es_yo else activo)
        except (svc.UsuarioError, db.SupabaseError) as e:
            _error(e)
            return
        if es_yo:
            st.session_state.auth_user['nombre'] = ' '.join(nombre.split())
        _ok('Cambios guardados.')

    c1, c2 = st.columns(2)
    with c1, st.form(f'correo_{u.id}'):
        subtitulo('Cambiar correo')
        nuevo = st.text_input('Correo nuevo', value=u.correo)
        if st.form_submit_button('Cambiar correo'):
            try:
                svc.cambiar_correo(token, u.id, u.correo, nuevo)
            except (svc.UsuarioError, db.SupabaseError) as e:
                _error(e)
            else:
                if es_yo:
                    st.session_state.auth_user['correo'] = nuevo.strip().lower()
                _ok('Correo actualizado.')
    with c2, st.form(f'password_{u.id}'):
        subtitulo('Restablecer contraseña')
        pwd = st.text_input('Contraseña nueva (opcional)', type='password',
                            help='Si la dejas vacía, se genera una.')
        if st.form_submit_button('Restablecer contraseña'):
            generada = not pwd
            pwd = pwd or svc.generar_password()
            try:
                svc.restablecer_password(token, u.id, pwd)
            except (svc.UsuarioError, db.SupabaseError) as e:
                _error(e)
            else:
                _ok(f'Contraseña de {u.nombre} restablecida.', pwd if generada else None)

    _eliminar(token, yo, u, es_yo)


def _eliminar(token, yo, u, es_yo):
    subtitulo('Eliminar cuenta')
    if es_yo:
        st.caption('No puedes eliminar tu propia cuenta.')
        return
    try:
        tiene = [k for k, v in svc.historial(token, u.id).items() if v]
    except db.SupabaseError as e:
        st.error(f'No se pudo revisar el historial de la cuenta. {e}')
        return
    if tiene:
        st.caption(f"No se puede eliminar: tiene historial ({', '.join(tiene)}). "
                   'Desactívala desmarcando «Cuenta activa» para conservar el registro.')
        return
    st.caption('Esta cuenta no tiene historial. Eliminarla es permanente '
               '(si solo quieres bloquear el acceso, desactívala).')
    confirma = st.checkbox(f'Confirmo que quiero eliminar a {u.nombre} ({u.rut})', key=f'conf_elim_{u.id}')
    if st.button('Eliminar cuenta', key=f'elim_{u.id}', disabled=not confirma, icon=':material/delete:'):
        try:
            svc.eliminar(token, yo['id'], u.id)
        except (svc.UsuarioError, db.SupabaseError) as e:
            _error(e)
            return
        st.session_state.pop('usuario_editar', None)
        _ok(f'Cuenta de {u.nombre} ({u.rut}) eliminada.')


def render():
    require_role(['Gerente'])
    heading('Gestión de usuarios', 'Cuentas del personal: alta, rol, estado y contraseña.')
    token = get_access_token()
    yo = get_current_user()
    _aviso_pendiente()
    try:
        df = svc.listar(token)
    except db.SupabaseError as e:
        st.error(f'No se pudo leer la lista de usuarios. {e}')
        return

    activos = df.loc[df.activo.astype(bool)]
    st.caption(f'{len(activos)} cuentas activas · ' +
               ' · '.join(f'{r}: {(activos.rol == r).sum()}' for r in ROLES))
    tab_lista, tab_crear, tab_editar = st.tabs(['Usuarios', 'Crear usuario', 'Editar usuario'],
                                               key='tabs_usuarios', on_change='rerun')
    if tab_lista.open is not False:
        with tab_lista:
            _tabla(df)
            st.caption('Solo se pueden eliminar cuentas sin historial; las demás se desactivan para conservar el registro.')
    if tab_crear.open is not False:
        with tab_crear:
            section('Nueva cuenta', 'La persona ingresará con su RUT y la contraseña que le entregues.')
            _crear(token, yo)
    if tab_editar.open is not False:
        with tab_editar:
            _editar(token, yo, df)
