"""Comportamiento en el celular y sesión que sobrevive a recargar la página.

- Menú lateral (solo en pantallas chicas): tocar fuera del menú lo cierra sin activar lo que hay
  detrás, y al elegir un módulo el menú se cierra solo.
- Sesión: el token de renovación de Supabase se guarda en una cookie del navegador (12 horas,
  solo para este sitio). Al recargar, la app la usa para retomar la sesión. "Cerrar sesión" la borra.
"""
from __future__ import annotations

import json
import re

import streamlit as st

COOKIE = 'csp_sesion'
DURACION = 12 * 60 * 60                 # segundos
_TOKEN_OK = re.compile(r'^[A-Za-z0-9._\-]{6,512}$')

# Se instala una sola vez por pestaña (window.__cspMovil).
_JS_MENU = """
(function () {
  if (window.__cspMovil) return;
  window.__cspMovil = true;
  var movil = function () { return window.matchMedia('(max-width: 768px)').matches; };
  var menu = function () { return document.querySelector('[data-testid="stSidebar"]'); };
  var abierto = function () {
    var s = menu();
    return !!s && (s.getAttribute('data-collapsed') === 'false' || s.getAttribute('aria-expanded') === 'true');
  };
  var cerrar = function () {
    var b = document.querySelector('[data-testid="stSidebarCollapseButton"] button')
         || document.querySelector('[data-testid="stSidebarCollapseButton"]');
    if (b) b.click();
  };
  var fuera = function (e) {
    var s = menu();
    if (!s || s.contains(e.target)) return false;
    return !e.target.closest('[data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapsedControl"]');
  };
  var tragar = false;
  // Toque fuera del menú abierto: se cierra el menú y el toque no llega a lo de atrás
  var alTocar = function (e) {
    if (!movil() || !abierto() || !fuera(e)) return;
    e.preventDefault(); e.stopPropagation();
    tragar = true; setTimeout(function () { tragar = false; }, 600);
    cerrar();
  };
  document.addEventListener('pointerdown', alTocar, true);
  document.addEventListener('touchstart', alTocar, {capture: true, passive: false});
  document.addEventListener('click', function (e) {
    if (tragar && fuera(e)) { e.preventDefault(); e.stopPropagation(); tragar = false; return; }
    // Elegir un módulo (o cerrar sesión) en el menú: se cierra el menú
    if (movil() && abierto() && !fuera(e) && e.target.closest('[data-testid="stSidebar"] .stButton button')) {
      setTimeout(cerrar, 120);
    }
  }, true);
})();
"""


def _js(codigo: str) -> None:
    st.html(f'<span class="csp-js" aria-hidden="true"></span><script>{codigo}</script>',
            unsafe_allow_javascript=True)


def instalar_menu() -> None:
    _js(_JS_MENU)


def guardar_sesion(refresh_token: str | None) -> None:
    """Escribe la cookie si el token cambió (al iniciar sesión o al renovarse)."""
    ss = st.session_state
    if not refresh_token or not _TOKEN_OK.match(refresh_token) or ss.get('_cookie_escrita') == refresh_token:
        return
    ss['_cookie_escrita'] = refresh_token
    valor = json.dumps(f'{COOKIE}={refresh_token}; Max-Age={DURACION}; Path=/; SameSite=Strict')
    _js(f"document.cookie = {valor} + (location.protocol === 'https:' ? '; Secure' : '');")


def borrar_sesion() -> None:
    _js(f"document.cookie = '{COOKIE}=; Max-Age=0; Path=/; SameSite=Strict';")


_ES_MOVIL = re.compile(r'Mobi|Android|iPhone|iPad', re.I)
_ALTO_FILA = 35
_MAX_FILAS = 300                         # tablas más largas conservan su desplazamiento interno


def es_movil() -> bool:
    try:
        agente = st.context.headers.get('User-Agent')
    except Exception:                    # sin contexto de navegador (pruebas)
        return False
    return isinstance(agente, str) and bool(_ES_MOVIL.search(agente))


def _filas(datos) -> int | None:
    try:
        return len(getattr(datos, 'data', datos))   # DataFrame o Styler
    except Exception:
        return None


def _tabla_completa(original):
    def envoltura(data=None, *args, **kwargs):
        if es_movil():
            n = _filas(data)
            if n and n <= _MAX_FILAS:
                extra = 1 if kwargs.get('num_rows') == 'dynamic' else 0
                kwargs['height'] = (n + 1 + extra) * _ALTO_FILA + 3
        return original(data, *args, **kwargs)
    envoltura.__wrapped__ = original
    return envoltura


def tablas_completas() -> None:
    """En el celular, las tablas se muestran con todas sus filas (sin desplazamiento vertical
    interno): así deslizar la página no queda atrapado dentro de la tabla."""
    for nombre in ('dataframe', 'data_editor'):
        actual = getattr(st, nombre)
        if not hasattr(actual, '__wrapped__'):
            setattr(st, nombre, _tabla_completa(actual))


# Pantalla de acceso: si el navegador tiene la cookie, la pasa a la app por un campo oculto
# (en Streamlit Cloud el servidor no recibe las cookies propias de la app).
_JS_PUENTE = """
(function () {
  if (window.__cspPuente) return;
  var m = document.cookie.match(/(?:^|; )%s=([^;]+)/);
  if (!m) return;
  var intentos = 0;
  var t = setInterval(function () {
    var i = document.querySelector('.st-key-csp_puente input');
    if (!i) { if (++intentos > 50) clearInterval(t); return; }
    clearInterval(t);
    window.__cspPuente = true;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, decodeURIComponent(m[1]));
    i.dispatchEvent(new Event('input', {bubbles: true}));
    i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true}));
  }, 100);
})();
""" % COOKIE


def puente() -> None:
    """Campo oculto de la pantalla de acceso que recibe el token guardado en el navegador."""
    st.text_input('Sesión guardada', key='csp_puente', label_visibility='collapsed')
    _js(_JS_PUENTE)


def token_puente() -> str | None:
    valor = st.session_state.get('csp_puente')
    return valor if isinstance(valor, str) and _TOKEN_OK.match(valor) else None


def token_guardado() -> str | None:
    try:
        valor = st.context.cookies.get(COOKIE)
    except Exception:                    # sin contexto de navegador (pruebas)
        return None
    return valor if isinstance(valor, str) and _TOKEN_OK.match(valor) else None
