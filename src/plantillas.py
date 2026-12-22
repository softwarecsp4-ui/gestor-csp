"""Plantillas Excel de carga: definición de hojas, generación, lectura y revisión.

Una plantilla puede traer varias hojas (una por módulo). El orden de las hojas
sigue el de los módulos de la app; al CARGAR (importador) el orden es el de
las dependencias, así una compra puede usar un proveedor o ingrediente nuevo
que viene en el mismo archivo.

Formato de cada hoja:
  fila 1  título · fila 2  instrucciones · fila 3  encabezados (* = obligatorio)
  desde la fila 4, los datos.

Revisión en dos niveles:
  normalizar()  formato de cada celda (sin consultar la base).
  revisar()     además, contra los catálogos de la base (Listas) y entre hojas:
                proveedor / ingrediente / medio de pago / categoría existentes,
                equivalencias de envases y registros que ya existen.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from src.auth import normalizar_rut, rut_valido

FILA_TITULO, FILA_AYUDA, FILA_ENCABEZADO, PRIMERA_FILA = 1, 2, 3, 4
FILAS_CON_LISTAS = 1000          # filas con listas y validaciones en la plantilla

TIPOS_DOCUMENTO = {              # etiqueta en la planilla → código en la base
    'Factura': 'FACTURA', 'Boleta': 'BOLETA', 'Guía de despacho': 'GUIA_DESPACHO',
    'Sin documento': 'SIN_DOCUMENTO', 'Otro': 'OTRO',
}
ESTADOS_PAGO = {'Pendiente': 'PENDIENTE', 'Pagado': 'PAGADO'}
SI_NO = {'Sí': True, 'No': False}
FIJAS = {'tipos_documento': list(TIPOS_DOCUMENTO), 'estados_pago': list(ESTADOS_PAGO), 'si_no': list(SI_NO)}


@dataclass(frozen=True)
class Columna:
    clave: str
    etiqueta: str
    tipo: str = 'texto'            # texto | rut | fecha | numero | opcion | lista | n_documento
    obligatoria: bool = False
    ancho: int = 16
    ayuda: str = ''
    lista: str | None = None       # lista desplegable (hoja Listas): fija o de la base
    rango: str | None = None       # números: 'positivo' (> 0) | 'no_negativo' (>= 0)
    largo: int | None = None       # largo máximo del texto (el de la columna en la base)
    defecto: str | None = None     # valor por defecto en la grilla de la app

    @property
    def opciones(self) -> tuple:
        return tuple(FIJAS.get(self.lista, ())) if self.tipo == 'opcion' else ()


@dataclass(frozen=True)
class Modulo:
    clave: str
    hoja: str
    titulo: str
    ayuda: str
    columnas: tuple[Columna, ...]
    orden_carga: int               # dependencias: menor se carga primero
    tipo_planilla: str             # valor de cargas.tipo_planilla

    @property
    def etiquetas(self):
        return [c.etiqueta for c in self.columnas]

    def columna(self, clave: str) -> Columna:
        return next(c for c in self.columnas if c.clave == clave)


COMPRAS = Modulo(
    clave='compras', hoja='Compras', titulo='Compras (boletas, facturas y su detalle)',
    ayuda=('Una fila por cada producto del documento. Las filas con el mismo proveedor, tipo y '
           'N° Boleta/Factura forman una sola compra. La recepción se asume completa si '
           '"Cantidad recibida" queda vacía.'),
    orden_carga=3, tipo_planilla='COMPRAS',
    columnas=(
        Columna('rut_proveedor', 'Proveedor', 'lista', True, 34, 'Elige de la lista. Si es nuevo, agrégalo primero en la hoja Proveedores.', lista='proveedores'),
        Columna('tipo_documento', 'Tipo de documento', 'opcion', True, 18, 'Factura: precios NETOS. Boleta: precios CON IVA. Sin documento: feria, verdulería.', lista='tipos_documento'),
        Columna('folio', 'N° Boleta/Factura', 'n_documento', False, 20, 'Obligatorio salvo "Sin documento" (se genera solo: SD-AAAAMMDD-n).', largo=30),
        Columna('fecha_emision', 'Fecha de emisión', 'fecha', True, 15, 'dd-mm-aaaa'),
        Columna('fecha_vencimiento', 'Fecha de vencimiento', 'fecha', False, 15, 'Hasta cuándo hay plazo para pagar. Opcional; no puede ser anterior a la emisión.'),
        Columna('estado_pago', 'Estado de pago', 'opcion', False, 14, 'Pendiente (por defecto) o Pagado.', lista='estados_pago'),
        Columna('fecha_pago', 'Fecha de pago', 'fecha', False, 15, 'Cuándo se pagó. Solo si está Pagado; vacía = la fecha de emisión.'),
        Columna('medio_pago', 'Medio de pago', 'lista', False, 16, 'Elige de la lista (se administra en Configuración).', lista='medios_pago'),
        Columna('precios_con_iva', '¿Precios incluyen IVA?', 'opcion', False, 13,
                'Vacío = según el tipo: Factura/Guía No (precios netos), Boleta Sí. Cámbialo a Sí solo si la '
                'factura muestra los precios con IVA incluido: se convierten a neto al cargar.', lista='si_no'),
        Columna('total_documento', 'Total del documento', 'numero', False, 14,
                'Opcional: el total que dice la boleta/factura. Si no coincide con lo calculado (±$10), se avisa '
                '(sirve para detectar precios mal digitados).', rango='no_negativo'),
        Columna('ingrediente', 'Ingrediente', 'lista', True, 26, 'Elige de la lista. Si es nuevo, agrégalo primero en la hoja Ingredientes.', lista='ingredientes'),
        Columna('cod_unidad', 'Unidad de compra', 'lista', True, 10,
                'Como COBRA el proveedor (lo que dice la boleta): por kilo → KG, aunque llegue en bolsas; '
                'por saco → SACO (el ingrediente necesita su equivalencia).', lista='unidades'),
        Columna('cantidad_facturada', 'Cantidad facturada', 'numero', True, 12, 'Lo que dice el documento.', rango='positivo'),
        Columna('precio_unitario', 'Precio unitario', 'numero', True, 14, 'Precio de 1 unidad de compra (1 KG, 1 SACO…). Neto si es Factura/Guía; con IVA si es Boleta.', rango='no_negativo'),
        Columna('cantidad_recibida', 'Cantidad recibida', 'numero', False, 12, 'Solo si llegó distinto a lo facturado (ej. faltaron 5 kg).', rango='no_negativo'),
        Columna('observacion', 'Observación', 'texto', False, 30, 'Ej. "llegaron 3 kg en mal estado".', largo=500),
    ),
)

INGREDIENTES = Modulo(
    clave='ingredientes', hoja='Ingredientes', titulo='Ingredientes (catálogo de inventario)',
    ayuda=('Una fila por ingrediente nuevo; el código se asigna solo. Un nombre que ya existe se '
           'rechaza (para corregirlo, edítalo en la app). Las columnas de envase solo se llenan si el '
           'proveedor cobra por saco, caja o malla.'),
    orden_carga=2, tipo_planilla='INGREDIENTES',
    columnas=(
        Columna('nombre', 'Nombre', 'texto', True, 28, 'Ej. Cebolla morada.', largo=100),
        Columna('categoria', 'Categoría', 'lista', False, 18, 'Elige de la lista (se administra en Inventario → Categorías).', lista='categorias'),
        Columna('cod_unidad', 'Unidad de stock', 'lista', True, 10, 'En qué se controla el stock y se escriben las recetas: KG, L, UN…', lista='unidades'),
        Columna('stock_minimo', 'Stock mínimo', 'numero', False, 12, 'En la unidad de stock. Vacío = 0.', rango='no_negativo'),
        Columna('es_elaborado', '¿Se prepara en cocina? (Sí/No)', 'opcion', False, 15,
                'Sí solo para preparaciones propias que se guardan y se usan en otros platos (salsas, masas, '
                'caldos). Lo que se compra listo, como las bebidas, va en No. Vacío = No.', lista='si_no', defecto='No'),
        Columna('envase', 'Envase de compra (opcional)', 'lista', False, 15,
                'Solo si el proveedor COBRA por envase (saco, caja, malla). Si cobra por kilo, aunque '
                'llegue en bolsas, déjalo vacío.', lista='unidades'),
        Columna('contenido_envase', 'Contenido de 1 envase (en unidad de stock)', 'numero', False, 16,
                'Cuánto trae 1 envase, en la unidad de stock. Ej.: saco de papas ≈ 20 KG → 20. Si el peso '
                'varía, usa el promedio: el conteo físico corrige la diferencia.', rango='positivo'),
    ),
)

PROVEEDORES = Modulo(
    clave='proveedores', hoja='Proveedores', titulo='Proveedores',
    ayuda='Una fila por proveedor nuevo. Un RUT que ya existe se rechaza (para corregirlo, edítalo en la app).',
    orden_carga=1, tipo_planilla='PROVEEDORES',
    columnas=(
        Columna('rut_proveedor', 'RUT', 'rut', True, 15, 'Ej. 76.123.456-7', largo=12),
        Columna('nombre', 'Nombre o razón social', 'texto', True, 30, largo=120),
        Columna('giro', 'Giro (actividad según SII)', 'texto', False, 26, 'Opcional. Ej. "Venta al por mayor de carnes".', largo=120),
        Columna('contacto', 'Persona de contacto', 'texto', False, 20, 'Con quién se coordinan los pedidos (ej. el vendedor).', largo=100),
        Columna('telefono', 'Teléfono', 'texto', False, 15, largo=20),
        Columna('email', 'Correo', 'texto', False, 24, largo=120),
        Columna('direccion', 'Dirección', 'texto', False, 30, largo=150),
    ),
)

# Orden de las hojas = orden de los módulos de la app
MODULOS: dict[str, Modulo] = {m.clave: m for m in (COMPRAS, INGREDIENTES, PROVEEDORES)}
NOMBRES = {'compras': 'Compras', 'ingredientes': 'Inventario / Ingredientes', 'proveedores': 'Proveedores'}
DONDE_SE_AGREGA = {
    'proveedores': 'agrégalo en la hoja Proveedores', 'ingredientes': 'agrégalo en la hoja Ingredientes',
    'medios_pago': 'se agregan en Configuración', 'categorias': 'se agregan en Inventario → Categorías',
    'unidades': 'los envases se agregan en Configuración',
}


def clave(texto) -> str:
    """Minúsculas, sin tildes ni espacios extra (para comparar nombres)."""
    t = unicodedata.normalize('NFKD', str(texto or ''))
    t = ''.join(c for c in t if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', t).strip().lower()


def etiqueta_proveedor(rut: str, nombre: str) -> str:
    return f'{rut} · {nombre}'


# ---------------------------------------------------------------- Catálogos de la base
@dataclass
class Listas:
    """Lo que ya existe en la base: listas desplegables y datos para revisar."""
    proveedores: list[str] = field(default_factory=list)       # activos, "RUT · Nombre"
    ingredientes: list[str] = field(default_factory=list)      # activos que se compran
    unidades: list[str] = field(default_factory=list)
    categorias: list[str] = field(default_factory=list)
    medios_pago: list[str] = field(default_factory=list)       # activos
    unidad_tipo: dict = field(default_factory=dict)            # KG → masa
    ruts: dict = field(default_factory=dict)                   # rut → activo (todos)
    ing_info: dict = field(default_factory=dict)               # clave nombre → {nombre, unidad, activo, con_receta}
    conversiones: set = field(default_factory=set)             # (clave nombre, unidad)
    boletas: set = field(default_factory=set)                  # (rut, tipo, folio)
    ultimo_precio: dict = field(default_factory=dict)          # (clave nombre, unidad) → precio de la última compra
    vendedores: dict = field(default_factory=dict)             # clave nombre → {rut de quienes ya vendieron ese ingrediente}
    iva: float = 0.19                                          # parametros.IVA

    def valores(self, nombre: str) -> list[str]:
        return FIJAS.get(nombre) or list(getattr(self, nombre, []) or [])


def cargar_listas(token: str) -> Listas:
    from src import db
    prov = db.select(token, 'proveedores', ['rut_proveedor', 'nombre', 'activo'], order='nombre')
    ing = db.select(token, 'ingredientes', ['cod_ingrediente', 'nombre', 'cod_unidad', 'activo', 'cod_receta'], order='nombre')
    uni = db.select(token, 'unidades_medida', ['cod_unidad', 'tipo'], order='cod_unidad')
    cat = db.select(token, 'categorias_ingrediente', ['nombre'], order='nombre')
    med = db.select(token, 'medios_pago', ['nombre', 'activo'], order='nombre')
    conv = db.select(token, 'conversiones_ingrediente', ['cod_ingrediente', 'cod_unidad'])
    bol = db.select(token, 'compras', ['rut_proveedor', 'tipo_documento', 'folio'])
    par = db.select(token, 'parametros', ['clave', 'valor'], filters={'clave': 'eq.IVA'})
    hist = db.select(token, 'compra_detalle', ['id_compra', 'cod_ingrediente', 'cod_unidad', 'precio_unitario'])
    cab = db.select(token, 'compras', ['id_compra', 'rut_proveedor'])
    activos = prov.loc[prov.activo.astype(bool)]
    ing_activos = ing.loc[ing.activo.astype(bool) & ing.cod_receta.isna()]
    nombre_de = dict(zip(ing.cod_ingrediente, ing.nombre))
    ultimo_precio, vendedores = {}, {}
    if not hist.empty:
        hist = hist.merge(cab, on='id_compra', how='left').sort_values('id_compra')
        for r in hist.itertuples():
            k = clave(nombre_de.get(r.cod_ingrediente))
            ultimo_precio[(k, r.cod_unidad)] = float(r.precio_unitario)
            vendedores.setdefault(k, set()).add(r.rut_proveedor)
    return Listas(
        proveedores=[etiqueta_proveedor(r.rut_proveedor, r.nombre) for r in activos.itertuples()],
        ingredientes=list(ing_activos.nombre),
        unidades=list(uni.cod_unidad),
        categorias=list(cat.nombre),
        medios_pago=list(med.loc[med.activo.astype(bool)].nombre),
        unidad_tipo=dict(zip(uni.cod_unidad, uni.tipo)),
        ruts=dict(zip(prov.rut_proveedor, prov.activo.astype(bool))),
        ing_info={clave(r.nombre): {'cod': r.cod_ingrediente, 'nombre': r.nombre, 'unidad': r.cod_unidad,
                                    'activo': bool(r.activo),
                                    'con_receta': isinstance(r.cod_receta, str) and bool(r.cod_receta)}
                  for r in ing.itertuples()},
        conversiones={(clave(nombre_de.get(r.cod_ingrediente)), r.cod_unidad) for r in conv.itertuples()},
        boletas={(r.rut_proveedor, r.tipo_documento, str(r.folio)) for r in bol.itertuples()},
        iva=float(par.valor.iloc[0]) if not par.empty else 0.19,
        ultimo_precio=ultimo_precio, vendedores=vendedores,
    )


def vacio(modulo: str) -> pd.DataFrame:
    return pd.DataFrame(columns=[c.clave for c in MODULOS[modulo].columnas])


# ---------------------------------------------------------------- Generar Excel
_ROJO, _GRIS = 'B62F46', '74676C'
_BORDE = Border(bottom=Side(style='thin', color='E9E2E5'))
_ULTIMA = PRIMERA_FILA + FILAS_CON_LISTAS - 1


def _vacio(v) -> bool:
    """None, NaN, NaT (fecha vacía de la grilla) o texto en blanco."""
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _valor_excel(col: Columna, v, listas: Listas):
    if _vacio(v):
        return None
    if col.tipo == 'fecha':
        f = pd.to_datetime(v, errors='coerce', dayfirst=True)
        return None if pd.isna(f) else f.date()
    if col.tipo == 'numero':
        n = pd.to_numeric(v, errors='coerce')
        return v if pd.isna(n) else float(n)
    if col.lista == 'proveedores':                 # RUT suelto → "RUT · Nombre" de la lista
        rut = normalizar_rut(str(v).split('·')[0])
        return next((p for p in listas.proveedores if p.startswith(rut + ' ·')), str(v))
    return str(v)


def generar_excel(modulos: list[str], datos: dict[str, pd.DataFrame] | None = None,
                  listas: Listas | None = None) -> bytes:
    datos, listas = datos or {}, listas or Listas()
    orden = [m for m in MODULOS if m in modulos]
    wb = Workbook()
    _hoja_instrucciones(wb.active, [MODULOS[m] for m in orden])
    nombres = _hoja_listas(wb, orden, listas)
    for m in orden:
        _hoja_modulo(wb.create_sheet(MODULOS[m].hoja), MODULOS[m], datos.get(m), nombres, listas)
    wb.move_sheet('Listas', offset=len(orden))     # al final
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _hoja_listas(wb, orden: list[str], listas: Listas) -> dict[str, str]:
    """Hoja oculta con las listas. Proveedores e ingredientes incluyen, además de los de
    la base, los que se escriban en sus hojas del mismo archivo (fórmulas). Devuelve
    {lista: nombre definido} para las validaciones."""
    ws = wb.create_sheet('Listas')
    nombres = {}
    usadas = sorted({c.lista for m in orden for c in MODULOS[m].columnas if c.lista})
    for i, lista in enumerate(usadas, start=1):
        letra = get_column_letter(i)
        ws.cell(1, i, lista)
        valores = listas.valores(lista)
        for j, v in enumerate(valores, start=2):
            ws.cell(j, i, v)
        fila = len(valores) + 2
        hoja_nuevos = {'proveedores': 'proveedores', 'ingredientes': 'ingredientes'}.get(lista)
        if hoja_nuevos in orden:
            h = MODULOS[hoja_nuevos].hoja
            for k in range(PRIMERA_FILA, _ULTIMA + 1):
                if lista == 'proveedores':
                    f = f'=IF({h}!$A{k}="","",{h}!$A{k}&" · "&{h}!$B{k})'
                else:
                    f = f'=IF({h}!$A{k}="","",{h}!$A{k})'
                ws.cell(fila, i, f)
                fila += 1
        alto = max(fila - 2, 1)
        nombre = f'lista_{lista}'
        # Alto dinámico: solo las celdas con texto (los nuevos vacíos no aparecen)
        wb.defined_names[nombre] = DefinedName(
            nombre, attr_text=f'OFFSET(Listas!${letra}$2,0,0,MAX(1,COUNTIF(Listas!${letra}$2:${letra}${alto + 1},"?*")),1)')
        nombres[lista] = nombre
    ws.sheet_state = 'hidden'
    return nombres


def _hoja_instrucciones(ws, modulos):
    ws.title = 'Instrucciones'
    ws['A1'] = 'Gestor CSP · Plantilla de carga'
    ws['A1'].font = Font(bold=True, size=14, color=_ROJO)
    filas = [
        'Cómo usarla:',
        '1. Completa solo las hojas que necesites; las demás pueden quedar vacías.',
        '2. Las columnas con * son obligatorias. No cambies los encabezados (fila 3).',
        '3. Las columnas con lista solo aceptan valores de la lista. Si un proveedor o ingrediente es '
        'nuevo, agrégalo primero en su hoja (Proveedores / Ingredientes) y aparecerá en la lista de Compras.',
        '   Medios de pago, categorías y envases se administran en la app (Configuración e Inventario).',
        '4. Fechas en formato dd-mm-aaaa. Números sin el signo $.',
        '5. Al seleccionar una celda verás una ayuda; si escribes un valor no válido, Excel te avisará.',
        '6. Sube el archivo en Importación de datos: se revisa todo antes de cargar y, si hay '
        'errores, no se carga nada.',
        '7. Esta plantilla solo crea registros nuevos. Para corregir uno existente, edítalo en la app.',
        '',
        'Hojas incluidas:',
    ] + [f'• {m.hoja}: {m.ayuda}' for m in modulos] + [
        '',
        'Unidades: KG kilogramo · G gramo · L litro · ML mililitro · UN unidad · CDA cucharada · '
        'CDTA cucharadita. Los envases (CAJA, SACO, BAND bandeja, PAQ paquete…) necesitan saber '
        'cuánto trae cada uno de cada ingrediente (Inventario → Equivalencias).',
        '',
        'Ejemplos de compras (regla: se registra como COBRA el proveedor, según la boleta o factura):',
        '• Ají amarillo, el proveedor cobra por kilo (aunque lleguen 10 bolsas de 1 kg): Unidad de compra '
        'KG, cantidad 10, precio de 1 KG. El ingrediente no necesita envase.',
        '• Papas, el proveedor cobra por saco (cada saco trae unos 20 kg): el ingrediente Papa (unidad de '
        'stock KG) lleva Envase de compra SACO y Contenido 20. En Compras: Unidad SACO, cantidad 2, precio '
        'de 1 saco → el stock sube 40 KG.',
        '• Si el peso del saco varía, usa el promedio real (ej. 22). El conteo físico de inventario corrige '
        'la diferencia; la equivalencia se puede cambiar en Inventario → Equivalencias.',
        '• Si una boleta trae el peso exacto (ej. 41,5 kg de papas), regístrala en KG: es más preciso y '
        'puede convivir con las compras por saco.',
        '• ¿Se prepara en cocina?: Sí solo para preparaciones propias (salsa huancaína, masas, caldos). '
        'Las bebidas y todo lo que se compra listo van en No.',
    ]
    for i, texto in enumerate(filas, start=3):
        ws.cell(i, 1, texto).alignment = Alignment(wrap_text=True, vertical='top')
    ws['A3'].font = Font(bold=True)
    for titulo in ('Hojas incluidas:', 'Ejemplos de compras (regla: se registra como COBRA el proveedor, según la boleta o factura):'):
        ws.cell(3 + filas.index(titulo), 1).font = Font(bold=True)
    ws.column_dimensions['A'].width = 120


def _validacion(col: Columna, letra: str, modulo: Modulo, nombres: dict) -> DataValidation | None:
    rango_txt = {'positivo': 'mayor que 0', 'no_negativo': '0 o más'}
    if col.lista and col.lista in nombres:
        dv = DataValidation(type='list', formula1=nombres[col.lista], allow_blank=True)
        donde = DONDE_SE_AGREGA.get(col.lista)
        dv.error = 'Elige un valor de la lista.' + (f' Si no está, {donde}.' if donde else '')
    elif col.clave == 'fecha_vencimiento':
        emision = get_column_letter(modulo.etiquetas.index(COMPRAS.columna('fecha_emision').etiqueta) + 1)
        dv = DataValidation(type='custom', allow_blank=True,
                            formula1=f'AND(ISNUMBER({letra}{PRIMERA_FILA}),{letra}{PRIMERA_FILA}>={emision}{PRIMERA_FILA})')
        dv.error = 'Escribe una fecha (dd-mm-aaaa) igual o posterior a la emisión.'
    elif col.tipo == 'fecha':
        dv = DataValidation(type='date', operator='between', allow_blank=True,
                            formula1='DATE(2000,1,1)', formula2='DATE(2100,12,31)')
        dv.error = 'Escribe una fecha válida (dd-mm-aaaa).'
    elif col.tipo == 'numero':
        dv = DataValidation(type='decimal', allow_blank=True, formula1='0',
                            operator='greaterThan' if col.rango == 'positivo' else 'greaterThanOrEqual')
        dv.error = f'Escribe un número {rango_txt.get(col.rango, "")}, sin $ ni letras.'.replace('  ', ' ')
    elif col.largo:
        dv = DataValidation(type='textLength', operator='lessThanOrEqual', formula1=str(col.largo), allow_blank=True)
        dv.error = f'Máximo {col.largo} caracteres.'
    else:
        return None
    dv.errorTitle = (col.etiqueta if len(col.etiqueta) <= 32 else col.etiqueta.split(' (')[0])[:32]
    dv.showErrorMessage = True
    if col.ayuda:
        titulo = col.etiqueta if len(col.etiqueta) <= 32 else col.etiqueta.split(' (')[0][:32]
        dv.promptTitle, dv.prompt, dv.showInputMessage = titulo, col.ayuda[:250], True
    dv.add(f'{letra}{PRIMERA_FILA}:{letra}{_ULTIMA}')
    return dv


def _hoja_modulo(ws, modulo: Modulo, df: pd.DataFrame | None, nombres: dict, listas: Listas):
    n = len(modulo.columnas)
    ws.cell(FILA_TITULO, 1, modulo.titulo).font = Font(bold=True, size=13, color=_ROJO)
    ws.cell(FILA_AYUDA, 1, modulo.ayuda).font = Font(italic=True, size=9, color=_GRIS)
    ws.merge_cells(start_row=FILA_AYUDA, start_column=1, end_row=FILA_AYUDA, end_column=n)
    ws.cell(FILA_AYUDA, 1).alignment = Alignment(wrap_text=True, vertical='top')
    ws.row_dimensions[FILA_AYUDA].height = 30

    for j, col in enumerate(modulo.columnas, start=1):
        celda = ws.cell(FILA_ENCABEZADO, j, col.etiqueta + (' *' if col.obligatoria else ''))
        celda.font = Font(bold=True, color='FFFFFF')
        celda.fill = PatternFill('solid', fgColor=_ROJO)
        celda.alignment = Alignment(wrap_text=True, vertical='center')
        if col.ayuda:
            celda.comment = Comment(col.ayuda, 'Gestor CSP', width=260, height=90)
        letra = get_column_letter(j)
        ws.column_dimensions[letra].width = col.ancho
        formato = {'fecha': 'DD-MM-YYYY', 'n_documento': '@', 'rut': '@', 'numero': '#,##0.###'}.get(col.tipo)
        if formato:
            for fila in range(PRIMERA_FILA, _ULTIMA + 1):
                ws.cell(fila, j).number_format = formato
        dv = _validacion(col, letra, modulo, nombres)
        if dv:
            ws.add_data_validation(dv)
    ws.row_dimensions[FILA_ENCABEZADO].height = 32
    ws.freeze_panes = ws.cell(PRIMERA_FILA, 1)

    if df is not None and not df.empty:
        for i, (_, fila) in enumerate(df.iterrows()):
            for j, col in enumerate(modulo.columnas, start=1):
                celda = ws.cell(PRIMERA_FILA + i, j, _valor_excel(col, fila.get(col.clave), listas))
                celda.border = _BORDE


# ---------------------------------------------------------------- Leer Excel
def _limpia(v) -> str:
    return re.sub(r'\s+', ' ', str(v or '')).replace('*', '').strip().lower()


def leer_excel(contenido: bytes) -> dict[str, pd.DataFrame]:
    """Devuelve {modulo: DataFrame con columnas = claves + '_fila'} de las hojas con datos.
    Lanza ValueError si el archivo no es una plantilla reconocible."""
    try:
        wb = load_workbook(BytesIO(contenido), data_only=True, read_only=True)
    except Exception as e:  # noqa: BLE001
        raise ValueError('No se pudo abrir el archivo. ¿Es un Excel (.xlsx)?') from e
    por_hoja = {_limpia(m.hoja): m for m in MODULOS.values()}
    hojas_plantilla = [n for n in wb.sheetnames if _limpia(n) in por_hoja]
    salida = {}
    for ws in wb.worksheets:
        modulo = por_hoja.get(_limpia(ws.title))
        if not modulo:
            continue
        filas = list(ws.iter_rows(values_only=True))
        enc_idx, mapa = _buscar_encabezado(filas, modulo)
        if enc_idx is None:
            raise ValueError(f'Hoja {ws.title}: no se encontraron los encabezados de la plantilla '
                             '(no modifiques la fila de encabezados).')
        registros = []
        for i, fila in enumerate(filas[enc_idx + 1:], start=enc_idx + 2):
            valores = {c: (fila[j] if j < len(fila) else None) for c, j in mapa.items()}
            if all(_vacio(v) for v in valores.values()):
                continue
            registros.append({**valores, '_fila': i})
        if registros:
            df = pd.DataFrame(registros)
            for c in modulo.columnas:
                if c.clave not in df:
                    df[c.clave] = None
            salida[modulo.clave] = df[[c.clave for c in modulo.columnas] + ['_fila']]
    wb.close()
    if not hojas_plantilla:
        raise ValueError('El archivo no tiene hojas de la plantilla (Compras, Ingredientes o Proveedores).')
    return salida


def _buscar_encabezado(filas, modulo: Modulo):
    etiquetas = {_limpia(c.etiqueta): c.clave for c in modulo.columnas}
    obligatorias = {c.clave for c in modulo.columnas if c.obligatoria}
    for idx, fila in enumerate(filas[:10]):
        mapa = {etiquetas[_limpia(v)]: j for j, v in enumerate(fila or ()) if _limpia(v) in etiquetas}
        if obligatorias <= set(mapa):
            return idx, mapa
    return None, None


# ---------------------------------------------------------------- Formato de cada celda
def _texto(v) -> str:
    if _vacio(v):
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))                       # N° leído como número: 1520.0 → 1520
    return re.sub(r'\s+', ' ', str(v)).strip()


def a_numero(v):
    """'1.234,5' / '1234.5' / 1234.5 → float; None si vacío; NaN si no es número."""
    if _vacio(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace('$', '').replace(' ', '')
    if ',' in s:
        s = s.replace('.', '').replace(',', '.')
    elif s.count('.') > 1 or re.fullmatch(r'\d{1,3}(\.\d{3})+', s):
        s = s.replace('.', '')                   # separador de miles: 12.500
    try:
        return float(s)
    except ValueError:
        return float('nan')


def a_fecha(v):
    if _vacio(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    f = pd.to_datetime(str(v).strip(), errors='coerce', dayfirst=True)
    return pd.NaT if pd.isna(f) else f.date()


def _error(errores, modulo, fila, columna, mensaje):
    errores.append({'hoja': MODULOS[modulo].hoja, 'fila': int(fila),
                    'columna': MODULOS[modulo].columna(columna).etiqueta if columna else '',
                    'mensaje': mensaje})


def normalizar(modulo: str, df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Convierte los valores de la planilla al formato de la base y revisa lo que se
    puede revisar sin consultarla. Devuelve (datos normalizados, errores)."""
    m = MODULOS[modulo]
    errores: list[dict] = []
    df = df.copy()
    if '_fila' not in df:
        df['_fila'] = range(PRIMERA_FILA, PRIMERA_FILA + len(df))
    out = pd.DataFrame({'_fila': df['_fila'].astype(int)})

    for col in m.columnas:
        valores = df[col.clave] if col.clave in df else pd.Series([None] * len(df), index=df.index)
        resultado = []
        for fila, v in zip(df['_fila'], valores):
            texto = _texto(v)
            if col.obligatoria and not texto:
                _error(errores, modulo, fila, col.clave, 'Campo obligatorio.')
                resultado.append(None)
                continue
            if not texto:
                resultado.append(None)
                continue
            if col.largo and len(texto) > col.largo:
                _error(errores, modulo, fila, col.clave, f'Máximo {col.largo} caracteres (tiene {len(texto)}).')
            if col.tipo == 'rut':                  # proveedor nuevo: RUT con dígito verificador correcto
                rut = normalizar_rut(texto)
                if not rut_valido(rut):
                    _error(errores, modulo, fila, col.clave, f'RUT no válido: "{texto}".')
                resultado.append(rut)
            elif col.lista == 'proveedores':       # se revisa contra los registrados (revisar)
                resultado.append(normalizar_rut(texto.split('·')[0]))
            elif col.tipo == 'fecha':
                f = a_fecha(v)
                if f is pd.NaT:
                    _error(errores, modulo, fila, col.clave, f'Fecha no válida: "{texto}" (usa dd-mm-aaaa).')
                    f = None
                resultado.append(f)
            elif col.tipo == 'numero':
                n = a_numero(v)
                if n is not None and pd.isna(n):
                    _error(errores, modulo, fila, col.clave, f'No es un número: "{texto}".')
                    n = None
                elif n is not None and col.rango == 'positivo' and n <= 0:
                    _error(errores, modulo, fila, col.clave, 'Debe ser mayor que 0.')
                elif n is not None and col.rango == 'no_negativo' and n < 0:
                    _error(errores, modulo, fila, col.clave, 'No puede ser negativo.')
                resultado.append(n)
            elif col.opciones:
                elegido = next((o for o in col.opciones if clave(o) == clave(texto)), None)
                if elegido is None:
                    _error(errores, modulo, fila, col.clave,
                           f'"{texto}" no es válido. Usa: {", ".join(col.opciones)}.')
                resultado.append(elegido)
            elif col.lista == 'unidades':
                resultado.append(texto.upper())
            else:
                resultado.append(texto)
        out[col.clave] = resultado

    if modulo == 'compras':
        _reglas_compras(out, errores)
    elif modulo == 'ingredientes':
        out['es_elaborado'] = out['es_elaborado'].map(lambda x: SI_NO.get(x, False) if x else False).astype(bool)
        out['stock_minimo'] = pd.to_numeric(out['stock_minimo'], errors='coerce').fillna(0)
        _duplicados(out, errores, modulo, 'nombre', 'Ingrediente repetido en la hoja')
        for r in out.to_dict('records'):
            tiene_contenido = not _vacio(r['contenido_envase'])
            if r['envase'] and not tiene_contenido:
                _error(errores, modulo, r['_fila'], 'contenido_envase', f'Indica cuánto trae 1 {r["envase"]}.')
            if tiene_contenido and not r['envase']:
                _error(errores, modulo, r['_fila'], 'envase', 'Indica en qué envase se compra.')
            if r['envase'] and r['envase'] == r['cod_unidad']:
                _error(errores, modulo, r['_fila'], 'envase', 'El envase debe ser distinto a la unidad de stock.')
    elif modulo == 'proveedores':
        _duplicados(out, errores, modulo, 'rut_proveedor', 'RUT repetido en la hoja')
        for fila, mail in zip(out['_fila'], out['email']):
            if mail and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', mail):
                _error(errores, modulo, fila, 'email', f'Correo no válido: "{mail}".')
    return out, errores


def _duplicados(out, errores, modulo, col, texto):
    serie = out[col].dropna()
    if serie.empty:
        return
    claves = serie.map(clave)
    for fila, k, original in zip(out.loc[serie.index, '_fila'], claves, serie):
        if (claves == k).sum() > 1:
            _error(errores, modulo, fila, col, f'{texto}: "{original}".')


TIPOS_CON_IVA = ('FACTURA', 'GUIA_DESPACHO', 'BOLETA')    # SIN_DOCUMENTO y OTRO: sin desglose de IVA


def iva_incluido(tipo: str | None, elegido: bool | None) -> bool | None:
    """¿Los precios escritos incluyen IVA? Por defecto según el tipo; None si el tipo no lleva IVA."""
    if tipo not in TIPOS_CON_IVA:
        return None
    if tipo == 'BOLETA':
        return True
    return bool(elegido) if elegido is not None else False


def _peso(x) -> int:
    """Redondeo a pesos igual que la base (mitad hacia arriba)."""
    return int((x if isinstance(x, Decimal) else Decimal(str(x))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _dec(x) -> Decimal:
    return Decimal(str(float(x)))


def precio_a_guardar(tipo: str | None, con_iva: bool | None, precio, iva: float):
    """Factura/Guía con precios con IVA → neto (la base guarda netos para esos tipos)."""
    if precio is None or _vacio(precio):
        return precio
    if tipo in ('FACTURA', 'GUIA_DESPACHO') and con_iva:
        return float((_dec(precio) / (1 + _dec(iva))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    return precio


def calcular_total(tipo: str | None, con_iva: bool | None, lineas: list[tuple], iva: float) -> dict:
    """Neto, IVA y total de un documento a partir de (cantidad facturada, precio escrito),
    con la misma fórmula que recalcular_compra() de la base."""
    # Aritmética exacta (Decimal), como NUMERIC en la base: con float puede diferir en $1
    # y redondeando como las columnas: cantidad 3 decimales, precio 2, subtotal de cada línea 2.
    def q(x, d):
        return x.quantize(Decimal(d), rounding=ROUND_HALF_UP)
    suma = sum((q(q(_dec(c), '0.001') * q(_dec(precio_a_guardar(tipo, con_iva, p, iva)), '0.01'), '0.01')
                for c, p in lineas if not _vacio(c) and not _vacio(p)), Decimal(0))
    tasa = _dec(iva)
    if tipo in ('FACTURA', 'GUIA_DESPACHO'):
        neto = _peso(suma)
        total = neto + _peso(suma * tasa)
    elif tipo == 'BOLETA':
        total = _peso(suma)
        neto = _peso(Decimal(total) / (1 + tasa))
    else:
        total = neto = _peso(suma)
    return {'neto': neto, 'iva': total - neto, 'total': total}


def totales(compras: pd.DataFrame, iva: float) -> pd.DataFrame:
    """Una fila por documento (de compras normalizadas): neto, IVA, total calculado y el del documento."""
    filas = []
    for _, g in compras.groupby('_boleta', sort=False):
        r = g.iloc[0]
        t = calcular_total(r['tipo_documento'], r['precios_con_iva'],
                           list(zip(g['cantidad_facturada'], g['precio_unitario'])), iva)
        doc = r.get('total_documento')
        filas.append({'_boleta': r['_boleta'], '_fila': int(r['_fila']), 'rut_proveedor': r['rut_proveedor'],
                      'tipo_documento': r['tipo_documento'], 'folio': r['folio'] or '(automático)',
                      'productos': len(g), **t, 'total_documento': None if _vacio(doc) else doc,
                      'diferencia': None if _vacio(doc) else _peso(_dec(t['total']) - _dec(doc))})
    return pd.DataFrame(filas)


def _reglas_compras(out, errores):
    out['tipo_documento'] = out['tipo_documento'].map(lambda x: TIPOS_DOCUMENTO.get(x) if x else None)
    out['estado_pago'] = out['estado_pago'].map(lambda x: ESTADOS_PAGO.get(x) if x else 'PENDIENTE')
    for i, r in zip(out.index, out.to_dict('records')):
        fila = r['_fila']
        elegido = SI_NO.get(r['precios_con_iva']) if r['precios_con_iva'] else None
        if r['tipo_documento'] == 'BOLETA' and elegido is False:
            _error(errores, 'compras', fila, 'precios_con_iva', 'Las boletas siempre muestran los precios con IVA.')
        out.at[i, 'precios_con_iva'] = iva_incluido(r['tipo_documento'], elegido)
        if r['tipo_documento'] and r['tipo_documento'] != 'SIN_DOCUMENTO' and not r['folio']:
            _error(errores, 'compras', fila, 'folio', 'Falta el N° Boleta/Factura (solo "Sin documento" puede ir vacío).')
        if r['estado_pago'] == 'PAGADO' and not r['fecha_pago']:
            out.at[i, 'fecha_pago'] = r['fecha_emision']          # igual que la base
        if r['estado_pago'] == 'PENDIENTE' and r['fecha_pago']:
            _error(errores, 'compras', fila, 'fecha_pago', 'Hay fecha de pago pero el estado es Pendiente: marca Pagado o borra la fecha.')
        if r['fecha_vencimiento'] and r['fecha_emision'] and r['fecha_vencimiento'] < r['fecha_emision']:
            _error(errores, 'compras', fila, 'fecha_vencimiento', 'El vencimiento es anterior a la emisión.')

    # Boleta = proveedor + tipo + N°. Sin documento y sin N°: una por proveedor y día.
    out['_boleta'] = [
        f"{r['rut_proveedor']}|{r['tipo_documento']}|{r['folio'] or ('SD@' + str(r['fecha_emision']))}"
        for r in out.to_dict('records')]
    cabecera = ['fecha_emision', 'fecha_vencimiento', 'estado_pago', 'fecha_pago', 'medio_pago',
                'precios_con_iva', 'total_documento']
    for _, grupo in out.groupby('_boleta', sort=False):
        if len(grupo) < 2:
            continue
        for c in cabecera:
            distintos = {str(v) for v in grupo[c] if not _vacio(v)}
            if len(distintos) > 1:
                _error(errores, 'compras', grupo['_fila'].iloc[1], c,
                       f'La misma boleta tiene valores distintos en "{COMPRAS.columna(c).etiqueta}": '
                       + ', '.join(sorted(distintos)) + '.')
        ing = grupo['ingrediente'].dropna().map(clave)
        for fila, nombre in zip(grupo.loc[ing.index, '_fila'], ing):
            if (ing == nombre).sum() > 1:
                _error(errores, 'compras', fila, 'ingrediente',
                       f'"{nombre}" aparece dos veces en la misma boleta: súmalo en una sola línea.')


# ---------------------------------------------------------------- Revisión contra la base y entre hojas
def _en_lista(valor, opciones):
    """Valor de la lista escrito igual salvo mayúsculas/tildes → el de la lista; None si no está."""
    return next((o for o in opciones if clave(o) == clave(valor)), None)


def revisar(datos: dict[str, pd.DataFrame], listas: Listas) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    """Normaliza cada hoja y la revisa contra los catálogos de la base y contra las
    otras hojas del mismo archivo. Devuelve (datos normalizados, errores)."""
    norm, errores = {}, []
    for m in [m for m in MODULOS if m in datos and not datos[m].empty]:
        norm[m], errs = normalizar(m, datos[m])
        errores += errs

    # Lo nuevo que trae el mismo archivo
    prov_nuevos = set(norm['proveedores'].rut_proveedor.dropna()) if 'proveedores' in norm else set()
    ing_nuevos = {}
    if 'ingredientes' in norm:
        for r in norm['ingredientes'].to_dict('records'):
            if r['nombre']:
                ing_nuevos[clave(r['nombre'])] = r

    if 'proveedores' in norm:
        for r in norm['proveedores'].to_dict('records'):
            if r['rut_proveedor'] in listas.ruts:
                _error(errores, 'proveedores', r['_fila'], 'rut_proveedor',
                       'Este proveedor ya existe en el sistema (para corregirlo, edítalo en la app).')

    if 'ingredientes' in norm:
        df = norm['ingredientes']
        for i, r in zip(df.index, df.to_dict('records')):
            f = r['_fila']
            if r['nombre'] and clave(r['nombre']) in listas.ing_info:
                _error(errores, 'ingredientes', f, 'nombre',
                       'Este ingrediente ya existe en el sistema (para corregirlo, edítalo en la app).')
            if r['categoria']:
                cat = _en_lista(r['categoria'], listas.categorias)
                if cat is None:
                    _error(errores, 'ingredientes', f, 'categoria',
                           f'La categoría "{r["categoria"]}" no existe; {DONDE_SE_AGREGA["categorias"]}.')
                df.at[i, 'categoria'] = cat or r['categoria']
            for c in ('cod_unidad', 'envase'):
                if r[c] and r[c] not in listas.unidad_tipo:
                    _error(errores, 'ingredientes', f, c, f'La unidad "{r[c]}" no existe; {DONDE_SE_AGREGA["unidades"]}.')

    if 'compras' in norm:
        df = norm['compras']
        for i, r in zip(df.index, df.to_dict('records')):
            f = r['_fila']
            rut = r['rut_proveedor']
            if rut and rut not in prov_nuevos:
                if rut not in listas.ruts:
                    _error(errores, 'compras', f, 'rut_proveedor',
                           f'RUT no válido: "{rut}".' if not rut_valido(rut) else
                           f'El proveedor {rut} no está registrado: {DONDE_SE_AGREGA["proveedores"]}.')
                elif not listas.ruts[rut]:
                    _error(errores, 'compras', f, 'rut_proveedor', f'El proveedor {rut} está desactivado.')
            if r['medio_pago']:
                medio = _en_lista(r['medio_pago'], listas.medios_pago)
                if medio is None:
                    _error(errores, 'compras', f, 'medio_pago',
                           f'"{r["medio_pago"]}" no es un medio de pago activo; {DONDE_SE_AGREGA["medios_pago"]}.')
                df.at[i, 'medio_pago'] = medio or r['medio_pago']
            unidad_stock = _revisar_ingrediente(errores, df, i, r, listas, ing_nuevos)
            _revisar_unidad(errores, r, unidad_stock, listas, ing_nuevos)
            _revisar_cantidad_precio(errores, r, listas)
        # Boletas que ya están cargadas
        vistos = set()
        for r in df.to_dict('records'):
            k = (r['rut_proveedor'], r['tipo_documento'], str(r['folio']))
            if r['folio'] and k in listas.boletas and k not in vistos:
                vistos.add(k)
                _error(errores, 'compras', r['_fila'], 'folio',
                       f'Esta boleta ya está cargada (N° {r["folio"]}). Para corregirla, edítala en Compras.')
    if 'compras' in norm:
        for t in totales(norm['compras'], listas.iva).to_dict('records'):
            if t['diferencia'] is not None and abs(t['diferencia']) > 10:
                _error(errores, 'compras', t['_fila'], 'total_documento',
                       f"El total calculado (${t['total']:,}) no coincide con el del documento "
                       f"(${_peso(t['total_documento']):,}): revisa cantidades y precios.".replace(',', '.'))
    errores.sort(key=lambda e: (list(MODULOS).index(next(k for k, m in MODULOS.items() if m.hoja == e['hoja'])), e['fila']))
    return norm, errores


# Topes para detectar errores de digitación (por línea de compra)
PRECIO_MINIMO = 10                 # un precio de $1 es casi seguro un error
CANTIDAD_MAXIMA = {'masa': 1000, 'volumen': 1000, 'unidad': 5000, 'empaque': 500}   # KG, L, UN, envases
FACTOR_PRECIO = 5                  # el precio no puede ser > 5 veces ni < 1/5 del de la última compra
CONFIRMADO = 'confirmado'          # palabra en "Observación" para aceptar una línea inusual a propósito


def _revisar_cantidad_precio(errores, r, listas: Listas) -> None:
    """Cantidades enteras en unidades que no se dividen, cantidades y precios fuera de rango, y proveedor
    que nunca había vendido ese ingrediente. Escribir "confirmado" en Observación acepta lo inusual."""
    f, u = r['_fila'], r['cod_unidad']
    tipo = listas.unidad_tipo.get(u)
    confirmado = CONFIRMADO in clave(r.get('observacion') or '')
    for col in ('cantidad_facturada', 'cantidad_recibida'):
        v = r.get(col)
        if v is None or _vacio(v):
            continue
        if tipo in ('unidad', 'empaque') and float(v) != int(float(v)):
            _error(errores, 'compras', f, col, f'La unidad {u} no se divide: la cantidad debe ser un número entero (escribiste {v}).')
        tope = CANTIDAD_MAXIMA.get(tipo)
        cant = float(v) / (1000 if u in ('G', 'ML') else 1)
        if tope and cant > tope and not confirmado:
            _error(errores, 'compras', f, col, f'Cantidad muy alta ({v} {u}): ¿está bien digitada? Si es correcta, '
                                               f'escribe "{CONFIRMADO}" en Observación.')
    p = r.get('precio_unitario')
    if p is None or _vacio(p) or float(p) <= 0:
        return
    if float(p) < PRECIO_MINIMO:
        _error(errores, 'compras', f, 'precio_unitario',
               f'Precio sospechoso (${float(p):,.0f} por {u}): debe ser al menos ${PRECIO_MINIMO}. Revisa el valor.'.replace(',', '.'))
    k = clave(r['ingrediente'] or '')
    ultimo = listas.ultimo_precio.get((k, u))
    if ultimo and not confirmado and not (ultimo / FACTOR_PRECIO <= float(p) <= ultimo * FACTOR_PRECIO):
        _error(errores, 'compras', f, 'precio_unitario',
               f'El precio (${float(p):,.0f}) es muy distinto al de la última compra (${ultimo:,.0f}). Si es correcto, '
               f'escribe "{CONFIRMADO}" en Observación.'.replace(',', '.'))
    quienes = listas.vendedores.get(k)
    if quienes and r['rut_proveedor'] and r['rut_proveedor'] not in quienes and not confirmado:
        _error(errores, 'compras', f, 'ingrediente',
               f'Este proveedor nunca había vendido "{r["ingrediente"]}". Si es correcto, escribe "{CONFIRMADO}" en Observación.')


def _revisar_ingrediente(errores, df, i, r, listas: Listas, ing_nuevos) -> str | None:
    """Devuelve la unidad de stock del ingrediente (o None si no se pudo identificar)."""
    if not r['ingrediente']:
        return None
    k = clave(r['ingrediente'])
    if k in ing_nuevos:
        df.at[i, 'ingrediente'] = ing_nuevos[k]['nombre']
        return ing_nuevos[k]['cod_unidad']
    info = listas.ing_info.get(k)
    f = r['_fila']
    if info is None:
        _error(errores, 'compras', f, 'ingrediente',
               f'"{r["ingrediente"]}" no está registrado: {DONDE_SE_AGREGA["ingredientes"]}.')
        return None
    if not info['activo']:
        _error(errores, 'compras', f, 'ingrediente', f'"{info["nombre"]}" está desactivado.')
    elif info['con_receta']:
        _error(errores, 'compras', f, 'ingrediente',
               f'"{info["nombre"]}" es un elaborado con receta: se prepara en cocina, no se compra.')
    df.at[i, 'ingrediente'] = info['nombre']
    return info['unidad']


def _revisar_unidad(errores, r, unidad_stock, listas: Listas, ing_nuevos) -> None:
    u, f = r['cod_unidad'], r['_fila']
    if not u:
        return
    if u not in listas.unidad_tipo:
        _error(errores, 'compras', f, 'cod_unidad', f'La unidad "{u}" no existe; {DONDE_SE_AGREGA["unidades"]}.')
        return
    if not unidad_stock or u == unidad_stock:
        return
    t_compra, t_stock = listas.unidad_tipo.get(u), listas.unidad_tipo.get(unidad_stock)
    if t_compra == t_stock and t_compra != 'empaque':
        return                                    # G → KG, ML → L: se convierte solo
    k = clave(r['ingrediente'])
    nuevo = ing_nuevos.get(k)
    if (k, u) in listas.conversiones or (nuevo and nuevo.get('envase') == u and not _vacio(nuevo.get('contenido_envase'))):
        return
    nombre = nuevo['nombre'] if nuevo else r['ingrediente']
    _error(errores, 'compras', f, 'cod_unidad',
           f'Falta saber cuántos {unidad_stock} trae 1 {u} de {nombre}: agrégalo en Inventario → Equivalencias'
           + (' (o en la hoja Ingredientes, columnas de envase).' if nuevo else '.'))
