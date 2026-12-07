# Guía: conectar Data Studio a Gestor CSP

El informe de Data Studio lee **solo** las vistas del esquema `reportes` (una por KPI),
con un usuario de base de datos de **solo lectura** (`looker_lector`). Ese usuario no puede
ver las tablas, ni los usuarios de la app, ni modificar nada.

---

## 1. Preparar la base (una sola vez)

1. En Supabase → **SQL Editor**, ejecuta `migracion_rev12_datastudio.sql` (requiere rev9, rev10 y rev11).
2. En una consulta nueva, ejecuta **solo esta línea**, con una clave larga que inventes
   (guárdala en un lugar seguro; no la pegues en chats ni en el repositorio):

   ```sql
   ALTER ROLE looker_lector PASSWORD 'escribe-aqui-una-clave-larga';
   ```

## 2. Datos de conexión

En Supabase → botón **Connect** (arriba) → **Session pooler**. Anota:

| Dato | Dónde | Ejemplo |
|---|---|---|
| Host | `host` del Session pooler | `aws-0-sa-east-1.pooler.supabase.com` |
| Puerto | `port` | `5432` |
| Base de datos | `database` | `postgres` |
| Usuario | `looker_lector.` + el identificador del proyecto (lo que va después de `postgres.` en el usuario que muestra Supabase) | `looker_lector.abcdefghijklmnop` |
| Clave | la del paso 1.2 | |

> Se usa el **Session pooler** porque la conexión directa de Supabase es solo IPv6 y Data
> Studio necesita IPv4.

## 3. Conectar en Data Studio

1. Data Studio → **Crear → Fuente de datos → PostgreSQL**.
2. Pestaña **Básico**: completa host, puerto, base de datos, usuario y clave.
3. **Habilitar SSL**: márcalo y sube el certificado de Supabase
   (Supabase → Project Settings → Database → **SSL Configuration → Download certificate**).
4. **Autenticar** → elige **CONSULTA PERSONALIZADA** (no "Tablas": esa lista solo muestra el
   esquema `public` y aparece vacía, "No hay tablas disponibles en esta base de datos", lo que
   es normal) → escribe la consulta del KPI → **Conectar**:

   ```sql
   SELECT * FROM reportes.kpi_ventas_diarias
   ```

5. Repite el paso 4 para cada vista, cambiando solo el nombre (una fuente de datos por KPI):
   `kpi_margen_cascada`, `kpi_ingenieria_menu`, `kpi_ventas_dia_hora`,
   `kpi_precios_ingredientes`, `kpi_diferencias_inventario`, `kpi_compras_proveedor`,
   `kpi_canal_pago` (siempre con `reportes.` delante).
6. En cada fuente, revisa que `fecha` sea tipo **Fecha** y los montos tipo **Moneda (CLP)**.

> En el informe, deja la **actualización de datos** en 1 hora (Recurso → Administrar fuentes
> de datos → Editar → Actualización de datos). Para ver algo recién cargado: menú ⋮ →
> **Actualizar datos**.

## 4. Qué gráfico va con cada vista

| # | KPI | Vista | Gráfico sugerido | Configuración |
|---|---|---|---|---|
| 1 | **Food cost %** | `kpi_ventas_diarias` | Indicador (scorecard) + serie temporal | Campo calculado: `SUM(costo_teorico) / SUM(ventas_netas_costeadas)` con formato %. Línea de referencia = `meta_food_cost_pct` (35 %) |
| 2 | **Margen bruto** | `kpi_margen_cascada` | Cascada (waterfall) | Dimensión `concepto` (orden por `orden`), métrica `monto`; filtro por `anio_mes` |
| 3 | **Ingeniería de menú** | `kpi_ingenieria_menu` | Dispersión (scatter) | X = `participacion_pct`, Y = `margen_unitario`, color = `clasificacion`, burbuja = `unidades`; filtro por `anio_mes` |
| 4 | **Horas y días fuertes** | `kpi_ventas_dia_hora` | Tabla dinámica con mapa de calor | Filas = `dia_semana` (orden por `dia_semana_num`), columnas = `hora`, métrica = `ventas_brutas` o `tickets` |
| 5 | **Variación de precios** | `kpi_precios_ingredientes` | Serie temporal + tabla | Dimensión `anio_mes`, métrica `costo_unitario`, desglose `ingrediente`. Tabla con `variacion_mes_anterior_pct` (formato condicional: rojo si > 0) |
| 6 | **Pérdidas de inventario** | `kpi_diferencias_inventario` | Barras horizontales | Dimensión `ingrediente`, métrica `SUM(valor_faltante)`; orden descendente; top 10 |
| 7 | **Compras por proveedor** | `kpi_compras_proveedor` | Gráfico de anillo o barras | Dimensión `proveedor`, métrica `SUM(costo_compra)` |
| 8 | **Canal y medio de pago** | `kpi_canal_pago` | Sankey | Origen = `canal`, destino = `medio_pago`, peso = `monto` |

Controles sugeridos en la parte superior del informe: **Control de período** (sobre `fecha`) y
**lista desplegable** de `anio_mes` para las vistas mensuales (3 y 5).

## 5. Cómo leer los números

- **Ventas** con IVA salvo las columnas `*_neto` / `*_netas`.
- **Costos** teóricos: lo que *debería* haberse gastado según las recetas, al último precio
  de compra de cada ingrediente.
- **Food cost** solo considera los productos cuyo costo se conoce (con receta y con compras de
  todos sus ingredientes). La columna `cobertura_costeo_pct` dice qué parte de las ventas
  está costeada: si es baja, el food cost todavía no es representativo.
- **Ingeniería de menú** (Kasavana y Smith):
  - *Estrella*: se vende mucho y deja buen margen.
  - *Caballo de batalla*: se vende mucho, pero deja poco margen; revisar precio o porción.
  - *Incógnita*: deja buen margen, pero se vende poco; promocionar.
  - *Perro*: se vende poco y deja poco margen; candidato a salir de la carta.
- **Pérdidas de inventario**: diferencia entre lo contado y lo que el sistema esperaba
  (compras − ventas según recetas ± ajustes). Un faltante grande puede ser merma, porciones
  más grandes que la receta o recetas mal cargadas.

## 6. Insertar el informe en la app

En Data Studio → **Archivo → Insertar informe** → copia el link y pégalo en la app, en la página
**Configuración → pestaña Dashboard**. Para que se vea dentro de la app, el informe debe
estar compartido con quienes lo verán (o "cualquier persona con el link").
