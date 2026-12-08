import streamlit as st
from src.auth import aviso_login, is_authenticated, login_user


def render():
    if is_authenticated():
        return
    st.markdown('<div class="csp-auth-heading"><h1>¡Bienvenido a Gestor CSP!</h1></div>', unsafe_allow_html=True)
    with st.form('login_form', clear_on_submit=False, border=False):
        rut = st.text_input('RUT', placeholder='Ej: 12.345.678-5', autocomplete='username',
                            help='Tu RUT con dígito verificador.')
        password = st.text_input('Contraseña', type='password', placeholder='Tu contraseña',
                                 autocomplete='current-password')
        submit = st.form_submit_button('Iniciar sesión', type='primary', use_container_width=True)
    if submit:
        if not rut.strip() or not password:
            aviso_login('Completa el RUT y la contraseña.')
        else:
            login_user(rut.strip(), password)
    st.caption('¿No tienes cuenta? Solicítala al Gerente del restaurante.')
