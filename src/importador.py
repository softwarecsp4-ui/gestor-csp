"""Carga de plantillas a la base (todo o nada) y reversión de cargas.

La carga la hace una sola función de la base (importar_plantilla) dentro de una
transacción: si falla cualquier fila, no se guarda nada. Antes de llamarla se
vuelve a revisar todo contra los catálogos recién leídos (por si otra persona
cargó algo mientras tanto).
"""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime

import pandas as pd

from src import db, plantillas as P


class ImportacionError(ValueError):
    """Error para mostrar al usuario. errores: lista de problemas de la revisión (si aplica)."""
    def __init__(self, mensaje: str, errores: list[dict] | None = None):
        super().__init__(mensaje)
        self.errores = errores or []


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def _json(v):
    """Valor de pandas → JSON (None para vacíos, fechas ISO, números nativos)."""
    if P._vacio(v):
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, 'item'):                       # numpy → Python
        v = v.item()
    if isinstance(v, float):
        return None if math.isnan(v) else (int(v) if v.is_integer() else v)
    return v


def _filas(df: pd.DataFrame, columnas: list[str]) -> list[dict]:
    return [{c: _json(r.get(c)) for c in columnas} for r in df.to_dict('records')]


def preparar(norm: dict[str, pd.DataFrame], listas: P.Listas) -> dict:
    """Datos revisados y normalizados (P.revisar) → JSON para importar_plantilla."""
    datos = {}
    if 'proveedores' in norm:
        datos['proveedores'] = _filas(norm['proveedores'], ['rut_proveedor', 'nombre', 'giro', 'contacto',
                                                            'telefono', 'email', 'direccion'])
    if 'ingredientes' in norm:
        filas = _filas(norm['ingredientes'], ['nombre', 'categoria', 'cod_unidad', 'stock_minimo', 'es_elaborado',
                                              'envase', 'contenido_envase'])
        for f in filas:
            f['nombre_normalizado'] = P.clave(f['nombre'])
            f['es_elaborado'] = bool(f['es_elaborado'])
        datos['ingredientes'] = filas
    if 'compras' in norm:
        df = norm['compras']
        compras = []
        cabecera = ['rut_proveedor', 'tipo_documento', 'folio', 'fecha_emision', 'fecha_vencimiento',
                    'estado_pago', 'fecha_pago', 'medio_pago']
        for _, grupo in df.groupby('_boleta', sort=False):
            primera = grupo.iloc[0]
            compra = {c: _json(primera.get(c)) for c in cabecera}
            lineas = []
            for r in grupo.to_dict('records'):
                info = listas.ing_info.get(P.clave(r['ingrediente'])) or {}
                lineas.append({
                    'ingrediente': r['ingrediente'],
                    'cod_ingrediente': info.get('cod'),
                    'ingrediente_normalizado': P.clave(r['ingrediente']),
                    **{c: _json(r.get(c)) for c in ('cod_unidad', 'cantidad_facturada',
                                                     'cantidad_recibida', 'observacion')},
                    # Factura con precios con IVA → neto (así se guardan las facturas)
                    'precio_unitario': _json(P.precio_a_guardar(r['tipo_documento'], r['precios_con_iva'],
                                                                r['precio_unitario'], listas.iva)),
                })
            compra['lineas'] = lineas
            compras.append(compra)
        datos['compras'] = compras
    return datos


def cargar(token: str, datos: dict[str, pd.DataFrame], archivo: str, hash_archivo: str | None) -> dict:
    """Revisa de nuevo contra la base y carga todo o nada. Devuelve el resumen de la carga."""
    listas = P.cargar_listas(token)
    norm, errores = P.revisar(datos, listas)
    if errores:
        raise ImportacionError(f'La revisión encontró {len(errores)} problema(s); no se cargó nada.', errores)
    if not norm:
        raise ImportacionError('No hay datos para cargar.')
    try:
        return db.rpc(token, 'importar_plantilla', {
            'p_archivo': archivo, 'p_hash': hash_archivo, 'p_datos': preparar(norm, listas)})
    except db.SupabaseError as e:
        raise ImportacionError(_mensaje(e) + ' No se cargó nada.') from e


def _mensaje(e: db.SupabaseError) -> str:
    """Quita el envoltorio técnico ('Error en … (HTTP 400): ') y deja el mensaje de la base."""
    texto = str(e)
    return texto.split('): ', 1)[1] if '): ' in texto else texto


def listar_cargas(token: str, limite: int = 50) -> pd.DataFrame:
    columnas = ['id_carga', 'tipo_planilla', 'nombre_archivo', 'filas_insertadas', 'estado', 'creado_por', 'creado_en']
    cargas = db.select(token, 'cargas', columnas, order='id_carga.desc', limit=limite)
    usuarios = db.select(token, 'usuarios', ['id', 'nombre'])        # el Gerente ve todos; los demás, su nombre
    # Un Administrador solo puede leer su propio usuario: lo que cargó otra persona dice "Otro usuario"
    nombre = cargas.creado_por.map(dict(zip(usuarios.id, usuarios.nombre)))
    cargas['cargado_por'] = nombre.where(nombre.notna(), cargas.creado_por.notna().map({True: 'Otro usuario', False: '—'}))
    cargas['creado_en'] = pd.to_datetime(cargas.creado_en, utc=True).dt.tz_convert('America/Santiago')
    return cargas


def revertir(token: str, id_carga: int) -> dict:
    try:
        return db.rpc(token, 'revertir_carga', {'p_id_carga': int(id_carga)})
    except db.SupabaseError as e:
        raise ImportacionError(_mensaje(e)) from e
