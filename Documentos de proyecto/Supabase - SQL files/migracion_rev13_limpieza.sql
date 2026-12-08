-- ============================================================================
-- GESTOR CSP · Migración rev13 · Limpieza de tablas sin uso
-- ============================================================================
-- Qué hace
--   Elimina 4 tablas que ninguna pantalla ni carga de la app llena:
--     * mermas                  → las pérdidas se miden con los conteos físicos
--                                 (Inventario → Ajustar stock y KPI de pérdidas).
--     * gastos_operacionales    → la app solo registra compras de mercadería.
--     * categorias_gasto        → catálogo de la tabla anterior.
--     * historial_precios_carta → la llenaba un trigger, pero nada la leía.
--   Antes de borrarlas, quita de las vistas, triggers y funciones las partes que
--   las mencionaban (siempre devolvían vacío, así que los resultados no cambian).
--
-- Orden de aplicación
--   1. Publicar primero la versión de la app que ya no consulta estas tablas.
--   2. Después correr este archivo: SQL Editor de Supabase → pegar todo → Run.
--   Requiere rev5 … rev12. Es atómico (todo o nada) y re-ejecutable.
--
-- Sin CASCADE a propósito: si alguna otra vista dependiera de estas tablas,
-- la migración se detiene con error y no borra nada.
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------- Vistas
-- Movimientos de inventario: compras recibidas y consumo por ventas.
-- (Las mermas ya no se registran aparte: la diferencia la corrige el conteo físico.)
CREATE OR REPLACE VIEW v_movimientos_inventario WITH (security_invoker = true) AS
SELECT COALESCE(d.fecha_recepcion, c.fecha_emision) AS fecha, d.cod_ingrediente,
       'COMPRA'::TEXT AS tipo,
       convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_recibida, d.cod_unidad) AS cantidad,
       c.tipo_documento || ' ' || c.folio AS referencia
FROM compra_detalle d
JOIN compras c ON c.id_compra = d.id_compra
WHERE COALESCE(d.cantidad_recibida, 0) > 0
UNION ALL
SELECT fecha, cod_ingrediente, 'CONSUMO_VENTAS', -SUM(cantidad), 'Ventas del día'
FROM v_consumo_teorico
GROUP BY fecha, cod_ingrediente;

-- Documentos por pagar: solo compras (se mantiene la columna `origen` por compatibilidad)
CREATE OR REPLACE VIEW v_cuentas_por_pagar WITH (security_invoker = true) AS
WITH docs AS (
    SELECT 'COMPRA'::TEXT AS origen, c.id_compra AS id_documento, c.rut_proveedor,
           c.tipo_documento, c.folio, c.fecha_emision, c.fecha_vencimiento,
           c.monto_total, c.estado_pago
    FROM compras c
)
SELECT d.*, pr.nombre AS proveedor,
       d.fecha_vencimiento - hoy() AS dias_para_vencer,
       CASE
           WHEN d.fecha_vencimiento IS NULL THEN 'SIN_VENCIMIENTO'
           WHEN d.fecha_vencimiento < hoy() THEN 'VENCIDO'
           WHEN d.fecha_vencimiento <= hoy()
                + (SELECT valor::INT FROM parametros WHERE clave = 'DIAS_ALERTA_VENCIMIENTO')
                THEN 'POR_VENCER'
           ELSE 'AL_DIA'
       END AS situacion
FROM docs d
LEFT JOIN proveedores pr ON pr.rut_proveedor = d.rut_proveedor
WHERE d.estado_pago <> 'PAGADO';

-- ---------------------------------------------------------------- Unidad de stock protegida (sin mermas)
CREATE OR REPLACE FUNCTION fn_proteger_unidad_ingrediente() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NEW.cod_unidad IS DISTINCT FROM OLD.cod_unidad AND (
           OLD.cod_receta IS NOT NULL
        OR EXISTS (SELECT 1 FROM compra_detalle WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM detalle_receta WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM conteo_detalle WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM conversiones_ingrediente WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM carta_productos WHERE cod_ingrediente = OLD.cod_ingrediente)) THEN
        RAISE EXCEPTION 'No se puede cambiar la unidad de stock de "%": ya tiene compras, recetas, conteos '
                        'o equivalencias. Si está mal, desactívalo y crea uno nuevo.', OLD.nombre
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- Historial de precios de la carta
DROP TRIGGER IF EXISTS trg_carta_historial_precio ON carta_productos;
DROP FUNCTION IF EXISTS fn_historial_precio();

-- ---------------------------------------------------------------- Tablas
-- Sus índices, políticas RLS, triggers (auditoría, fecha de pago) y claves
-- foráneas se eliminan junto con cada tabla.
DROP TABLE IF EXISTS mermas;
DROP TABLE IF EXISTS gastos_operacionales;
DROP TABLE IF EXISTS categorias_gasto;
DROP TABLE IF EXISTS historial_precios_carta;

COMMIT;

-- Comprobación (opcional): debe devolver 0 filas.
-- SELECT table_name FROM information_schema.tables
--  WHERE table_schema = 'public'
--    AND table_name IN ('mermas', 'gastos_operacionales', 'categorias_gasto', 'historial_precios_carta');
