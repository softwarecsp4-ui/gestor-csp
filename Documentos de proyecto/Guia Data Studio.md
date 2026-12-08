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

## 4. El informe: 6 KPI en 3 páginas

Informe **"Gestor CSP – Indicadores del restaurante"**. Pensado para el dueño, sin conocimientos
técnicos: cada gráfico responde una pregunta simple, con título en forma de pregunta y una línea
de ayuda. Arriba, un **control de período** (por defecto "Últimos 30 días") que vale para las 3 páginas.

| Página | KPI | Vista | Gráfico |
|---|---|---|---|
| Ventas | 1. ¿Cuánto estoy vendiendo? | `kpi_ventas_diarias` | 4 cuadros (Ventas, Boletas, Ticket promedio = `SUM(ventas_brutas)/SUM(tickets)`, Clientes atendidos) que comparan con el período anterior + columnas "Ventas de cada día" |
| Ventas | 2. ¿Qué productos se venden más? | `kpi_ingenieria_menu` | Barras horizontales: los 10 productos con más unidades; control "Mes" (`anio_mes`) |
| ¿Cuándo vendo más? | 3. ¿Qué días y a qué hora? | `kpi_ventas_dia_hora` | Columnas por día de la semana (orden `dia_semana_num`) y por hora |
| Costos y pérdidas | 4. Food cost | `kpi_ventas_diarias` | Indicador `SUM(costo_teorico)/SUM(ventas_netas_costeadas)` (verde ≤ 35 %, rojo > 35 %) + serie diaria con línea de meta + cuadro "Productos con receta y costo conocido" = `SUM(ventas_netas_costeadas)/SUM(ventas_netas)` |
| Costos y pérdidas | 5. ¿Qué ingredientes subieron? | `kpi_precios_ingredientes` | Tabla: ingrediente, unidad, costo por unidad (promedio) y "Cambio vs mes anterior" = `MAX(variacion_mes_anterior_pct)/100` (rojo si sube, verde si baja); control "Mes" |
| Costos y pérdidas | 6. ¿Dónde pierdo mercadería? | `kpi_diferencias_inventario` | Barras horizontales: 10 ingredientes con más `valor_faltante` + cuadro "Pérdida total" |

Las vistas `kpi_margen_cascada`, `kpi_compras_proveedor` y `kpi_canal_pago` siguen en la base
(y sus fuentes en el informe) pero ya no se usan: se descartaron por ser difíciles de leer para
alguien sin formación técnica (cascada, Sankey, burbujas).

Diseño: los colores de la app (burdeo #B62F46, fondo #F7F6F7, texto #282326; verde/rojo solo
para "bien" o "mal"), fuente Roboto, tarjetas blancas con borde #E6E3E6, navegación con pestañas arriba.

## 5. Cómo leer los números

- **Ventas** con IVA salvo las columnas `*_neto` / `*_netas`.
- **Costos** teóricos: lo que *debería* haberse gastado según las recetas, al último precio
  de compra de cada ingrediente.
- **Food cost** solo considera los productos cuyo costo se conoce (con receta y con compras de
  todos sus ingredientes). El cuadro **"Productos con receta y costo conocido"** dice qué parte
  de las ventas está costeada: si es bajo, el food cost todavía no es representativo.
- **Cambio vs mes anterior** aparece vacío mientras haya un solo mes de compras.
- **Pérdidas de inventario**: diferencia entre lo contado y lo que el sistema esperaba
  (compras − ventas según recetas ± ajustes). Un faltante grande puede ser merma, porciones
  más grandes que la receta o recetas mal cargadas. Sin conteos físicos, sale vacío.
- Las flechas de comparación dicen "No hay datos" si el período anterior no tiene ventas.

## 6. Insertar el informe en la app

En Data Studio → **Archivo → Insertar informe** → copia el link y pégalo en la app, en la página
**Configuración → pestaña Dashboard**. Para que se vea dentro de la app, el informe debe
estar compartido con quienes lo verán (o "cualquier persona con el link").
