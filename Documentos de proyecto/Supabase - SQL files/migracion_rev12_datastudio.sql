-- ============================================================================
-- GESTOR CSP · Migración rev12 · Vistas para Data Studio
-- ============================================================================
-- Qué agrega
--   * Esquema `reportes`, separado de la app: NO lo publica la API de Supabase.
--     Tiene una vista por KPI del informe (kpi_*), lista para Data Studio.
--   * Esquema privado `reportes_calc` con los cálculos.
--   * Usuario de base de datos `looker_lector`: SOLO puede leer las vistas de
--     `reportes` (no ve las tablas, no puede modificar nada, solo lectura).
--     La clave NO va en este archivo: se pone aparte (ver la guía).
--
-- Cada vista kpi_* lee una función que corre con los permisos de su dueño, por
-- eso `looker_lector` no necesita (ni tiene) acceso a las tablas.
-- Costos: teóricos según recetas, al ÚLTIMO precio de compra de cada ingrediente.
-- Montos de ventas con IVA (brutos) salvo las columnas *_neto / *_netas.
--
-- Cómo ejecutarla: SQL Editor de Supabase → pegar todo → Run. Es re-ejecutable.
-- Requiere las migraciones rev9, rev10 y rev11.
-- ============================================================================

BEGIN;

-- Solo contienen vistas y funciones calculadas (no guardan datos): se recrean
-- desde cero en cada ejecución.
DROP SCHEMA IF EXISTS reportes CASCADE;
DROP SCHEMA IF EXISTS reportes_calc CASCADE;
CREATE SCHEMA reportes;
COMMENT ON SCHEMA reportes IS 'Vistas de solo lectura para Data Studio (no expuesto en la API).';
CREATE SCHEMA reportes_calc;
COMMENT ON SCHEMA reportes_calc IS 'Cálculos de los KPI (privado: ni la API ni Data Studio lo ven directamente).';
REVOKE ALL ON SCHEMA reportes, reportes_calc FROM PUBLIC;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'looker_lector') THEN
        CREATE ROLE looker_lector LOGIN NOINHERIT;   -- la clave se asigna aparte (ALTER ROLE … PASSWORD)
    END IF;
END $$;
ALTER ROLE looker_lector SET default_transaction_read_only = on;
ALTER ROLE looker_lector SET statement_timeout = '60s';
ALTER ROLE looker_lector SET search_path = reportes;

-- ----------------------------------------------------------------------------
-- Base: ventas válidas (no canceladas ni anuladas) con su calendario
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.ventas_validas AS
SELECT v.*, c.anio_mes, c.anio, c.mes_num, c.mes, c.dia_semana, c.dia_semana_num, c.semana_iso
FROM public.ventas v
JOIN public.dim_calendario c ON c.dim_id = v.dim_id
WHERE v.estado NOT ILIKE 'cancel%' AND v.estado NOT ILIKE 'anul%';

-- Ítems vendidos (productos y modificadores) de ventas válidas, sin líneas canceladas
CREATE OR REPLACE VIEW reportes_calc.items_vendidos AS
SELECT d.*
FROM public.v_ventas_detalle d
WHERE NOT d.cancelada AND d.estado_venta NOT ILIKE 'cancel%' AND d.estado_venta NOT ILIKE 'anul%';

-- ----------------------------------------------------------------------------
-- KPI 1 · Food cost y KPI 2 · Margen bruto (por día)
--   food cost % = costo_teorico / ventas_netas_costeadas  (en Data Studio: SUM/SUM)
--   ventas_netas_costeadas = ventas netas de los productos cuyo costo se conoce
--   (si un plato aún no tiene receta o un ingrediente no tiene compras, no se
--    mezcla en el %: así el indicador no se ve artificialmente bajo).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ventas_diarias AS
WITH iva AS (SELECT valor FROM public.parametros WHERE clave = 'IVA'),
meta AS (SELECT valor FROM public.parametros WHERE clave = 'META_FOOD_COST'),
tickets AS (
    SELECT fecha, COUNT(*) AS tickets, SUM(total) AS ventas_brutas, SUM(COALESCE(personas, 0)) AS personas
    FROM reportes_calc.ventas_validas GROUP BY fecha
),
items AS (
    SELECT fecha,
           SUM(costo_teorico) FILTER (WHERE costo_teorico IS NOT NULL) AS costo_teorico,
           SUM(monto_neto) FILTER (WHERE origen_item = 'PRODUCTO' AND costo_teorico IS NOT NULL
                                     AND tipo_producto IN ('PLATO', 'REVENTA')) AS ventas_netas_costeadas,
           SUM(monto_neto) FILTER (WHERE origen_item = 'PRODUCTO') AS ventas_netas_productos,
           SUM(monto_bruto) FILTER (WHERE origen_item = 'PRODUCTO' AND NOT vinculado) AS ventas_sin_vincular
    FROM reportes_calc.items_vendidos GROUP BY fecha
),
desc_ AS (
    SELECT v.fecha, SUM(d.valor) AS descuentos
    FROM public.venta_descuentos d JOIN reportes_calc.ventas_validas v ON v.id_venta = d.id_venta
    WHERE NOT d.cancelado GROUP BY v.fecha
)
SELECT t.fecha, c.anio_mes, c.anio, c.mes, c.dia_semana, c.dia_semana_num,
       t.tickets, t.personas,
       t.ventas_brutas,
       ROUND(t.ventas_brutas / (1 + iva.valor), 0) AS ventas_netas,
       ROUND(t.ventas_brutas - t.ventas_brutas / (1 + iva.valor), 0) AS iva,
       COALESCE(de.descuentos, 0) AS descuentos,
       ROUND(COALESCE(i.costo_teorico, 0), 0) AS costo_teorico,
       ROUND(COALESCE(i.ventas_netas_costeadas, 0), 0) AS ventas_netas_costeadas,
       ROUND(t.ventas_brutas / (1 + iva.valor) - COALESCE(i.costo_teorico, 0), 0) AS margen_bruto,
       ROUND(100 * i.costo_teorico / NULLIF(i.ventas_netas_costeadas, 0), 1) AS food_cost_pct,
       meta.valor AS meta_food_cost_pct,
       ROUND(100 * COALESCE(i.ventas_netas_costeadas, 0) / NULLIF(i.ventas_netas_productos, 0), 1) AS cobertura_costeo_pct,
       COALESCE(i.ventas_sin_vincular, 0) AS ventas_sin_vincular
FROM tickets t
JOIN public.dim_calendario c ON c.fecha = t.fecha
CROSS JOIN iva CROSS JOIN meta
LEFT JOIN items i ON i.fecha = t.fecha
LEFT JOIN desc_ de ON de.fecha = t.fecha;

-- KPI 2 · Margen bruto en cascada (formato largo para el gráfico de cascada)
CREATE OR REPLACE VIEW reportes_calc.kpi_margen_cascada AS
SELECT anio_mes, 1 AS orden, 'Ventas (con IVA)'::TEXT AS concepto, SUM(ventas_brutas) AS monto
FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes
UNION ALL
SELECT anio_mes, 2, 'IVA', -SUM(iva) FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes
UNION ALL
SELECT anio_mes, 3, 'Costo de ingredientes', -SUM(costo_teorico) FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes;

-- ----------------------------------------------------------------------------
-- KPI 3 · Ingeniería de menú (por mes y producto) – método Kasavana y Smith
--   popular   = participación en unidades ≥ 70 % de (1 / n° de productos)
--   rentable  = margen unitario ≥ margen unitario promedio ponderado del mes
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ingenieria_menu AS
WITH base AS (
    SELECT c.anio_mes, i.cod_producto, i.producto_carta AS producto, i.categoria_carta AS categoria,
           SUM(i.cantidad) AS unidades, SUM(i.monto_neto) AS ventas_netas, SUM(i.costo_teorico) AS costo_teorico
    FROM reportes_calc.items_vendidos i
    JOIN public.dim_calendario c ON c.dim_id = i.dim_id
    WHERE i.origen_item = 'PRODUCTO' AND i.tipo_producto IN ('PLATO', 'REVENTA')
    GROUP BY c.anio_mes, i.cod_producto, i.producto_carta, i.categoria_carta
    HAVING BOOL_AND(i.costo_teorico IS NOT NULL) AND SUM(i.cantidad) > 0
),
mes AS (
    SELECT anio_mes, COUNT(*) AS n, SUM(unidades) AS unidades,
           (SUM(ventas_netas) - SUM(costo_teorico)) / NULLIF(SUM(unidades), 0) AS margen_unitario_promedio
    FROM base GROUP BY anio_mes
)
SELECT b.anio_mes, b.cod_producto, b.producto, b.categoria, b.unidades,
       ROUND(b.ventas_netas, 0) AS ventas_netas, ROUND(b.costo_teorico, 0) AS costo_teorico,
       ROUND(b.ventas_netas - b.costo_teorico, 0) AS margen_total,
       ROUND((b.ventas_netas - b.costo_teorico) / b.unidades, 0) AS margen_unitario,
       ROUND(100 * b.unidades / m.unidades, 1) AS participacion_pct,
       ROUND(m.margen_unitario_promedio, 0) AS margen_unitario_promedio,
       ROUND(100 * 0.7 / m.n, 1) AS umbral_popularidad_pct,
       CASE WHEN b.unidades / m.unidades >= 0.7 / m.n THEN
                 CASE WHEN (b.ventas_netas - b.costo_teorico) / b.unidades >= m.margen_unitario_promedio
                      THEN 'Estrella' ELSE 'Caballo de batalla' END
            ELSE CASE WHEN (b.ventas_netas - b.costo_teorico) / b.unidades >= m.margen_unitario_promedio
                      THEN 'Incógnita' ELSE 'Perro' END
       END AS clasificacion
FROM base b JOIN mes m ON m.anio_mes = b.anio_mes;

-- ----------------------------------------------------------------------------
-- KPI 4 · Ventas por día de la semana × hora (hora de apertura de la cuenta)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ventas_dia_hora AS
SELECT fecha, anio_mes, dia_semana, dia_semana_num,
       EXTRACT(HOUR FROM fecha_hora_creacion)::INT AS hora,
       COUNT(*) AS tickets, SUM(total) AS ventas_brutas, SUM(COALESCE(personas, 0)) AS personas
FROM reportes_calc.ventas_validas
GROUP BY fecha, anio_mes, dia_semana, dia_semana_num, EXTRACT(HOUR FROM fecha_hora_creacion);

-- ----------------------------------------------------------------------------
-- KPI 5 · Variación de precios de ingredientes (costo unitario real por mes,
--         en la unidad del ingrediente; facturas neto, boletas con IVA)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_precios_ingredientes AS
WITH lineas AS (
    SELECT c.fecha_emision, d.cod_ingrediente, d.subtotal,
           public.convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_facturada, d.cod_unidad) AS cantidad
    FROM public.compra_detalle d JOIN public.compras c ON c.id_compra = d.id_compra
),
mes AS (
    SELECT to_char(fecha_emision, 'YYYY-MM') AS anio_mes, cod_ingrediente,
           SUM(subtotal) / NULLIF(SUM(cantidad), 0) AS costo_unitario, SUM(cantidad) AS cantidad_comprada,
           SUM(subtotal) AS monto
    FROM lineas WHERE cantidad IS NOT NULL AND cantidad > 0
    GROUP BY 1, 2
),
serie AS (
    SELECT m.*, LAG(costo_unitario) OVER w AS costo_mes_anterior,
           FIRST_VALUE(costo_unitario) OVER w AS costo_primer_mes
    FROM mes m WINDOW w AS (PARTITION BY cod_ingrediente ORDER BY anio_mes)
)
SELECT s.anio_mes, s.cod_ingrediente, i.nombre AS ingrediente, i.categoria, i.cod_unidad AS unidad,
       ROUND(s.costo_unitario, 2) AS costo_unitario, ROUND(s.cantidad_comprada, 3) AS cantidad_comprada,
       ROUND(s.monto, 0) AS monto_comprado,
       ROUND(s.costo_mes_anterior, 2) AS costo_mes_anterior,
       ROUND(100 * (s.costo_unitario / NULLIF(s.costo_mes_anterior, 0) - 1), 1) AS variacion_mes_anterior_pct,
       ROUND(100 * (s.costo_unitario / NULLIF(s.costo_primer_mes, 0) - 1), 1) AS variacion_desde_inicio_pct
FROM serie s JOIN public.ingredientes i ON i.cod_ingrediente = s.cod_ingrediente;

-- ----------------------------------------------------------------------------
-- KPI 6 · Diferencias de inventario en $ (conteo/ajuste vs lo que decía el sistema)
--   valor_faltante > 0 = se perdió más de lo que explican las ventas (mermas,
--   porciones más grandes, robos, recetas que no reflejan la realidad).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_diferencias_inventario AS
SELECT d.fecha, to_char(d.fecha, 'YYYY-MM') AS anio_mes, d.cod_ingrediente, d.nombre AS ingrediente,
       i.categoria, d.cod_unidad AS unidad,
       ROUND(d.cantidad_teorica, 3) AS cantidad_teorica, ROUND(d.cantidad_contada, 3) AS cantidad_contada,
       ROUND(d.diferencia, 3) AS diferencia,
       ROUND(cc.costo_unitario_ultimo, 2) AS costo_unitario,
       ROUND(d.diferencia * cc.costo_unitario_ultimo, 0) AS valor_diferencia,
       ROUND(GREATEST(-d.diferencia, 0) * cc.costo_unitario_ultimo, 0) AS valor_faltante,
       CASE WHEN d.diferencia < 0 THEN 'Faltante' WHEN d.diferencia > 0 THEN 'Sobrante' ELSE 'Cuadra' END AS resultado
FROM public.v_diferencias_conteo d
JOIN public.ingredientes i ON i.cod_ingrediente = d.cod_ingrediente
LEFT JOIN public.v_costo_compra cc ON cc.cod_ingrediente = d.cod_ingrediente;

-- ----------------------------------------------------------------------------
-- KPI 7 · Compras por proveedor (costo real: facturas neto, boletas con IVA)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_compras_proveedor AS
SELECT c.fecha_emision AS fecha, to_char(c.fecha_emision, 'YYYY-MM') AS anio_mes,
       c.rut_proveedor, p.nombre AS proveedor, c.tipo_documento, c.folio,
       ROUND(SUM(d.subtotal), 0) AS costo_compra, c.monto_total, c.estado_pago
FROM public.compras c
JOIN public.proveedores p ON p.rut_proveedor = c.rut_proveedor
LEFT JOIN public.compra_detalle d ON d.id_compra = c.id_compra
GROUP BY c.id_compra, c.fecha_emision, c.rut_proveedor, p.nombre, c.tipo_documento, c.folio, c.monto_total, c.estado_pago;

-- ----------------------------------------------------------------------------
-- KPI 8 · Canal de venta → medio de pago (para el diagrama de flujo / Sankey)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_canal_pago AS
SELECT v.fecha, v.anio_mes,
       COALESCE(v.tipo_venta, 'Sin tipo') || CASE WHEN v.origen IS NOT NULL THEN ' · ' || v.origen ELSE '' END AS canal,
       p.medio_pago, COUNT(*) AS pagos, SUM(p.monto) AS monto
FROM public.venta_pagos p
JOIN reportes_calc.ventas_validas v ON v.id_venta = p.id_venta
WHERE NOT p.cancelado
GROUP BY v.fecha, v.anio_mes, v.tipo_venta, v.origen, p.medio_pago;

-- ----------------------------------------------------------------------------
-- Lo que ve Data Studio: una vista por KPI en `reportes`. Cada una lee una función
-- SECURITY DEFINER (corre con permisos del dueño, como el SQL Editor) que solo
-- devuelve ese KPI. Así Data Studio no necesita (ni tiene) acceso a las tablas.
-- ----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ventas_diarias() RETURNS SETOF reportes_calc.kpi_ventas_diarias
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ventas_diarias $$;
CREATE VIEW reportes.kpi_ventas_diarias AS SELECT * FROM reportes_calc.leer_kpi_ventas_diarias();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_margen_cascada() RETURNS SETOF reportes_calc.kpi_margen_cascada
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_margen_cascada $$;
CREATE VIEW reportes.kpi_margen_cascada AS SELECT * FROM reportes_calc.leer_kpi_margen_cascada();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ingenieria_menu() RETURNS SETOF reportes_calc.kpi_ingenieria_menu
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ingenieria_menu $$;
CREATE VIEW reportes.kpi_ingenieria_menu AS SELECT * FROM reportes_calc.leer_kpi_ingenieria_menu();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ventas_dia_hora() RETURNS SETOF reportes_calc.kpi_ventas_dia_hora
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ventas_dia_hora $$;
CREATE VIEW reportes.kpi_ventas_dia_hora AS SELECT * FROM reportes_calc.leer_kpi_ventas_dia_hora();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_precios_ingredientes() RETURNS SETOF reportes_calc.kpi_precios_ingredientes
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_precios_ingredientes $$;
CREATE VIEW reportes.kpi_precios_ingredientes AS SELECT * FROM reportes_calc.leer_kpi_precios_ingredientes();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_diferencias_inventario() RETURNS SETOF reportes_calc.kpi_diferencias_inventario
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_diferencias_inventario $$;
CREATE VIEW reportes.kpi_diferencias_inventario AS SELECT * FROM reportes_calc.leer_kpi_diferencias_inventario();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_compras_proveedor() RETURNS SETOF reportes_calc.kpi_compras_proveedor
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_compras_proveedor $$;
CREATE VIEW reportes.kpi_compras_proveedor AS SELECT * FROM reportes_calc.leer_kpi_compras_proveedor();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_canal_pago() RETURNS SETOF reportes_calc.kpi_canal_pago
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_canal_pago $$;
CREATE VIEW reportes.kpi_canal_pago AS SELECT * FROM reportes_calc.leer_kpi_canal_pago();

-- ----------------------------------------------------------------------------
-- Permisos: looker_lector solo puede leer las vistas kpi_* de `reportes`
-- ----------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA reportes_calc FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA reportes_calc FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA reportes FROM PUBLIC;
GRANT USAGE ON SCHEMA reportes TO looker_lector;
GRANT SELECT ON ALL TABLES IN SCHEMA reportes TO looker_lector;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA reportes_calc TO looker_lector;

COMMIT;


-- ============================================================================
-- DESPUÉS (aparte, una sola vez): ponle una clave al usuario de Data Studio (looker_lector).
-- Ejecuta SOLO esta línea en el SQL Editor, cambiando el texto por una clave
-- larga que inventes (y guárdala en un lugar seguro; no la compartas por chat):
--
--   ALTER ROLE looker_lector PASSWORD 'escribe-aqui-una-clave-larga';
-- ============================================================================
