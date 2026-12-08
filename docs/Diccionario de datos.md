# Diccionario de datos · Gestor CSP

Base de datos PostgreSQL en Supabase (esquema `public`), versión rev13. Generado automáticamente desde la
base implementada: **28 tablas** y **215 columnas**.

**Convenciones:** PK = clave primaria · FK = clave foránea (tabla.columna) · UQ = valor único · "Sí" en *Oblig.* = NOT NULL · las restricciones CHECK son reglas de dominio que la base valida siempre.

Además de las tablas, la base tiene **vistas** de cálculo (stock, consumo teórico, costos, cuentas por pagar) en el esquema `public` y las vistas de indicadores `reportes.kpi_*` que lee Data Studio (ver *Fichas técnicas KPI*).

## Resumen por módulo

| Módulo | Tablas |
|---|---|
| Seguridad | `usuarios`, `auditoria_cambios`, `cargas` |
| Configuración | `parametros`, `ajustes_app`, `dim_calendario` |
| Catálogos | `unidades_medida`, `unidad_alias`, `medios_pago`, `categorias_ingrediente` |
| Compras | `proveedores`, `compras`, `compra_detalle` |
| Inventario | `ingredientes`, `conversiones_ingrediente`, `conteos_inventario`, `conteo_detalle` |
| Recetas y carta | `recetas`, `detalle_receta`, `carta_productos`, `producto_alias` |
| Ventas (FUDO) | `ventas`, `venta_lineas`, `venta_modificadores`, `venta_pagos`, `venta_descuentos`, `venta_costos_envio`, `venta_propinas` |

## Seguridad

### 1. `usuarios`

Cuentas de la app (ligadas a Supabase Auth) con su perfil: Gerente, Administrador o Funcionario.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id` | uuid | Sí | PK · FK → `auth.users.id` (Supabase Auth) |  | Identificador (el mismo de Supabase Auth). |
| `rut` | character varying(10) | Sí | UQ |  | RUT con dígito verificador (sin puntos). |
| `nombre` | character varying(100) | Sí |  |  | Nombre. |
| `correo` | character varying(150) | Sí | UQ |  | Correo de la cuenta. |
| `rol` | character varying(20) | Sí |  |  | Perfil: Gerente, Administrador o Funcionario. |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |
| `creado_en` | timestamp with time zone | Sí |  | now() | Fecha y hora de creación. |
| `creado_por` | uuid |  | FK → `usuarios.id` |  | Usuario o persona que lo registró. |

*Restricciones:* `(((rol) IN (['Gerente', 'Administrador', 'Funcionario'])))` · `(((rut) ~ '^[0-9]{7,8}-[0-9K]$'))`

### 2. `auditoria_cambios`

Registro automático (triggers) de cada modificación o eliminación en las tablas principales: quién, cuándo y qué cambió.

*Seguridad:* RLS activo (1 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_auditoria` | bigint | Sí | PK | autonumérico | Identificador del registro de auditoría. |
| `tabla` | character varying(60) | Sí |  |  | Tabla modificada. |
| `registro` | text | Sí |  |  | Clave del registro modificado. |
| `operacion` | character varying(10) | Sí |  |  | UPDATE o DELETE. |
| `cambios` | jsonb | Sí |  |  | Valores antes y después (JSON). |
| `usuario_id` | uuid |  |  | auth.uid() | Usuario que hizo el cambio. |
| `fecha` | timestamp with time zone | Sí |  | now() | Fecha. |

### 3. `cargas`

Cada archivo Excel o exportación FUDO cargado: tipo, archivo, huella, filas procesadas y estado. Permite revertir una carga y evita duplicados.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_carga` | bigint | Sí | PK | autonumérico | Carga (archivo) que creó o actualizó el registro. |
| `tipo_planilla` | character varying(20) | Sí |  |  | Qué se cargó (COMPRAS, FUDO_VENTAS, CARTA, RECETAS…). |
| `nombre_archivo` | character varying(255) | Sí |  |  | Nombre del archivo subido. |
| `hash_archivo` | character(64) |  |  |  | Huella del archivo (detecta si ya se subió). |
| `ruta_storage` | text |  |  |  | Ruta del archivo guardado (opcional). |
| `periodo_desde` | date |  |  |  | Primera fecha de los datos del archivo. |
| `periodo_hasta` | date |  |  |  | Última fecha de los datos del archivo. |
| `filas_leidas` | integer | Sí |  | 0 | Filas leídas. |
| `filas_insertadas` | integer | Sí |  | 0 | Filas nuevas. |
| `filas_actualizadas` | integer | Sí |  | 0 | Filas actualizadas. |
| `filas_rechazadas` | integer | Sí |  | 0 | Filas con error. |
| `errores` | jsonb |  |  |  | Detalle de los errores (JSON). |
| `estado` | character varying(15) | Sí |  | 'PROCESANDO' | Estado. |
| `creado_por` | uuid |  | FK → `usuarios.id` | auth.uid() | Usuario o persona que lo registró. |
| `creado_en` | timestamp with time zone | Sí |  | now() | Fecha y hora de creación. |

*Restricciones:* `(((estado) IN (['PROCESANDO', 'COMPLETADA', 'CON_ERRORES', 'FALLIDA', 'REVERTIDA'])))` · `(((tipo_planilla) IN (['FUDO_VENTAS', 'COMPRAS', 'PROVEEDORES', 'INGREDIENTES', 'RECETAS', 'CARTA', 'ALIAS_PRODUCTOS', 'GASTOS', 'CONTEO', 'MERMAS', 'LIBRO_COMPLETO'])))`

## Configuración

### 4. `parametros`

Parámetros del negocio (IVA, meta de food cost, días de alerta de vencimiento).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `clave` | character varying(40) | Sí | PK |  | Nombre del parámetro. |
| `valor` | numeric(14,4) | Sí |  |  | Valor. |
| `descripcion` | text |  |  |  | Para qué sirve. |

### 5. `ajustes_app`

Ajustes editables desde la app (por ejemplo, el link del informe de Data Studio).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `clave` | character varying(40) | Sí | PK |  | Nombre del parámetro. |
| `valor` | text |  |  |  | Valor. |
| `descripcion` | text |  |  |  | Para qué sirve. |
| `actualizado_en` | timestamp with time zone | Sí |  | now() | Última modificación. |
| `actualizado_por` | uuid |  | FK → `usuarios.id` |  | Usuario que lo modificó. |

*Restricciones:* `((((clave) <> 'LOOKER_URL') OR (valor IS NULL) OR (valor ~ '^https://(lookerstudio\|datastudio)\.google\.com/embed/reporting/[A-Za-z0-9_-]+(/page/[A-Za-z0-9_-]+)?$')))`

### 6. `dim_calendario`

Dimensión de fechas 2020–2040 (día, semana ISO, mes, trimestre, año) para agrupar en los indicadores.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `dim_id` | integer | Sí | PK |  | Fecha en la dimensión calendario (AAAAMMDD). |
| `fecha` | date | Sí | UQ |  | Fecha. |
| `dia_semana` | character varying(10) | Sí |  |  | Nombre del día. |
| `dia_semana_num` | smallint | Sí |  |  | Día de la semana (1 = lunes). |
| `semana_iso` | smallint | Sí |  |  | Semana ISO. |
| `anio_iso` | smallint | Sí |  |  | Año ISO de la semana. |
| `mes_num` | smallint | Sí |  |  | Mes (1–12). |
| `mes` | character varying(12) | Sí |  |  | Nombre del mes. |
| `trimestre` | smallint | Sí |  |  | Trimestre (1–4). |
| `anio` | smallint | Sí |  |  | Año. |
| `anio_mes` | character(7) | Sí |  |  | Año y mes (AAAA-MM). |
| `es_fin_de_semana` | boolean | Sí |  |  | Sábado o domingo. |

## Catálogos

### 7. `unidades_medida`

Unidades físicas (kg, g, l, ml, un) y envases (saco, caja, bandeja) con su factor a la unidad base.

*Seguridad:* RLS activo (3 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `cod_unidad` | character varying(10) | Sí | PK |  | Unidad de medida o envase. |
| `nombre` | character varying(30) | Sí |  |  | Nombre. |
| `tipo` | character varying(10) | Sí |  |  | Tipo. |
| `factor_a_base` | numeric(14,6) | Sí |  |  | Cuántas unidades base (g, ml, un) equivale. |

*Restricciones:* `(((tipo) IN (['masa', 'volumen', 'unidad', 'empaque'])))` · `((factor_a_base > (0)))`

### 8. `unidad_alias`

Formas en que se escribe una unidad en las planillas (kilo, kgs, kilogramo → KG).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `alias` | character varying(30) | Sí | PK |  | Texto que se reconoce como esa unidad. |
| `cod_unidad` | character varying(10) | Sí | FK → `unidades_medida.cod_unidad` |  | Unidad de medida o envase. |

### 9. `medios_pago`

Lista de medios de pago de las compras (Efectivo, Transferencia…).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `nombre` | character varying(30) | Sí | PK |  | Nombre. |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |

*Restricciones:* `((((nombre) = btrim((nombre))) AND ((nombre) <> '')))`

### 10. `categorias_ingrediente`

Categorías para agrupar ingredientes (Carnes, Verduras, Bebidas…).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `nombre` | character varying(40) | Sí | PK |  | Nombre. |

*Restricciones:* `((((nombre) = btrim((nombre))) AND ((nombre) <> '')))`

## Compras

### 11. `proveedores`

Proveedores del restaurante, identificados por su RUT.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `rut_proveedor` | character varying(10) | Sí | PK |  | RUT del proveedor. |
| `nombre` | character varying(120) | Sí |  |  | Nombre. |
| `giro` | character varying(120) |  |  |  | Actividad según el SII. |
| `contacto` | character varying(100) |  |  |  | Persona con quien se coordinan pedidos. |
| `telefono` | character varying(20) |  |  |  | Teléfono. |
| `email` | character varying(120) |  |  |  | Correo. |
| `direccion` | character varying(150) |  |  |  | Dirección. |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

*Restricciones:* `(((rut_proveedor) ~ '^[0-9]{7,8}-[0-9K]$'))`

### 12. `compras`

Documento de compra (factura, boleta, guía o sin documento): proveedor, fechas, estado de pago y de recepción, totales.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_compra` | bigint | Sí | PK | autonumérico | Identificador de la compra. |
| `rut_proveedor` | character varying(10) | Sí | FK → `proveedores.rut_proveedor` |  | RUT del proveedor. |
| `tipo_documento` | character varying(15) | Sí |  | 'BOLETA' | FACTURA, BOLETA, GUIA o SIN_DOCUMENTO. |
| `folio` | character varying(30) | Sí |  |  | Número del documento. |
| `fecha_emision` | date | Sí |  |  | Fecha del documento. |
| `dim_id` | integer |  | FK → `dim_calendario.dim_id` | calculado | Fecha en la dimensión calendario (AAAAMMDD). |
| `fecha_vencimiento` | date |  |  |  | Plazo para pagar. |
| `fecha_pago` | date |  |  |  | Fecha en que se pagó. |
| `estado_pago` | character varying(10) | Sí |  | 'PENDIENTE' | PENDIENTE o PAGADO. |
| `estado_recepcion` | character varying(20) | Sí |  | 'COMPLETA' | Resultado de la recepción (completa o con diferencias). |
| `medio_pago` | character varying(30) |  | FK → `medios_pago.nombre` |  | Medio de pago. |
| `monto_neto` | numeric(12,2) |  |  |  | Neto (calculado desde las líneas). |
| `monto_iva` | numeric(12,2) |  |  |  | IVA (calculado). |
| `monto_total` | numeric(12,2) | Sí |  | 0 | Total (calculado). |
| `observacion` | text |  |  |  | Comentario libre. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |
| `creado_en` | timestamp with time zone | Sí |  | now() | Fecha y hora de creación. |

*Restricciones:* `((((estado_pago) <> 'PAGADO') OR (fecha_pago IS NOT NULL)))` · `(((estado_pago) IN (['PAGADO', 'PENDIENTE'])))` · `(((estado_recepcion) IN (['COMPLETA', 'CON_DIFERENCIAS'])))` · `(((tipo_documento) IN (['FACTURA', 'BOLETA', 'GUIA_DESPACHO', 'SIN_DOCUMENTO', 'OTRO'])))` · `((monto_total >= (0)))` · `UNIQUE (rut_proveedor, tipo_documento, folio)`

### 13. `compra_detalle`

Productos de cada compra: cantidad facturada y recibida, precio y estado de la recepción por línea.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_detalle` | bigint | Sí | PK | autonumérico | Identificador de la línea. |
| `id_compra` | bigint | Sí | FK → `compras.id_compra` |  | Identificador de la compra. |
| `cod_ingrediente` | character varying(20) | Sí | FK → `ingredientes.cod_ingrediente` |  | Ingrediente. |
| `cod_unidad` | character varying(10) | Sí | FK → `unidades_medida.cod_unidad` |  | Unidad de medida o envase. |
| `cantidad_facturada` | numeric(12,3) | Sí |  |  | Cantidad cobrada en el documento. |
| `cantidad_recibida` | numeric(12,3) | Sí |  |  | Cantidad que realmente llegó. |
| `fecha_recepcion` | date |  |  |  | Fecha en que llegó la mercadería. |
| `precio_unitario` | numeric(12,2) | Sí |  |  | Precio por unidad (neto en facturas). |
| `subtotal` | numeric(14,2) |  |  | calculado | Cantidad × precio (calculado). |
| `observacion` | text |  |  |  | Comentario libre. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |
| `estado_linea` | character varying(10) |  |  | calculado | OK, FALTANTE o SOBRANTE. |

*Restricciones:* `((cantidad_facturada > (0)))` · `((cantidad_recibida >= (0)))` · `((precio_unitario >= (0)))` · `UNIQUE (id_compra, cod_ingrediente)`

## Inventario

### 14. `ingredientes`

Lo que se compra y se almacena (o se prepara en cocina), con su unidad de stock y stock mínimo.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `cod_ingrediente` | character varying(20) | Sí | PK |  | Ingrediente. |
| `nombre` | character varying(100) | Sí |  |  | Nombre. |
| `nombre_normalizado` | character varying(100) | Sí | UQ |  | Nombre sin tildes ni mayúsculas (para comparar). |
| `categoria` | character varying(40) |  | FK → `categorias_ingrediente.nombre` |  | Categoría. |
| `cod_unidad` | character varying(10) | Sí | FK → `unidades_medida.cod_unidad` |  | Unidad de medida o envase. |
| `stock_minimo` | numeric(12,3) | Sí |  | 0 | Bajo este stock se marca "para reponer". |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |
| `es_elaborado` | boolean | Sí |  | false | Si se prepara en cocina (salsas, masas, caldos). |
| `cod_receta` | character varying(20) |  | FK → `recetas.cod_receta` |  | Receta asociada. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

*Restricciones:* `(((cod_receta IS NULL) OR es_elaborado))` · `((stock_minimo >= (0)))`

### 15. `conversiones_ingrediente`

Equivalencias de envase por ingrediente (1 SACO de Papa = 20 KG).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `cod_ingrediente` | character varying(20) | Sí | PK · FK → `ingredientes.cod_ingrediente` |  | Ingrediente. |
| `cod_unidad` | character varying(10) | Sí | PK · FK → `unidades_medida.cod_unidad` |  | Unidad de medida o envase. |
| `factor` | numeric(14,6) | Sí |  |  | Cuántas unidades de stock trae 1 envase. |

*Restricciones:* `((factor > (0)))`

### 16. `conteos_inventario`

Cabecera de un conteo físico de bodega (fecha y responsable).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_conteo` | bigint | Sí | PK | autonumérico | Conteo físico. |
| `fecha` | date | Sí | UQ |  | Fecha. |
| `dim_id` | integer |  | FK → `dim_calendario.dim_id` | calculado | Fecha en la dimensión calendario (AAAAMMDD). |
| `responsable` | character varying(100) |  |  |  | Quién contó. |
| `observacion` | text |  |  |  | Comentario libre. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

### 17. `conteo_detalle`

Cantidad contada de cada ingrediente en un conteo. Corrige el stock calculado.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_conteo` | bigint | Sí | PK · FK → `conteos_inventario.id_conteo` |  | Conteo físico. |
| `cod_ingrediente` | character varying(20) | Sí | PK · FK → `ingredientes.cod_ingrediente` |  | Ingrediente. |
| `cantidad_contada` | numeric(12,3) | Sí |  |  | Cantidad contada (unidad de stock). |

*Restricciones:* `((cantidad_contada >= (0)))`

## Recetas y carta

### 18. `recetas`

Receta de un plato o de una preparación de cocina, con su rendimiento en porciones.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `cod_receta` | character varying(20) | Sí | PK |  | Receta asociada. |
| `nombre` | character varying(100) | Sí |  |  | Nombre. |
| `rendimiento_porciones` | numeric(10,2) | Sí |  | 1 | Porciones que rinde la receta. |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |
| `notas` | text |  |  |  | Notas de preparación. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

*Restricciones:* `((rendimiento_porciones > (0)))`

### 19. `detalle_receta`

Ingredientes y cantidades de cada receta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_detalle` | bigint | Sí | PK | autonumérico | Identificador de la línea. |
| `cod_receta` | character varying(20) | Sí | FK → `recetas.cod_receta` |  | Receta asociada. |
| `cod_ingrediente` | character varying(20) | Sí | FK → `ingredientes.cod_ingrediente` |  | Ingrediente. |
| `cantidad` | numeric(12,3) | Sí |  |  | Cantidad. |
| `cod_unidad` | character varying(10) | Sí | FK → `unidades_medida.cod_unidad` |  | Unidad de medida o envase. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

*Restricciones:* `((cantidad > (0)))` · `UNIQUE (cod_receta, cod_ingrediente)`

### 20. `carta_productos`

Productos que se venden (importados desde FUDO): plato con receta, reventa ligada a un ingrediente u otros.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `cod_producto` | character varying(20) | Sí | PK |  | Producto de la carta. |
| `nombre` | character varying(120) | Sí |  |  | Nombre. |
| `categoria` | character varying(60) |  |  |  | Categoría. |
| `tipo` | character varying(12) | Sí |  |  | Tipo. |
| `cod_receta` | character varying(20) |  | FK → `recetas.cod_receta` |  | Receta asociada. |
| `cod_ingrediente` | character varying(20) |  | FK → `ingredientes.cod_ingrediente` |  | Ingrediente. |
| `cantidad_por_venta` | numeric(12,3) | Sí |  | 1 | Cantidad del ingrediente que se descuenta por cada venta (reventa). |
| `precio_venta` | numeric(12,2) | Sí |  | 0 | Precio de venta con IVA. |
| `activo` | boolean | Sí |  | true | Si está vigente (los registros usados no se borran: se desactivan). |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |
| `id_fudo` | integer |  | UQ |  | Id del producto en FUDO. |

*Restricciones:* `(((((tipo) = 'PLATO') AND (cod_receta IS NOT NULL) AND (cod_ingrediente IS NULL)) OR (((tipo) = 'REVENTA') AND (cod_ingrediente IS NOT NULL) AND (cod_receta IS NULL)) OR (((tipo) = 'SIN_COSTEO') AND (cod_receta IS NULL) AND (cod_ingrediente IS NULL))))` · `(((tipo) IN (['PLATO', 'REVENTA', 'SIN_COSTEO'])))` · `((cantidad_por_venta > (0)))` · `((precio_venta >= (0)))`

### 21. `producto_alias`

Vincula cada nombre vendido en FUDO con un producto de la carta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `nombre_normalizado` | character varying(150) | Sí | PK |  | Nombre sin tildes ni mayúsculas (para comparar). |
| `nombre_fudo` | character varying(150) | Sí |  |  | Nombre tal como aparece en FUDO. |
| `cod_producto` | character varying(20) | Sí | FK → `carta_productos.cod_producto` |  | Producto de la carta. |
| `creado_en` | timestamp with time zone | Sí |  | now() | Fecha y hora de creación. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

## Ventas (FUDO)

### 22. `ventas`

Cada venta/cuenta exportada desde FUDO (Id de FUDO = clave: subir dos veces el archivo no duplica).

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_venta` | bigint | Sí | PK |  | Id de la venta en FUDO. |
| `fecha` | date | Sí |  |  | Fecha. |
| `dim_id` | integer |  | FK → `dim_calendario.dim_id` | calculado | Fecha en la dimensión calendario (AAAAMMDD). |
| `fecha_hora_creacion` | timestamp without time zone | Sí |  |  | Apertura de la cuenta. |
| `fecha_hora_cierre` | timestamp without time zone |  |  |  | Cierre de la cuenta. |
| `caja` | character varying(50) |  |  |  | Caja de FUDO. |
| `estado` | character varying(30) | Sí |  |  | Estado. |
| `cliente` | character varying(120) |  |  |  | Cliente (si se registró). |
| `mesa` | character varying(20) |  |  |  | Mesa. |
| `sala` | character varying(50) |  |  |  | Sala. |
| `personas` | smallint |  |  |  | Número de personas atendidas. |
| `camarero` | character varying(100) |  |  |  | Garzón. |
| `total` | numeric(12,2) | Sí |  |  | Total de la venta (con IVA). |
| `fiscal` | boolean |  |  |  | Si se emitió documento tributario. |
| `tipo_venta` | character varying(30) |  |  |  | Local, mostrador, delivery… |
| `comentario` | text |  |  |  | Comentario. |
| `origen` | character varying(50) |  |  |  | Canal de origen (por ejemplo, aplicación de delivery). |
| `id_origen` | character varying(80) |  |  |  | Id en el canal de origen. |
| `id_carga` | bigint |  | FK → `cargas.id_carga` |  | Carga (archivo) que creó o actualizó el registro. |

*Restricciones:* `((personas >= 0))`

### 23. `venta_lineas`

Productos vendidos en cada venta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_linea` | bigint | Sí | PK | autonumérico | Línea de venta. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `creado_en` | timestamp without time zone |  |  |  | Fecha y hora de creación. |
| `producto_fudo` | character varying(150) | Sí |  |  | Producto tal como lo nombra FUDO. |
| `producto_normalizado` | character varying(150) | Sí |  |  | Nombre normalizado (se vincula con producto_alias). |
| `categoria_fudo` | character varying(80) |  |  |  | Categoría en FUDO. |
| `cantidad` | numeric(10,3) | Sí |  |  | Cantidad. |
| `monto` | numeric(12,2) | Sí |  |  | Monto. |
| `creada_por` | character varying(100) |  |  |  | Quién la registró en FUDO. |
| `cocina` | character varying(50) |  |  |  | Si pasó por cocina. |
| `cancelada` | boolean | Sí |  | false | Si fue anulada en FUDO. |
| `cancelada_por` | character varying(100) |  |  |  | Quién la anuló. |
| `motivo_cancelacion` | character varying(150) |  |  |  | Motivo de la anulación. |
| `comentario` | text |  |  |  | Comentario. |

### 24. `venta_modificadores`

Adiciones o modificadores de los productos vendidos.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_modificador` | bigint | Sí | PK | autonumérico | Modificador. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `id_adicion_fudo` | bigint |  |  |  | Id de la adición en FUDO. |
| `creado_en` | timestamp without time zone |  |  |  | Fecha y hora de creación. |
| `producto_fudo` | character varying(150) |  |  |  | Producto tal como lo nombra FUDO. |
| `grupo_modificador` | character varying(100) |  |  |  | Grupo del modificador. |
| `modificador_fudo` | character varying(150) | Sí |  |  | Nombre del modificador en FUDO. |
| `modificador_normalizado` | character varying(150) | Sí |  |  | Nombre normalizado. |
| `cantidad` | numeric(10,3) | Sí |  | 1 | Cantidad. |
| `precio` | numeric(12,2) | Sí |  | 0 | Precio. |
| `cancelada` | boolean | Sí |  | false | Si fue anulada en FUDO. |

### 25. `venta_pagos`

Pagos de cada venta por medio de pago.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_pago` | bigint | Sí | PK | autonumérico | Pago. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `fecha_hora_pago` | timestamp without time zone |  |  |  | Fecha y hora del pago. |
| `medio_pago` | character varying(50) | Sí |  |  | Medio de pago. |
| `monto` | numeric(12,2) | Sí |  |  | Monto. |
| `cancelado` | boolean | Sí |  | false | Si fue anulado en FUDO. |

### 26. `venta_descuentos`

Descuentos aplicados a cada venta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_descuento` | bigint | Sí | PK | autonumérico | Descuento. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `creado_en` | timestamp without time zone |  |  |  | Fecha y hora de creación. |
| `nombre` | character varying(100) |  |  |  | Nombre. |
| `valor` | numeric(12,2) | Sí |  | 0 | Valor. |
| `porcentaje` | numeric(6,2) |  |  |  | Porcentaje de descuento. |
| `creado_por` | character varying(100) |  |  |  | Usuario o persona que lo registró. |
| `cancelado` | boolean | Sí |  | false | Si fue anulado en FUDO. |

### 27. `venta_costos_envio`

Costos de envío (delivery) de cada venta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_envio` | bigint | Sí | PK | autonumérico | Costo de envío. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `creado_en` | timestamp without time zone |  |  |  | Fecha y hora de creación. |
| `valor` | numeric(12,2) | Sí |  | 0 | Valor. |
| `cancelado` | boolean | Sí |  | false | Si fue anulado en FUDO. |

### 28. `venta_propinas`

Propinas registradas en cada venta.

*Seguridad:* RLS activo (2 políticas de acceso según el perfil).

| Columna | Tipo | Oblig. | Clave | Por defecto | Descripción |
|---|---|:-:|---|---|---|
| `id_propina` | bigint | Sí | PK | autonumérico | Propina. |
| `id_venta` | bigint | Sí | FK → `ventas.id_venta` |  | Id de la venta en FUDO. |
| `valor` | numeric(12,2) | Sí |  | 0 | Valor. |
| `creado_por` | character varying(100) |  |  |  | Usuario o persona que lo registró. |
| `cancelada` | boolean | Sí |  | false | Si fue anulada en FUDO. |
