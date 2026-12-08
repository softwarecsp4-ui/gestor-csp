# Modelos de datos · Gestor CSP

Los tres niveles describen la **misma base implementada en Supabase** (rev13, 28 tablas).

| Nivel | Qué muestra | Dónde |
|---|---|---|
| Conceptual | Entidades del negocio y cómo se relacionan, sin detalles técnicos | Sección 1 |
| Lógico | Tablas, claves primarias (PK) y foráneas (FK) y cardinalidades | Sección 2 |
| Físico | Tipos de datos, obligatoriedad, valores por defecto, restricciones CHECK y RLS | *Diccionario de datos* + captura del Schema Visualizer de Supabase |

## 1. Modelo conceptual

Flujo del negocio: **compramos → guardamos → cocinamos → vendemos → controlamos**.

```mermaid
erDiagram
    PROVEEDOR ||--o{ COMPRA : "emite"
    COMPRA ||--|{ LINEA_COMPRA : "contiene"
    INGREDIENTE ||--o{ LINEA_COMPRA : "se compra en"
    INGREDIENTE ||--o{ EQUIVALENCIA : "tiene"
    UNIDAD ||--o{ EQUIVALENCIA : "define"
    CONTEO ||--|{ LINEA_CONTEO : "registra"
    INGREDIENTE ||--o{ LINEA_CONTEO : "se cuenta en"
    RECETA ||--|{ INGREDIENTE_RECETA : "lleva"
    INGREDIENTE ||--o{ INGREDIENTE_RECETA : "se usa en"
    RECETA |o--o| INGREDIENTE : "elabora (preparación)"
    PRODUCTO_CARTA |o--o| RECETA : "se prepara con"
    PRODUCTO_CARTA |o--o| INGREDIENTE : "se revende como"
    PRODUCTO_CARTA ||--o{ NOMBRE_FUDO : "se vende como"
    VENTA ||--|{ LINEA_VENTA : "incluye"
    NOMBRE_FUDO ||--o{ LINEA_VENTA : "identifica"
    VENTA ||--o{ PAGO : "se paga con"
    USUARIO ||--o{ CARGA : "realiza"
    CARGA ||--o{ COMPRA : "registra"
    CARGA ||--o{ VENTA : "registra"
```

## 2. Modelo lógico

Todas las relaciones son claves foráneas reales de la base, salvo la línea punteada: las líneas de venta de FUDO
se vinculan con la carta por su **nombre normalizado** (tabla `producto_alias`), porque FUDO no exporta un código de producto
en cada línea. Por legibilidad se omiten `id_carga` (todas las tablas cargadas desde Excel apuntan a `cargas`) y la
auditoría; se detallan en el diccionario de datos. Se muestran las claves y los atributos principales.

### 2.1 Compras e inventario

```mermaid
erDiagram
    ingredientes ||--o{ compra_detalle : "cod_ingrediente"
    unidades_medida ||--o{ compra_detalle : "cod_unidad"
    compras ||--o{ compra_detalle : "id_compra"
    dim_calendario |o--o{ compras : "dim_id"
    medios_pago |o--o{ compras : "medio_pago"
    proveedores ||--o{ compras : "rut_proveedor"
    ingredientes ||--o{ conteo_detalle : "cod_ingrediente"
    conteos_inventario ||--o{ conteo_detalle : "id_conteo"
    dim_calendario |o--o{ conteos_inventario : "dim_id"
    ingredientes ||--o{ conversiones_ingrediente : "cod_ingrediente"
    unidades_medida ||--o{ conversiones_ingrediente : "cod_unidad"
    categorias_ingrediente |o--o{ ingredientes : "categoria"
    recetas |o--o{ ingredientes : "cod_receta"
    unidades_medida ||--o{ ingredientes : "cod_unidad"
    dim_calendario {
        integer dim_id PK
        date fecha
    }
    unidades_medida {
        varchar cod_unidad PK
        varchar nombre
        varchar tipo
    }
    medios_pago {
        varchar nombre PK
        boolean activo
    }
    categorias_ingrediente {
        varchar nombre PK
    }
    proveedores {
        varchar rut_proveedor PK
        varchar nombre
        boolean activo
    }
    compras {
        bigint id_compra PK
        varchar rut_proveedor FK
        integer dim_id FK
        varchar estado_pago
        varchar medio_pago FK
        numeric monto_total
    }
    compra_detalle {
        bigint id_detalle PK
        bigint id_compra FK
        varchar cod_ingrediente FK
        varchar cod_unidad FK
        numeric cantidad_recibida
        numeric precio_unitario
    }
    ingredientes {
        varchar cod_ingrediente PK
        varchar nombre
        varchar categoria FK
        varchar cod_unidad FK
        numeric stock_minimo
        boolean activo
        varchar cod_receta FK
    }
    conversiones_ingrediente {
        varchar cod_ingrediente PK,FK
        varchar cod_unidad PK,FK
        numeric factor
    }
    conteos_inventario {
        bigint id_conteo PK
        date fecha
        integer dim_id FK
    }
    conteo_detalle {
        bigint id_conteo PK,FK
        varchar cod_ingrediente PK,FK
        numeric cantidad_contada
    }
    recetas {
        varchar cod_receta PK
        varchar nombre
        numeric rendimiento_porciones
        boolean activo
    }
```

### 2.2 Recetas y carta

```mermaid
erDiagram
    ingredientes |o--o{ carta_productos : "cod_ingrediente"
    recetas |o--o{ carta_productos : "cod_receta"
    ingredientes ||--o{ detalle_receta : "cod_ingrediente"
    recetas ||--o{ detalle_receta : "cod_receta"
    unidades_medida ||--o{ detalle_receta : "cod_unidad"
    categorias_ingrediente |o--o{ ingredientes : "categoria"
    recetas |o--o{ ingredientes : "cod_receta"
    unidades_medida ||--o{ ingredientes : "cod_unidad"
    carta_productos ||--o{ producto_alias : "cod_producto"
    unidades_medida {
        varchar cod_unidad PK
        varchar nombre
        varchar tipo
    }
    categorias_ingrediente {
        varchar nombre PK
    }
    ingredientes {
        varchar cod_ingrediente PK
        varchar nombre
        varchar categoria FK
        varchar cod_unidad FK
        numeric stock_minimo
        boolean activo
        varchar cod_receta FK
    }
    recetas {
        varchar cod_receta PK
        varchar nombre
        numeric rendimiento_porciones
        boolean activo
    }
    detalle_receta {
        bigint id_detalle PK
        varchar cod_receta FK
        varchar cod_ingrediente FK
        numeric cantidad
        varchar cod_unidad FK
    }
    carta_productos {
        varchar cod_producto PK
        varchar nombre
        varchar tipo
        varchar cod_receta FK
        varchar cod_ingrediente FK
        numeric precio_venta
        boolean activo
    }
    producto_alias {
        varchar nombre_normalizado PK
        varchar nombre_fudo
        varchar cod_producto FK
    }
```

### 2.3 Ventas (FUDO)

```mermaid
erDiagram
    carta_productos ||--o{ producto_alias : "cod_producto"
    ventas ||--o{ venta_costos_envio : "id_venta"
    ventas ||--o{ venta_descuentos : "id_venta"
    ventas ||--o{ venta_lineas : "id_venta"
    ventas ||--o{ venta_modificadores : "id_venta"
    ventas ||--o{ venta_pagos : "id_venta"
    ventas ||--o{ venta_propinas : "id_venta"
    dim_calendario |o--o{ ventas : "dim_id"
    producto_alias ||..o{ venta_lineas : "nombre normalizado"
    dim_calendario {
        integer dim_id PK
        date fecha
    }
    carta_productos {
        varchar cod_producto PK
        varchar nombre
        varchar tipo
        varchar cod_receta FK
        varchar cod_ingrediente FK
        numeric precio_venta
        boolean activo
    }
    producto_alias {
        varchar nombre_normalizado PK
        varchar nombre_fudo
        varchar cod_producto FK
    }
    ventas {
        bigint id_venta PK
        date fecha
        integer dim_id FK
        varchar estado
        numeric total
    }
    venta_lineas {
        bigint id_linea PK
        bigint id_venta FK
        varchar producto_fudo
        varchar producto_normalizado
        numeric cantidad
        numeric monto
    }
    venta_modificadores {
        bigint id_modificador PK
        bigint id_venta FK
        varchar producto_fudo
        numeric cantidad
    }
    venta_pagos {
        bigint id_pago PK
        bigint id_venta FK
        numeric monto
    }
    venta_descuentos {
        bigint id_descuento PK
        bigint id_venta FK
        varchar nombre
    }
    venta_costos_envio {
        bigint id_envio PK
        bigint id_venta FK
    }
    venta_propinas {
        bigint id_propina PK
        bigint id_venta FK
    }
```

### 2.4 Seguridad, trazabilidad y catálogos

```mermaid
erDiagram
    usuarios |o--o{ ajustes_app : "actualizado_por"
    usuarios |o--o{ cargas : "creado_por"
    unidades_medida ||--o{ unidad_alias : "cod_unidad"
    usuarios {
        uuid id PK
        varchar nombre
        varchar rol
        boolean activo
        uuid creado_por FK
    }
    auditoria_cambios {
        bigint id_auditoria PK
        timestamptz fecha
    }
    cargas {
        varchar estado
        uuid creado_por FK
    }
    parametros {
        varchar clave PK
    }
    ajustes_app {
        varchar clave PK
        uuid actualizado_por FK
    }
    dim_calendario {
        integer dim_id PK
        date fecha
    }
    unidades_medida {
        varchar cod_unidad PK
        varchar nombre
        varchar tipo
    }
    unidad_alias {
        varchar alias PK
        varchar cod_unidad FK
    }
    medios_pago {
        varchar nombre PK
        boolean activo
    }
    categorias_ingrediente {
        varchar nombre PK
    }
```

## 3. Normalización

- **1FN:** todos los atributos son atómicos; las ventas de FUDO se separan en líneas, modificadores, pagos, descuentos, envíos y propinas en vez de columnas repetidas.
- **2FN:** las tablas de detalle (`compra_detalle`, `detalle_receta`, `conteo_detalle`) guardan solo lo que depende de toda su clave; los datos del documento quedan en la cabecera.
- **3FN:** los catálogos (`unidades_medida`, `medios_pago`, `categorias_ingrediente`, `proveedores`) evitan repetir nombres; los valores derivados (stock, costos, food cost, totales de ventas) no se guardan: se calculan en vistas.
- **Desnormalizaciones controladas:** `compra_detalle.subtotal` es una columna calculada por la base y `compras.monto_neto/iva/total` se recalculan con un trigger desde sus líneas (nunca se escriben a mano), y `dim_calendario` es una dimensión para los indicadores.
