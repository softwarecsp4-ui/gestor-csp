"""Recetas: plantilla Excel (una hoja por categoría de la carta), lectura y carga,
y los datos de la página Recetas (costo, food cost y porciones disponibles).

Plantilla
  Instrucciones · Índice (links y contador "listos") · una hoja por categoría ·
  Preparaciones (opcional) · Ingredientes nuevos · Listas (oculta).
  En las hojas de categoría cada plato tiene un bloque de filas: el nombre va solo
  en la primera; las filas de abajo con el plato en blanco son del mismo plato.
  Receta = 1 porción del plato.

Preparaciones (salsas, bases…): ingrediente elaborado con su receta. Su
rendimiento lo calcula la app sumando lo que lleva la olla (en la unidad de la
preparación; 1 ml ≈ 1 g) salvo que el Gerente indique cuánto rinde.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from io import BytesIO

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from src import db
from src.indicadores import _periodo
from src.plantillas import clave

FILAS_POR_PLATO = 8
FILAS_PREPARACIONES = 48
FILAS_ING_NUEVOS = 20
LISTO, PENDIENTE = '✔ Lista', 'Pendiente'
ENC_PLATO = ['Plato', 'Ingrediente', 'Cantidad', 'Unidad', 'Estado']
ENC_PREP = ['Preparación', 'Unidad de la preparación', 'Rinde (opcional)', 'Ingrediente', 'Cantidad', 'Unidad']
ENC_ING = ['Nombre', 'Categoría', 'Unidad de stock']
HOJA_PREP, HOJA_ING, HOJA_INDICE, HOJA_AYUDA = 'Preparaciones', 'Ingredientes nuevos', 'Índice', 'Instrucciones'
RESERVADAS = {HOJA_PREP, HOJA_ING, HOJA_INDICE, HOJA_AYUDA, 'Listas'}

ROJO, GRIS, CLARO = 'B62F46', 'F4F1F2', 'FBF8F9'
_borde = Border(bottom=Side(style='thin', color='E9E2E5'))


class RecetaError(ValueError):
    def __init__(self, mensaje: str, errores: list[dict] | None = None):
        super().__init__(mensaje)
        self.errores = errores or []


# ================================================================ datos de referencia
@dataclass
class Datos:
    platos: pd.DataFrame          # cod_producto, nombre, categoria, cod_receta, activo
    detalle: pd.DataFrame         # cod_receta, cod_ingrediente, cantidad, cod_unidad
    ingredientes: pd.DataFrame    # cod_ingrediente, nombre, nombre_normalizado, cod_unidad, es_elaborado, cod_receta
    recetas: pd.DataFrame         # cod_receta, nombre, rendimiento_porciones
    unidades: pd.DataFrame        # cod_unidad, nombre, tipo, factor_a_base
    alias_unidad: dict[str, str]
    conversiones: dict[tuple[str, str], float]
    categorias: list[str]


def cargar_datos(token: str) -> Datos:
    carta = db.select(token, 'carta_productos', ['cod_producto', 'nombre', 'categoria', 'tipo', 'cod_receta', 'activo'],
                      order='nombre')
    platos = carta[carta.tipo == 'PLATO'].drop(columns='tipo').reset_index(drop=True) if not carta.empty else carta
    det = db.select(token, 'detalle_receta', ['id_detalle', 'cod_receta', 'cod_ingrediente', 'cantidad', 'cod_unidad'],
                    order='id_detalle')
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'nombre_normalizado', 'cod_unidad',
                                            'es_elaborado', 'cod_receta', 'activo'], order='nombre')
    rec = db.select(token, 'recetas', ['cod_receta', 'nombre', 'rendimiento_porciones'])
    un = db.select(token, 'unidades_medida', ['cod_unidad', 'nombre', 'tipo', 'factor_a_base'], order='cod_unidad')
    al = db.select(token, 'unidad_alias', ['alias', 'cod_unidad'])
    conv = db.select(token, 'conversiones_ingrediente', ['cod_ingrediente', 'cod_unidad', 'factor'])
    cat = db.select(token, 'categorias_ingrediente', ['nombre'], order='nombre')
    for df, cols in ((det, ['cantidad']), (rec, ['rendimiento_porciones']), (un, ['factor_a_base']), (conv, ['factor'])):
        for c in cols:
            if not df.empty:
                df[c] = pd.to_numeric(df[c], errors='coerce')
    return Datos(platos, det, ing, rec, un, dict(zip(al.alias, al.cod_unidad)) if not al.empty else {},
                 {(r.cod_ingrediente, r.cod_unidad): float(r.factor) for r in conv.itertuples()} if not conv.empty else {},
                 cat.nombre.tolist() if not cat.empty else [])


def categorias_carta(d: Datos) -> list[str]:
    p = d.platos[d.platos.activo.astype(bool)] if not d.platos.empty else d.platos
    return sorted(set(p.categoria.fillna('Sin categoría')))


def _con_receta(d: Datos) -> set[str]:
    return set(d.detalle.cod_receta) if not d.detalle.empty else set()


# ================================================================ conversiones (como convertir_a_unidad_ingrediente)
def _tipo(d: Datos, u: str) -> tuple[str | None, float | None]:
    fila = d.unidades[d.unidades.cod_unidad == u]
    return (fila.tipo.iloc[0], float(fila.factor_a_base.iloc[0])) if not fila.empty else (None, None)


def convertir(d: Datos, cod_ing: str | None, unidad_ing: str, cantidad: float, unidad: str) -> float | None:
    """cantidad en `unidad` → unidad del ingrediente (None = no se puede)."""
    if unidad == unidad_ing:
        return cantidad
    if cod_ing and (cod_ing, unidad) in d.conversiones:
        return cantidad * d.conversiones[(cod_ing, unidad)]
    t1, f1 = _tipo(d, unidad)
    t2, f2 = _tipo(d, unidad_ing)
    if t1 and t1 == t2 and t1 != 'empaque':
        return cantidad * f1 / f2
    return None


def _a_unidad_olla(d: Datos, cantidad: float, unidad: str, unidad_olla: str) -> float | None:
    """Para estimar cuánto rinde una olla: masa y volumen se suman como 1 ml ≈ 1 g."""
    t1, f1 = _tipo(d, unidad)
    t2, f2 = _tipo(d, unidad_olla)
    if unidad == unidad_olla:
        return cantidad
    if t1 in ('masa', 'volumen') and t2 in ('masa', 'volumen'):
        return cantidad * f1 / f2
    return None


def unidad_valida(d: Datos, texto) -> str | None:
    t = str(texto or '').strip()
    if not t:
        return None
    if t.upper() in set(d.unidades.cod_unidad):
        return t.upper()
    nombres = {clave(n): c for c, n in zip(d.unidades.cod_unidad, d.unidades.nombre)}
    return nombres.get(clave(t)) or d.alias_unidad.get(clave(t))


# ================================================================ plantilla
def _nombre_hoja(cat: str, usadas: set[str]) -> str:
    base = re.sub(r'[\[\]:*?/\\]', ' ', cat).strip()[:31] or 'Sin categoría'
    nombre, n = base, 2
    while nombre in usadas or nombre in RESERVADAS:
        sufijo = f' ({n})'
        nombre = base[:31 - len(sufijo)] + sufijo
        n += 1
    usadas.add(nombre)
    return nombre


def _cabecera(ws, titulo: str, ayuda: str, encabezados: list[str], anchos: list[int]) -> None:
    ws['A1'] = titulo
    ws['A1'].font = Font(bold=True, size=14, color=ROJO)
    ws['A2'] = ayuda
    ws['A2'].font = Font(italic=True, color='74676C')
    ws['A2'].alignment = Alignment(wrap_text=True, vertical='top')
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(encabezados))
    ws.row_dimensions[2].height = 45
    for j, (h, a) in enumerate(zip(encabezados, anchos), 1):
        c = ws.cell(3, j, h)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor=ROJO)
        c.alignment = Alignment(vertical='center')
        ws.column_dimensions[get_column_letter(j)].width = a
    ws.freeze_panes = 'A4'


def _lista(wb, nombre: str, valores: list[str], col: int) -> str:
    ws = wb['Listas']
    for i, v in enumerate(valores, 1):
        ws.cell(i, col, v)
    letra = get_column_letter(col)
    ref = f"Listas!${letra}$1:${letra}${max(len(valores), 1)}"
    wb.defined_names[nombre] = DefinedName(nombre, attr_text=ref)
    return nombre


def _dv(ws, lista: str, rango: str, estricta: bool, titulo: str, mensaje: str) -> None:
    dv = DataValidation(type='list', formula1=lista, allow_blank=True, showErrorMessage=estricta,
                        errorTitle=titulo, error=mensaje)
    dv.add(rango)
    ws.add_data_validation(dv)


def generar_plantilla(d: Datos, categorias: list[str], incluir_con_receta: bool = False) -> bytes:
    """Plantilla con los platos activos de esas categorías. Sin `incluir_con_receta`,
    solo los platos que aún no tienen receta (con: vienen con su receta para corregir)."""
    con = _con_receta(d)
    p = d.platos[d.platos.activo.astype(bool)].copy()
    p['categoria'] = p.categoria.fillna('Sin categoría')
    p = p[p.categoria.isin(categorias)]
    if not incluir_con_receta:
        p = p[~p.cod_receta.isin(con)]
    ing_nombre = dict(zip(d.ingredientes.cod_ingrediente, d.ingredientes.nombre))

    wb = Workbook()
    ayuda = wb.active
    ayuda.title = HOJA_AYUDA
    indice = wb.create_sheet(HOJA_INDICE)
    wb.create_sheet('Listas').sheet_state = 'hidden'
    activos = d.ingredientes[d.ingredientes.activo.astype(bool)] if not d.ingredientes.empty else d.ingredientes
    l_ing = _lista(wb, 'L_INGREDIENTES', sorted(activos.nombre), 1)
    l_un = _lista(wb, 'L_UNIDADES', d.unidades.cod_unidad.tolist(), 2)
    l_un_stock = _lista(wb, 'L_UNIDADES_STOCK', d.unidades[d.unidades.tipo != 'empaque'].cod_unidad.tolist(), 3)
    l_cat = _lista(wb, 'L_CATEGORIAS', d.categorias, 4)

    # ---- hojas por categoría
    usadas: set[str] = set()
    resumen = []
    for cat in sorted(p.categoria.unique()):
        ws = wb.create_sheet(_nombre_hoja(cat, usadas))
        _cabecera(ws, f'Recetas · {cat}',
                  'Una porción de cada plato. Escribe el ingrediente (elígelo de la lista), la cantidad y la unidad. '
                  'Las filas con el plato en blanco son del mismo plato de arriba. ¿Faltan filas? Inserta filas '
                  'DENTRO del bloque del plato.', ENC_PLATO, [34, 34, 12, 12, 12])
        fila = 4
        platos_cat = p[p.categoria == cat].sort_values('nombre')
        for k, pl in enumerate(platos_cat.itertuples()):
            lineas = d.detalle[d.detalle.cod_receta == pl.cod_receta] if pl.cod_receta in con else d.detalle.iloc[0:0]
            n = max(FILAS_POR_PLATO, len(lineas) + 3)
            relleno = PatternFill('solid', fgColor=GRIS if k % 2 == 0 else CLARO)
            for i in range(n):
                for j in range(1, 6):
                    ws.cell(fila + i, j).fill = relleno
            ws.cell(fila, 1, pl.nombre).font = Font(bold=True)
            for i, ln in enumerate(lineas.itertuples()):
                ws.cell(fila + i, 2, ing_nombre.get(ln.cod_ingrediente, ln.cod_ingrediente))
                ws.cell(fila + i, 3, float(ln.cantidad))
                ws.cell(fila + i, 4, ln.cod_unidad)
            ws.cell(fila, 5, f'=IF(COUNTA(B{fila}:B{fila + n - 1})>0,"{LISTO}","{PENDIENTE}")')
            for j in range(1, 6):
                ws.cell(fila + n - 1, j).border = _borde
            fila += n
        _dv(ws, l_ing, f'B4:B{fila + 200}', False, 'Ingrediente', 'Elige un ingrediente de la lista.')
        _dv(ws, l_un, f'D4:D{fila + 200}', True, 'Unidad', 'Elige una unidad de la lista.')
        dv = DataValidation(type='decimal', operator='greaterThan', formula1='0', allow_blank=True,
                            showErrorMessage=True, errorTitle='Cantidad', error='La cantidad debe ser un número mayor a 0.')
        dv.add(f'C4:C{fila + 200}')
        ws.add_data_validation(dv)
        resumen.append((ws.title, cat, len(platos_cat)))

    # ---- preparaciones
    ws = wb.create_sheet(HOJA_PREP)
    _cabecera(ws, 'Preparaciones (opcional)',
              'Salsas o bases que se hacen por olla y se usan en varios platos (ej. huancaína). Escribe lo que lleva '
              'UNA olla. La app calcula cuánto rinde sumando los ingredientes (1 ml ≈ 1 g); si la pesaste, '
              'escríbelo en "Rinde". En los platos se usa como ingrediente, ej. "Salsa huancaína · 100 · G".',
              ENC_PREP, [30, 16, 14, 32, 12, 12])
    fila = 4
    preps = d.ingredientes[d.ingredientes.es_elaborado.astype(bool) & d.ingredientes.cod_receta.notna()] \
        if incluir_con_receta and not d.ingredientes.empty else d.ingredientes.iloc[0:0]
    rend = dict(zip(d.recetas.cod_receta, d.recetas.rendimiento_porciones))
    for pr in preps.itertuples():
        lineas = d.detalle[d.detalle.cod_receta == pr.cod_receta]
        ws.cell(fila, 1, pr.nombre).font = Font(bold=True)
        ws.cell(fila, 2, pr.cod_unidad)
        ws.cell(fila, 3, float(rend.get(pr.cod_receta) or 0) or None)
        for i, ln in enumerate(lineas.itertuples()):
            ws.cell(fila + i, 4, ing_nombre.get(ln.cod_ingrediente, ln.cod_ingrediente))
            ws.cell(fila + i, 5, float(ln.cantidad))
            ws.cell(fila + i, 6, ln.cod_unidad)
        fila += max(len(lineas) + 2, 4)
    _dv(ws, l_un_stock, f'B4:B{fila + FILAS_PREPARACIONES}', True, 'Unidad', 'Elige una unidad de la lista.')
    _dv(ws, l_ing, f'D4:D{fila + FILAS_PREPARACIONES}', False, 'Ingrediente', 'Elige un ingrediente de la lista.')
    _dv(ws, l_un, f'F4:F{fila + FILAS_PREPARACIONES}', True, 'Unidad', 'Elige una unidad de la lista.')

    # ---- ingredientes nuevos
    ws = wb.create_sheet(HOJA_ING)
    _cabecera(ws, 'Ingredientes nuevos',
              '¿Un ingrediente no está en la lista? Agrégalo aquí (nombre, categoría y unidad en que se controla el '
              'stock) y luego úsalo en las recetas escribiendo el mismo nombre.', ENC_ING, [34, 22, 16])
    _dv(ws, l_cat, f'B4:B{3 + FILAS_ING_NUEVOS}', True, 'Categoría', 'Elige una categoría de la lista.')
    _dv(ws, l_un_stock, f'C4:C{3 + FILAS_ING_NUEVOS}', True, 'Unidad', 'Elige una unidad de la lista.')

    # ---- índice
    _cabecera(indice, 'Índice de la plantilla de recetas',
              'Haz clic en una categoría para ir a su hoja. "Listos" se actualiza solo a medida que completas platos.',
              ['Categoría', 'Platos', 'Listos', 'Pendientes'], [34, 10, 10, 12])
    for i, (hoja, cat, n) in enumerate(resumen, 4):
        c = indice.cell(i, 1, cat)
        c.hyperlink = f"#{quote_sheetname(hoja)}!A1"
        c.font = Font(color='0563C1', underline='single')
        indice.cell(i, 2, n)
        indice.cell(i, 3, f'=COUNTIF({quote_sheetname(hoja)}!E:E,"{LISTO}")')
        indice.cell(i, 4, f'=B{i}-C{i}')
    t = 4 + len(resumen)
    indice.cell(t, 1, 'Total').font = Font(bold=True)
    for j in (2, 3, 4):
        col = get_column_letter(j)
        indice.cell(t, j, f'=SUM({col}4:{col}{t - 1})' if resumen else 0).font = Font(bold=True)

    # ---- instrucciones
    ayuda.column_dimensions['A'].width = 110
    textos = [
        ('Plantilla de recetas · Con Sabor Peruano', True),
        (f'Generada el {date.today():%d-%m-%Y}. Cada receta es para 1 PORCIÓN del plato, tal como se sirve.', False),
        ('', False),
        ('1. En "Índice" elige una categoría (hay una hoja por categoría de la carta).', False),
        ('2. En cada plato escribe sus ingredientes: uno por fila, con cantidad y unidad. El nombre del plato va solo '
         'en la primera fila; las de abajo son del mismo plato.', False),
        ('3. La unidad puede ser distinta a la del stock (ej. G si el ingrediente se controla en KG). Para medidas '
         'caseras como "cucharón", crea el envase en Configuración y su equivalencia en Inventario → Equivalencias.', False),
        ('4. Si falta un ingrediente, agrégalo en "Ingredientes nuevos". Si una salsa o base se usa en varios '
         'platos, puedes describirla una vez en "Preparaciones".', False),
        ('5. Puedes completar por partes: los platos que dejes en blanco no se cargan (ni se borran).', False),
        ('6. Sube el archivo en Recetas → Cargar recetas. Se revisa todo antes de guardar; un plato que traiga '
         'ingredientes reemplaza su receta anterior.', False),
    ]
    for i, (txt, negrita) in enumerate(textos, 1):
        c = ayuda.cell(i, 1, txt)
        c.font = Font(bold=negrita, size=14 if negrita else 11, color=ROJO if negrita else '282326')
        c.alignment = Alignment(wrap_text=True)
    wb.active = 1 if resumen else 0
    b = BytesIO()
    wb.save(b)
    return b.getvalue()


# ================================================================ lectura
@dataclass
class Lectura:
    platos: list[dict] = field(default_factory=list)          # {cod_receta, nombre, categoria, lineas}
    preparaciones: list[dict] = field(default_factory=list)   # {nombre, nombre_normalizado, cod_unidad, rendimiento, estimado, lineas}
    ingredientes: list[dict] = field(default_factory=list)
    errores: list[dict] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def payload(self) -> dict:
        lin = lambda ls: [{'ingrediente': x['ingrediente'], 'cantidad': x['cantidad'], 'cod_unidad': x['cod_unidad']} for x in ls]
        return {'ingredientes': [{k: v for k, v in x.items() if k != '_fila'} for x in self.ingredientes],
                'preparaciones': [{'nombre': x['nombre'], 'nombre_normalizado': x['nombre_normalizado'],
                                   'cod_unidad': x['cod_unidad'], 'rendimiento': x['rendimiento'],
                                   'lineas': lin(x['lineas'])} for x in self.preparaciones],
                'platos': [{'cod_receta': x['cod_receta'], 'lineas': lin(x['lineas'])} for x in self.platos]}


def _num(v):
    if v is None or str(v).strip() == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().replace(',', '.'))
    except ValueError:
        return math.nan


def _txt(v) -> str | None:
    t = re.sub(r'\s+', ' ', str(v)).strip() if v is not None else ''
    return t or None


def leer_plantilla(contenido: bytes, d: Datos) -> Lectura:
    try:
        wb = load_workbook(BytesIO(contenido), data_only=True)
    except Exception:
        raise RecetaError('No se pudo abrir el archivo: debe ser la plantilla de recetas en Excel (.xlsx).') from None
    out = Lectura()
    err = lambda hoja, fila, col, msg: out.errores.append({'hoja': hoja, 'fila': fila, 'columna': col, 'mensaje': msg})

    ing = d.ingredientes
    existentes = {r.nombre_normalizado: r for r in ing.itertuples()} if not ing.empty else {}
    platos = {clave(r.nombre): r for r in d.platos.itertuples()} if not d.platos.empty else {}

    # ---- ingredientes nuevos
    nuevos: dict[str, dict] = {}
    if HOJA_ING in wb.sheetnames:
        ws = wb[HOJA_ING]
        for i, fila in enumerate(ws.iter_rows(min_row=4, values_only=True), 4):
            nom, cat, un = (_txt(x) for x in (list(fila) + [None] * 3)[:3])
            if not (nom or cat or un):
                continue
            if not nom:
                err(HOJA_ING, i, 'Nombre', 'Falta el nombre.'); continue
            n = clave(nom)
            if n in nuevos:
                err(HOJA_ING, i, 'Nombre', f'"{nom}" está repetido.'); continue
            u = unidad_valida(d, un)
            if not u or _tipo(d, u)[0] == 'empaque':
                err(HOJA_ING, i, 'Unidad de stock', 'Elige la unidad de stock (KG, G, L, ML o UN).'); continue
            if n in existentes:                    # p. ej. se vuelve a subir la misma plantilla
                if existentes[n].cod_unidad != u:
                    err(HOJA_ING, i, 'Unidad de stock', f'"{nom}" ya existe con unidad {existentes[n].cod_unidad}: '
                                                         'bórralo de esta hoja y úsalo directamente en las recetas.')
                else:
                    out.avisos.append(f'"{nom}" ya existía como ingrediente: se usa el existente.')
                continue
            if cat and cat not in d.categorias:
                err(HOJA_ING, i, 'Categoría', f'La categoría "{cat}" no existe (se agregan en Inventario → Categorías).'); continue
            nuevos[n] = {'nombre': nom[:100], 'nombre_normalizado': n, 'categoria': cat, 'cod_unidad': u, '_fila': i}
    out.ingredientes = list(nuevos.values())

    # ---- preparaciones (bloques)
    preps: dict[str, dict] = {}
    if HOJA_PREP in wb.sheetnames:
        ws = wb[HOJA_PREP]
        actual = None
        for i, fila in enumerate(ws.iter_rows(min_row=4, values_only=True), 4):
            f = (list(fila) + [None] * 6)[:6]
            nom = _txt(f[0])
            if nom:
                n = clave(nom)
                if n in preps:
                    err(HOJA_PREP, i, 'Preparación', f'"{nom}" está dos veces: junta sus ingredientes en un solo bloque.')
                    actual = None; continue
                e = existentes.get(n)
                if e is not None and not (bool(e.es_elaborado) and pd.notna(e.cod_receta)):
                    err(HOJA_PREP, i, 'Preparación', f'"{nom}" ya existe como ingrediente que se compra: usa otro nombre.')
                    actual = None; continue
                if n in nuevos:
                    err(HOJA_PREP, i, 'Preparación', f'"{nom}" también está en "Ingredientes nuevos": déjalo en una sola hoja.')
                    actual = None; continue
                u = unidad_valida(d, f[1])
                if not u or _tipo(d, u)[0] == 'empaque':
                    err(HOJA_PREP, i, 'Unidad de la preparación', 'Elige en qué unidad se mide la preparación (G, KG, ML, L o UN).')
                rinde = _num(f[2])
                if rinde is not None and (math.isnan(rinde) or rinde <= 0):
                    err(HOJA_PREP, i, 'Rinde (opcional)', 'Si indicas cuánto rinde, debe ser un número mayor a 0.')
                    rinde = None
                actual = preps[n] = {'nombre': nom[:100], 'nombre_normalizado': n, 'cod_unidad': u, 'rinde': rinde,
                                     'lineas': [], '_fila': i}
            if not (_txt(f[3]) or _txt(f[4]) or _txt(f[5])):
                continue
            if actual is None:
                if not nom:
                    err(HOJA_PREP, i, 'Preparación', 'Esta fila tiene ingrediente pero no está bajo ninguna preparación.')
                continue
            actual['lineas'].append({'texto': _txt(f[3]), 'cantidad': f[4], 'unidad': f[5], '_fila': i, '_hoja': HOJA_PREP,
                                     '_de': actual['nombre']})

    # ---- hojas de categoría
    vistos: dict[str, tuple[str, int]] = {}
    for ws in wb.worksheets:
        if ws.title in RESERVADAS:
            continue
        enc = [_txt(c.value) for c in ws[3][:4]] if ws.max_row >= 3 else []
        if enc != ENC_PLATO[:4]:
            continue
        actual = None
        for i, fila in enumerate(ws.iter_rows(min_row=4, max_col=4, values_only=True), 4):
            f = (list(fila) + [None] * 4)[:4]
            nom = _txt(f[0])
            if nom:
                n = clave(nom)
                pl = platos.get(n)
                if pl is None:
                    err(ws.title, i, 'Plato', f'"{nom}" no es un plato de la carta (revisa el nombre o importa la carta de FUDO).')
                    actual = None
                elif n in vistos:
                    err(ws.title, i, 'Plato', f'"{nom}" ya aparece en la hoja "{vistos[n][0]}" fila {vistos[n][1]}.')
                    actual = None
                else:
                    vistos[n] = (ws.title, i)
                    actual = {'cod_receta': pl.cod_receta, 'nombre': pl.nombre, 'categoria': pl.categoria, 'lineas': []}
                    out.platos.append(actual)
            if not (_txt(f[1]) or _txt(f[2]) or _txt(f[3])):
                continue
            if actual is None:
                if not nom:
                    err(ws.title, i, 'Plato', 'Esta fila tiene ingrediente pero no está bajo ningún plato.')
                continue
            actual['lineas'].append({'texto': _txt(f[1]), 'cantidad': f[2], 'unidad': f[3], '_fila': i, '_hoja': ws.title,
                                     '_de': actual['nombre']})
    if not vistos and not preps:
        raise RecetaError('No encontré hojas de recetas: sube la plantilla descargada desde Recetas → Cargar recetas.')

    # ---- revisar líneas (platos y preparaciones)
    def unidad_de(n: str) -> tuple[str | None, str | None]:
        if n in nuevos:
            return None, nuevos[n]['cod_unidad']
        if n in preps:
            return None, preps[n]['cod_unidad']
        e = existentes.get(n)
        return (e.cod_ingrediente, e.cod_unidad) if e is not None else (None, None)

    def revisar(lineas: list[dict], propio: str | None = None) -> list[dict]:
        ok, usados = [], {}
        for x in lineas:
            hoja, i = x['_hoja'], x['_fila']
            if not x['texto']:
                err(hoja, i, 'Ingrediente', 'Falta el ingrediente.'); continue
            n = clave(x['texto'])
            if propio and n == propio:
                err(hoja, i, 'Ingrediente', 'Una preparación no puede llevarse a sí misma.'); continue
            cod, u_ing = unidad_de(n)
            if u_ing is None:
                err(hoja, i, 'Ingrediente', f'"{x["texto"]}" no existe: elígelo de la lista o agrégalo en "Ingredientes nuevos".'); continue
            if n in usados:
                err(hoja, i, 'Ingrediente', f'"{x["texto"]}" está repetido en "{x["_de"]}" (fila {usados[n]}): súmalo en una sola fila.'); continue
            usados[n] = i
            cant = _num(x['cantidad'])
            if cant is None or math.isnan(cant) or cant <= 0:
                err(hoja, i, 'Cantidad', 'La cantidad debe ser un número mayor a 0.'); continue
            u = unidad_valida(d, x['unidad']) if _txt(x['unidad']) else u_ing
            if not u:
                err(hoja, i, 'Unidad', f'La unidad "{x["unidad"]}" no existe.'); continue
            if convertir(d, cod, u_ing, cant, u) is None:
                err(hoja, i, 'Unidad', f'No se puede pasar {u} a {u_ing} (unidad de "{x["texto"]}"). Usa {u_ing} o agrega la '
                                       'equivalencia en Inventario → Equivalencias.'); continue
            ok.append({'ingrediente': n, 'nombre': x['texto'], 'cantidad': round(cant, 3), 'cod_unidad': u, 'unidad_ing': u_ing})
        return ok

    for pl in out.platos:
        pl['lineas'] = revisar(pl['lineas'])
        for ln in pl['lineas']:                       # ¿se equivocó de unidad? (ej. 226 KG en vez de 226 G)
            t, f = _tipo(d, ln['cod_unidad'])
            if t in ('masa', 'volumen') and ln['cantidad'] * f > 3:
                chica = 'G' if t == 'masa' else 'ML'
                out.avisos.append(f'"{pl["nombre"]}" lleva {_fmt(ln["cantidad"])} {ln["cod_unidad"]} de {ln["nombre"]} '
                                  f'por porción. ¿Era {chica}? Si dejaste la unidad en blanco, se usa la del ingrediente.')
    for pr in preps.values():
        pr['lineas'] = revisar(pr['lineas'], pr['nombre_normalizado'])
        if not pr['lineas']:
            if not any(e['hoja'] == HOJA_PREP for e in out.errores):
                err(HOJA_PREP, pr['_fila'], 'Ingrediente', f'"{pr["nombre"]}" no tiene ingredientes.')
            continue
        if pr['cod_unidad'] is None:
            continue
        total, sin = 0.0, []
        for ln in pr['lineas']:
            v = _a_unidad_olla(d, ln['cantidad'], ln['cod_unidad'], pr['cod_unidad'])
            if v is None:
                sin.append(ln['nombre'])
            else:
                total += v
        pr['estimado'] = round(total, 3) if total > 0 else None
        pr['rendimiento'] = pr['rinde'] or pr['estimado']
        if pr['rendimiento'] is None:
            err(HOJA_PREP, pr['_fila'], 'Rinde (opcional)',
                f'No puedo calcular cuánto rinde "{pr["nombre"]}" (se mide en {pr["cod_unidad"]}): escríbelo en "Rinde".')
        elif sin and not pr['rinde']:
            out.avisos.append(f'"{pr["nombre"]}": no sumé {", ".join(sin)} al rendimiento (no se pesan en '
                              f'{pr["cod_unidad"]}). Si la olla rinde más, escríbelo en "Rinde".')
    out.preparaciones = [p for p in preps.values() if p['lineas']]
    out.platos = [p for p in out.platos if p['lineas']]
    if not out.platos and not out.preparaciones and not out.errores:
        raise RecetaError('La plantilla no trae ninguna receta completa: escribe los ingredientes de al menos un plato.')
    return out


def _fmt(x: float) -> str:
    return f'{x:,.3f}'.rstrip('0').rstrip('.').replace(',', '§').replace('.', ',').replace('§', '.')


def _amigable(e: db.SupabaseError) -> RecetaError:
    texto = str(e).split('): ', 1)[-1].split('\n')[0]
    if getattr(e, 'codigo', None) in ('PGRST202', '42883') or 'Could not find the function' in texto:
        return RecetaError('Falta aplicar la migración rev11 en la base (archivo "migracion_rev11_recetas.sql").')
    if getattr(e, 'codigo', None) == '42501' and not texto.startswith('Solo el'):
        return RecetaError('No tienes permiso para cargar recetas.')
    return RecetaError(texto)


def cargar(token: str, lectura: Lectura, archivo: str, huella: str | None = None) -> dict:
    if lectura.errores:
        raise RecetaError('La plantilla tiene problemas: corrígelos y vuelve a subirla.', lectura.errores)
    try:
        return db.rpc(token, 'importar_recetas', {'p_archivo': archivo, 'p_hash': huella, 'p_datos': lectura.payload()})
    except db.SupabaseError as e:
        raise _amigable(e) from e


# ================================================================ página Recetas
def meta_food_cost(token: str) -> float:
    df = db.select(token, 'parametros', ['valor'], filters={'clave': 'eq.META_FOOD_COST'})
    return float(df.valor.iloc[0]) if not df.empty else 35.0


def tabla_carta(token: str, desde: date, hasta: date) -> pd.DataFrame:
    """Productos de la carta con costo, food cost, margen, porciones disponibles y vendidos en el período."""
    cc = db.select(token, 'v_carta_costos', ['cod_producto', 'nombre', 'categoria', 'tipo', 'activo', 'precio_venta',
                                             'precio_neto', 'costo_teorico', 'costo_incompleto'], order='nombre')
    if cc.empty:
        return cc
    carta = db.select(token, 'carta_productos', ['cod_producto', 'cod_receta'])
    por = db.select(token, 'v_porciones_disponibles', ['cod_producto', 'porciones', 'ingrediente_limitante',
                                                       'calculo_incompleto'])
    det = db.select(token, 'detalle_receta', ['cod_receta'])
    vd = db.select(token, 'v_ventas_detalle', ['cod_producto', 'cantidad', 'cancelada', 'estado_venta'],
                   filters=_periodo(desde, hasta, 'fecha'))
    for c in ('precio_venta', 'precio_neto', 'costo_teorico'):
        cc[c] = pd.to_numeric(cc[c], errors='coerce')
    df = cc.merge(carta, on='cod_producto', how='left').merge(por, on='cod_producto', how='left')
    con = set(det.cod_receta) if not det.empty else set()
    df['tiene_receta'] = df.cod_receta.isin(con)
    if not vd.empty:
        vd = vd[~vd.cancelada.astype(bool) & ~vd.estado_venta.str.lower().str.startswith(('cancel', 'anul'))]
        vend = vd.groupby('cod_producto').cantidad.apply(lambda s: pd.to_numeric(s, errors='coerce').sum())
        df['vendidos'] = df.cod_producto.map(vend).fillna(0)
    else:
        df['vendidos'] = 0.0
    sin_costo = (df.tipo == 'SIN_COSTEO') | df.costo_incompleto.fillna(True).astype(bool) | \
                ((df.tipo == 'PLATO') & ~df.tiene_receta)
    df['costo'] = df.costo_teorico.where(~sin_costo)
    df['food_cost'] = (df.costo / df.precio_neto * 100).where(df.precio_neto > 0)
    df['margen'] = df.precio_neto - df.costo
    df['estado'] = [
        'Sin costeo' if t == 'SIN_COSTEO' else
        'Sin receta' if t == 'PLATO' and not r else
        'Falta costo' if inc else 'OK'
        for t, r, inc in zip(df.tipo, df.tiene_receta, df.costo_incompleto.fillna(True).astype(bool))]
    df['porciones'] = pd.to_numeric(df.porciones, errors='coerce').where(df.estado.isin(['OK', 'Falta costo']))
    return df


def detalle_receta(token: str, cod_producto: str) -> pd.DataFrame:
    carta = db.select(token, 'carta_productos', ['cod_receta', 'cod_ingrediente', 'tipo'],
                      filters={'cod_producto': f'eq.{cod_producto}'})
    if carta.empty or carta.tipo.iloc[0] != 'PLATO':
        return pd.DataFrame()
    rec = carta.cod_receta.iloc[0]
    det = db.select(token, 'detalle_receta', ['cod_ingrediente', 'cantidad', 'cod_unidad'],
                    filters={'cod_receta': f'eq.{rec}'}, order='id_detalle')
    if det.empty:
        return det
    ci = db.select(token, 'v_costo_ingrediente', ['cod_ingrediente', 'nombre', 'cod_unidad', 'es_elaborado',
                                                  'costo_unitario_ultimo'])
    d = det.merge(ci.rename(columns={'cod_unidad': 'unidad_stock'}), on='cod_ingrediente', how='left')
    d['cantidad'] = pd.to_numeric(d.cantidad, errors='coerce')
    d['costo_unitario_ultimo'] = pd.to_numeric(d.costo_unitario_ultimo, errors='coerce')
    un = db.select(token, 'unidades_medida', ['cod_unidad', 'tipo', 'factor_a_base'])
    conv = db.select(token, 'conversiones_ingrediente', ['cod_ingrediente', 'cod_unidad', 'factor'])
    dd = Datos(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame(),
               un.assign(factor_a_base=pd.to_numeric(un.factor_a_base)), {},
               {(r.cod_ingrediente, r.cod_unidad): float(r.factor) for r in conv.itertuples()} if not conv.empty else {}, [])
    d['en_stock'] = [convertir(dd, c, u_s, q, u) if pd.notna(u_s) else None
                     for c, u_s, q, u in zip(d.cod_ingrediente, d.unidad_stock, d.cantidad, d.cod_unidad)]
    d['costo'] = pd.to_numeric(d.en_stock, errors='coerce') * d.costo_unitario_ultimo
    return d
