"""Catálogos que administran el Gerente y el Administrador: medios de pago,
categorías de ingredientes, envases y equivalencias por ingrediente.

Todo se hace con la sesión del usuario: los permisos los decide la base (RLS) y
cada cambio queda en la auditoría. Las reglas importantes también están en la
base (no se puede eliminar algo en uso), aquí solo se traducen los errores.
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

from src import db

LARGO = {'medio': 30, 'categoria': 40, 'cod_envase': 10, 'nombre_envase': 30}


class CatalogoError(ValueError):
    pass


def clave(texto: str) -> str:
    """Minúsculas, sin tildes ni espacios extra (para comparar y para alias)."""
    t = unicodedata.normalize('NFKD', str(texto or ''))
    t = ''.join(c for c in t if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', t).strip().lower()


def limpiar(nombre: str) -> str:
    """Sin espacios extra y con mayúscula inicial: ' vale  vista' → 'Vale vista'."""
    t = re.sub(r'\s+', ' ', str(nombre or '')).strip()
    return t[:1].upper() + t[1:]


def _nombre(nombre: str, tipo: str, que: str) -> str:
    n = limpiar(nombre)
    if not n:
        raise CatalogoError(f'Escribe el nombre {que}.')
    if len(n) > LARGO[tipo]:
        raise CatalogoError(f'El nombre {que} admite hasta {LARGO[tipo]} caracteres.')
    return n


def _amigable(e: db.SupabaseError, *, duplicado: str = '', en_uso: str = '') -> CatalogoError:
    codigo = getattr(e, 'codigo', None)
    if codigo == '23505' and duplicado:
        return CatalogoError(duplicado)
    if codigo == '23503' and en_uso:
        return CatalogoError(en_uso)
    if codigo == '42501' or 'row-level security' in str(e):
        return CatalogoError('No tienes permiso para este cambio.')
    return CatalogoError(str(e))


def _usos(token: str, tabla: str, columna: str) -> pd.Series:
    df = db.select(token, tabla, [columna], filters={columna: 'not.is.null'})
    return df[columna].value_counts()


# ---------------------------------------------------------------- Medios de pago
def listar_medios(token: str) -> pd.DataFrame:
    df = db.select(token, 'medios_pago', ['nombre', 'activo'], order='nombre')
    usos = _usos(token, 'compras', 'medio_pago').add(_usos(token, 'gastos_operacionales', 'medio_pago'), fill_value=0)
    df['usos'] = df.nombre.map(usos).fillna(0).astype(int)
    return df


def crear_medio(token: str, nombre: str) -> str:
    n = _nombre(nombre, 'medio', 'del medio de pago')
    try:
        db.insert(token, 'medios_pago', {'nombre': n})
    except db.SupabaseError as e:
        raise _amigable(e, duplicado=f'Ya existe el medio de pago "{n}".') from e
    return n


def renombrar_medio(token: str, actual: str, nuevo: str) -> str:
    n = _nombre(nuevo, 'medio', 'del medio de pago')
    try:
        db.update(token, 'medios_pago', {'nombre': f'eq.{actual}'}, {'nombre': n})
    except db.SupabaseError as e:
        raise _amigable(e, duplicado=f'Ya existe el medio de pago "{n}".') from e
    return n


def activar_medio(token: str, nombre: str, activo: bool) -> None:
    try:
        db.update(token, 'medios_pago', {'nombre': f'eq.{nombre}'}, {'activo': bool(activo)})
    except db.SupabaseError as e:
        raise _amigable(e) from e


def eliminar_medio(token: str, nombre: str) -> None:
    try:
        db.delete(token, 'medios_pago', {'nombre': f'eq.{nombre}'})
    except db.SupabaseError as e:
        raise _amigable(e, en_uso=f'"{nombre}" ya se usó en compras o gastos: desactívalo en vez de eliminarlo.') from e


# ---------------------------------------------------------------- Categorías de ingredientes
def listar_categorias(token: str) -> pd.DataFrame:
    df = db.select(token, 'categorias_ingrediente', ['nombre'], order='nombre')
    df['ingredientes'] = df.nombre.map(_usos(token, 'ingredientes', 'categoria')).fillna(0).astype(int)
    return df


def crear_categoria(token: str, nombre: str) -> str:
    n = _nombre(nombre, 'categoria', 'de la categoría')
    try:
        db.insert(token, 'categorias_ingrediente', {'nombre': n})
    except db.SupabaseError as e:
        raise _amigable(e, duplicado=f'Ya existe la categoría "{n}".') from e
    return n


def renombrar_categoria(token: str, actual: str, nuevo: str) -> str:
    n = _nombre(nuevo, 'categoria', 'de la categoría')
    try:
        db.update(token, 'categorias_ingrediente', {'nombre': f'eq.{actual}'}, {'nombre': n})
    except db.SupabaseError as e:
        raise _amigable(e, duplicado=f'Ya existe la categoría "{n}".') from e
    return n


def eliminar_categoria(token: str, nombre: str) -> None:
    try:
        db.delete(token, 'categorias_ingrediente', {'nombre': f'eq.{nombre}'})
    except db.SupabaseError as e:
        raise _amigable(e, en_uso=f'La categoría "{nombre}" tiene ingredientes: muévelos a otra antes de eliminarla.') from e


# ---------------------------------------------------------------- Unidades y envases
TIPOS_UNIDAD = {'masa': 'Peso', 'volumen': 'Volumen', 'unidad': 'Unidad', 'empaque': 'Envase'}


def listar_unidades(token: str) -> pd.DataFrame:
    return db.select(token, 'unidades_medida', ['cod_unidad', 'nombre', 'tipo', 'factor_a_base'], order='cod_unidad')


def crear_envase(token: str, codigo: str, nombre: str) -> str:
    cod = re.sub(r'\s+', '', str(codigo or '')).upper()
    if not re.fullmatch(r'[A-Z0-9]{1,10}', cod):
        raise CatalogoError('El código del envase debe tener de 1 a 10 letras o números, sin espacios (ej. MALLA).')
    n = _nombre(nombre, 'nombre_envase', 'del envase')
    try:
        db.insert(token, 'unidades_medida', {'cod_unidad': cod, 'nombre': n, 'tipo': 'empaque', 'factor_a_base': 1})
    except db.SupabaseError as e:
        raise _amigable(e, duplicado=f'Ya existe una unidad con el código {cod}.') from e
    # Alias para reconocerlo en planillas: código, nombre y su plural
    existentes = set(db.select(token, 'unidad_alias', ['alias']).alias)
    alias = {clave(cod), clave(n)}
    alias |= {a + ('es' if a[-1:] in 'lrnd' else 's') for a in list(alias) if not a.endswith('s')}
    nuevos = [{'alias': a, 'cod_unidad': cod} for a in sorted(alias - existentes) if a and len(a) <= 30]
    if nuevos:
        db.insert(token, 'unidad_alias', nuevos)
    return cod


def eliminar_envase(token: str, codigo: str, tipo: str) -> None:
    if tipo != 'empaque':
        raise CatalogoError('Solo se pueden eliminar envases; las medidas físicas (KG, L, UN…) son fijas.')
    try:
        db.delete(token, 'unidades_medida', {'cod_unidad': f'eq.{codigo}'})
    except db.SupabaseError as e:
        raise _amigable(e, en_uso=f'{codigo} ya se usó en compras, recetas o conteos: no se puede eliminar.') from e


# ---------------------------------------------------------------- Equivalencias por ingrediente
def listar_equivalencias(token: str) -> pd.DataFrame:
    conv = db.select(token, 'conversiones_ingrediente', ['cod_ingrediente', 'cod_unidad', 'factor'])
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'cod_unidad'])
    df = conv.merge(ing.rename(columns={'cod_unidad': 'unidad_stock'}), on='cod_ingrediente', how='left')
    df['factor'] = pd.to_numeric(df.factor)
    return df.sort_values(['nombre', 'cod_unidad']).reset_index(drop=True)


def guardar_equivalencia(token: str, cod_ingrediente: str, unidad_stock: str, cod_unidad: str, factor) -> None:
    """1 cod_unidad = factor unidad_stock (crea o actualiza)."""
    try:
        factor = float(factor)
    except (TypeError, ValueError):
        factor = 0
    if factor <= 0:
        raise CatalogoError('La cantidad debe ser mayor que 0.')
    if cod_unidad == unidad_stock:
        raise CatalogoError('Elige una unidad distinta a la unidad de stock del ingrediente.')
    fila = {'cod_ingrediente': cod_ingrediente, 'cod_unidad': cod_unidad, 'factor': factor}
    try:
        db.insert(token, 'conversiones_ingrediente', fila)
    except db.SupabaseError as e:
        if getattr(e, 'codigo', None) != '23505':
            raise _amigable(e) from e
        try:
            db.update(token, 'conversiones_ingrediente',
                      {'cod_ingrediente': f'eq.{cod_ingrediente}', 'cod_unidad': f'eq.{cod_unidad}'},
                      {'factor': factor})
        except db.SupabaseError as e2:
            raise _amigable(e2) from e2


def eliminar_equivalencia(token: str, cod_ingrediente: str, cod_unidad: str) -> None:
    try:
        db.delete(token, 'conversiones_ingrediente',
                  {'cod_ingrediente': f'eq.{cod_ingrediente}', 'cod_unidad': f'eq.{cod_unidad}'})
    except db.SupabaseError as e:
        raise _amigable(e) from e


# ---------------------------------------------------------------- Informe de Data Studio (Dashboard)
_LOOKER = re.compile(r'^https://(lookerstudio|datastudio)\.google\.com(?::\d*)?/(?:u/\d+/)?(?:embed/)?reporting/'
                     r'([A-Za-z0-9_-]+)(?:/page/([A-Za-z0-9_-]+))?(?:/(?:edit|preview|view))?/?(?:[?#].*)?$')


def link_insercion(texto: str) -> str | None:
    """Convierte el link de un informe de Data Studio (normal, de edición o el código <iframe>)
    al link de inserción. Vacío → None (quita el informe)."""
    t = str(texto or '').strip()
    if not t:
        return None
    if m := re.search(r'src\s*=\s*["\']([^"\']+)["\']', t):           # pegaron el código <iframe …>
        t = m.group(1).strip()
    m = _LOOKER.match(t.replace('http://', 'https://', 1))
    if not m:
        if re.match(r'^https://(lookerstudio|datastudio)\.google\.com(?::\d*)?/s/', t):
            raise CatalogoError('Ese es un link corto. En Data Studio usa Archivo → Insertar informe y copia '
                                'la URL de inserción.')
        raise CatalogoError('El link debe ser de un informe de Data Studio '
                            '(empieza con https://datastudio.google.com/…/reporting/…).')
    dominio, informe, pagina = m.groups()
    return f'https://{dominio}.google.com/embed/reporting/{informe}' + (f'/page/{pagina}' if pagina else '')


def link_normal(insercion: str) -> str:
    """El mismo informe para abrirlo en una pestaña nueva (fuera de la app)."""
    return insercion.replace('/embed/reporting/', '/reporting/', 1)


def leer_looker(token: str) -> str | None:
    df = db.select(token, 'ajustes_app', ['valor'], filters={'clave': 'eq.LOOKER_URL'})
    return (df.valor.iloc[0] or None) if not df.empty else None


def guardar_looker(token: str, texto: str) -> str | None:
    url = link_insercion(texto)
    try:
        db.update(token, 'ajustes_app', {'clave': 'eq.LOOKER_URL'}, {'valor': url})
    except db.SupabaseError as e:
        if 'No se actualizó ninguna fila' in str(e):
            raise CatalogoError('No tienes permiso para cambiar el link, o falta aplicar la migración rev9.') from e
        raise _amigable(e) from e
    return url
