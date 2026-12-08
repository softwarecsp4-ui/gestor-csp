-- ============================================================================
-- GESTOR CSP · Migración rev14 · Rendimiento del stock y de las porciones
-- ============================================================================
-- Problema
--   Con ~1.000 ventas, "Inventario → Stock" y "Recetas" fallaban en Supabase con
--   "canceling statement due to statement timeout": el cálculo del stock tardaba
--   más que el límite de Supabase para los usuarios de la app.
--
-- Qué hace (los resultados NO cambian, solo la velocidad; ~6 veces más rápido)
--   1. convertir_a_unidad_ingrediente(): pasa a SECURITY DEFINER. Solo lee
--      catálogos (ingredientes, unidades, equivalencias) que todo usuario activo
--      ya puede leer, pero así no revisa los permisos en cada una de las cientos
--      de llamadas por consulta. Se quita el permiso de ejecución a anon/PUBLIC.
--   2. v_consumo_teorico: lee las unidades vendidas directo de las ventas (antes
--      pasaba por v_ventas_detalle, que también calcula costos que aquí no se
--      usan) y convierte cada receta una sola vez (antes, una vez por día).
--   3. v_stock_actual: calcula los movimientos de inventario una sola vez
--      (antes se recalculaban por cada ingrediente).
--
-- Cómo aplicarla: SQL Editor de Supabase → pegar todo → Run. Requiere rev5 … rev13.
-- Es atómica (todo o nada) y re-ejecutable.
-- ============================================================================
BEGIN;

-- 1. Conversión de unidades sin revisar permisos en cada llamada
ALTER FUNCTION convertir_a_unidad_ingrediente(TEXT, NUMERIC, TEXT) SECURITY DEFINER;
REVOKE EXECUTE ON FUNCTION convertir_a_unidad_ingrediente(TEXT, NUMERIC, TEXT) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION convertir_a_unidad_ingrediente(TEXT, NUMERIC, TEXT) TO authenticated, service_role;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'looker_lector') THEN   -- usuario de Data Studio
        GRANT EXECUTE ON FUNCTION convertir_a_unidad_ingrediente(TEXT, NUMERIC, TEXT) TO looker_lector;
    END IF;
END $$;

-- 2. Consumo teórico de ingredientes según lo vendido
CREATE OR REPLACE VIEW v_consumo_teorico WITH (security_invoker = true) AS
WITH vendidos AS (
    -- Unidades vendidas por día y producto, leídas directo de las ventas de FUDO
    -- (sin pasar por v_ventas_detalle, que además calcula costos y montos que aquí no se usan)
    SELECT v.fecha, a.cod_producto, sum(it.cantidad) AS cantidad
    FROM (SELECT l.id_venta, l.producto_normalizado AS nombre_normalizado, l.cantidad, l.cancelada
          FROM venta_lineas l
          UNION ALL
          SELECT m.id_venta, m.modificador_normalizado, m.cantidad, m.cancelada
          FROM venta_modificadores m) it
    JOIN ventas v ON v.id_venta = it.id_venta
    JOIN producto_alias a ON a.nombre_normalizado::text = it.nombre_normalizado::text
    WHERE NOT it.cancelada AND v.estado::text !~~* 'cancel%'::text AND v.estado::text !~~* 'anul%'::text
    GROUP BY v.fecha, a.cod_producto
), por_porcion AS MATERIALIZED (
    -- Cantidad de cada ingrediente por porción, convertida UNA vez por receta
    -- (antes se convertía por cada día de ventas)
    SELECT r.cod_receta, d.cod_ingrediente,
           convertir_a_unidad_ingrediente(d.cod_ingrediente::text, d.cantidad, d.cod_unidad::text) AS cantidad_convertida,
           r.rendimiento_porciones
    FROM recetas r
    JOIN detalle_receta d ON d.cod_receta::text = r.cod_receta::text
), directo AS (
    SELECT s.fecha, pp.cod_ingrediente,
           s.cantidad * pp.cantidad_convertida / pp.rendimiento_porciones AS cantidad
    FROM vendidos s
    JOIN carta_productos p ON p.cod_producto::text = s.cod_producto::text AND p.tipo::text = 'PLATO'::text
    JOIN por_porcion pp ON pp.cod_receta::text = p.cod_receta::text
    UNION ALL
    SELECT s.fecha, p.cod_ingrediente, s.cantidad * p.cantidad_por_venta
    FROM vendidos s
    JOIN carta_productos p ON p.cod_producto::text = s.cod_producto::text AND p.tipo::text = 'REVENTA'::text
)
SELECT di.fecha, b.cod_ingrediente_base AS cod_ingrediente, sum(di.cantidad * b.factor) AS cantidad
FROM directo di
JOIN v_ingrediente_base b ON b.cod_ingrediente::text = di.cod_ingrediente::text
GROUP BY di.fecha, b.cod_ingrediente_base;

-- 3. Stock actual
CREATE OR REPLACE VIEW v_stock_actual WITH (security_invoker = true) AS
WITH ultimo_conteo AS (
    SELECT DISTINCT ON (cd.cod_ingrediente) cd.cod_ingrediente, c.fecha, cd.cantidad_contada
    FROM conteo_detalle cd
    JOIN conteos_inventario c ON c.id_conteo = cd.id_conteo
    ORDER BY cd.cod_ingrediente, c.fecha DESC
), movimientos AS MATERIALIZED (
    -- Se calculan UNA sola vez (antes se recalculaban por cada ingrediente)
    SELECT m.cod_ingrediente, m.fecha, sum(m.cantidad) AS cantidad
    FROM v_movimientos_inventario m
    GROUP BY m.cod_ingrediente, m.fecha
), stock AS (
    SELECT i_1.cod_ingrediente, uc.fecha AS fecha_ultimo_conteo,
           COALESCE(uc.cantidad_contada, 0::numeric) + COALESCE(sum(m.cantidad), 0::numeric) AS stock_teorico
    FROM ingredientes i_1
    LEFT JOIN ultimo_conteo uc ON uc.cod_ingrediente::text = i_1.cod_ingrediente::text
    LEFT JOIN movimientos m ON m.cod_ingrediente::text = i_1.cod_ingrediente::text
                           AND m.fecha > COALESCE(uc.fecha, '-infinity'::date)
    WHERE i_1.cod_receta IS NULL
    GROUP BY i_1.cod_ingrediente, uc.fecha, uc.cantidad_contada
)
SELECT i.cod_ingrediente, i.nombre, i.categoria, i.cod_unidad, i.activo, s.fecha_ultimo_conteo,
       s.stock_teorico, i.stock_minimo,
       i.activo AND s.stock_teorico <= i.stock_minimo AS bajo_minimo,
       s.stock_teorico * ci.costo_unitario_ultimo AS stock_valorizado
FROM ingredientes i
JOIN stock s ON s.cod_ingrediente::text = i.cod_ingrediente::text
LEFT JOIN v_costo_compra ci ON ci.cod_ingrediente::text = i.cod_ingrediente::text;

COMMIT;
