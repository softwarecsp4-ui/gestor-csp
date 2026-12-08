-- ============================================================================
-- Gestor CSP · Migración a la revisión 5 del esquema v2
--   * Recepción por línea: cantidad facturada vs recibida, estado OK /
--     FALTANTE / SOBRANTE; la compra queda COMPLETA o CON_DIFERENCIAS.
--   * Totales de la compra (neto, IVA, total) calculados desde sus líneas.
--   * Compras sin documento: tipo SIN_DOCUMENTO con folio automático.
-- Ejecutar UNA vez en un proyecto creado con la revisión 4.
-- ============================================================================
BEGIN;

-- 0. Auditoría: no registrar los campos que se recalculan solos (va primero ----
--    para que la propia migración no llene la auditoría)
CREATE OR REPLACE FUNCTION fn_auditoria() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
    v_old JSONB := to_jsonb(OLD);
    v_new JSONB;
    v_cambios JSONB := '{}'::JSONB;
    v_registro TEXT := '';
    k TEXT;
    i INT;
BEGIN
    FOR i IN 0 .. TG_NARGS - 1 LOOP
        v_registro := v_registro || CASE WHEN i > 0 THEN '|' ELSE '' END
                      || COALESCE(v_old ->> TG_ARGV[i], '');
    END LOOP;

    IF TG_OP = 'UPDATE' THEN
        v_new := to_jsonb(NEW);
        FOR k IN SELECT jsonb_object_keys(v_new) LOOP
            IF k <> 'id_carga'
               AND NOT (TG_TABLE_NAME = 'compras' AND k IN
                        ('monto_neto', 'monto_iva', 'monto_total', 'estado_recepcion'))
               AND (v_new -> k) IS DISTINCT FROM (v_old -> k) THEN
                v_cambios := v_cambios || jsonb_build_object(
                    k, jsonb_build_object('antes', v_old -> k, 'despues', v_new -> k));
            END IF;
        END LOOP;
        IF v_cambios = '{}'::JSONB THEN
            RETURN NULL;
        END IF;
    ELSE
        v_cambios := v_old;
    END IF;

    INSERT INTO auditoria_cambios (tabla, registro, operacion, cambios)
    VALUES (TG_TABLE_NAME, v_registro, TG_OP, v_cambios);
    RETURN NULL;
END $fn$;

-- 1. Tipo de documento: se agrega SIN_DOCUMENTO -------------------------------
ALTER TABLE compras DROP CONSTRAINT compras_tipo_documento_check;
ALTER TABLE compras ADD CONSTRAINT compras_tipo_documento_check
    CHECK (tipo_documento IN ('FACTURA', 'BOLETA', 'GUIA_DESPACHO', 'SIN_DOCUMENTO', 'OTRO'));

CREATE OR REPLACE FUNCTION fn_folio_sin_documento() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_n INT := 1;
    v_base TEXT;
BEGIN
    IF NEW.tipo_documento = 'SIN_DOCUMENTO' AND NULLIF(TRIM(NEW.folio), '') IS NULL THEN
        v_base := 'SD-' || TO_CHAR(NEW.fecha_emision, 'YYYYMMDD') || '-';
        WHILE EXISTS (SELECT 1 FROM compras
                      WHERE rut_proveedor = NEW.rut_proveedor
                        AND tipo_documento = 'SIN_DOCUMENTO'
                        AND folio = v_base || v_n) LOOP
            v_n := v_n + 1;
        END LOOP;
        NEW.folio := v_base || v_n;
    END IF;
    IF NULLIF(TRIM(NEW.folio), '') IS NULL THEN
        RAISE EXCEPTION 'Falta el N° Boleta/Factura (solo las compras SIN_DOCUMENTO lo generan solas)';
    END IF;
    NEW.folio := TRIM(NEW.folio);
    RETURN NEW;
END $fn$;

DROP TRIGGER IF EXISTS trg_compras_folio ON compras;
CREATE TRIGGER trg_compras_folio
    BEFORE INSERT OR UPDATE OF tipo_documento, folio ON compras
    FOR EACH ROW EXECUTE FUNCTION fn_folio_sin_documento();

-- 2. Líneas: cantidad facturada / recibida / estado ---------------------------
DROP TRIGGER IF EXISTS trg_compra_detalle_fecha_recepcion ON compra_detalle;
DROP TRIGGER IF EXISTS trg_compra_detalle_recepcion ON compra_detalle;
DROP FUNCTION IF EXISTS fn_fecha_recepcion();
DROP FUNCTION IF EXISTS fn_recalcular_recepcion();

ALTER TABLE compra_detalle RENAME COLUMN cantidad_pedida TO cantidad_facturada;
ALTER TABLE compra_detalle RENAME CONSTRAINT compra_detalle_cantidad_pedida_check
    TO compra_detalle_cantidad_facturada_check;

UPDATE compra_detalle SET cantidad_recibida = cantidad_facturada WHERE cantidad_recibida IS NULL;
ALTER TABLE compra_detalle ALTER COLUMN cantidad_recibida SET NOT NULL;
ALTER TABLE compra_detalle ADD COLUMN estado_linea VARCHAR(10) GENERATED ALWAYS AS (
    CASE WHEN cantidad_recibida = cantidad_facturada THEN 'OK'
         WHEN cantidad_recibida < cantidad_facturada THEN 'FALTANTE'
         ELSE 'SOBRANTE' END) STORED;

CREATE OR REPLACE FUNCTION fn_defaults_linea_compra() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $fn$
BEGIN
    -- Se corrige lo facturado de una línea que había llegado completa (ej. se
    -- digitó 20 kg y eran 2): lo recibido se corrige igual, si no el stock
    -- seguiría sumando la cantidad equivocada.
    IF TG_OP = 'UPDATE'
       AND NEW.cantidad_facturada IS DISTINCT FROM OLD.cantidad_facturada
       AND NEW.cantidad_recibida IS NOT DISTINCT FROM OLD.cantidad_recibida
       AND OLD.cantidad_recibida = OLD.cantidad_facturada THEN
        NEW.cantidad_recibida := NEW.cantidad_facturada;
    END IF;
    NEW.cantidad_recibida := COALESCE(NEW.cantidad_recibida, NEW.cantidad_facturada);
    RETURN NEW;
END $fn$;

DROP TRIGGER IF EXISTS trg_compra_detalle_defaults ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_defaults
    BEFORE INSERT OR UPDATE OF cantidad_recibida, cantidad_facturada ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_defaults_linea_compra();

-- 3. Estado de la compra: COMPLETA / CON_DIFERENCIAS ---------------------------
ALTER TABLE compras DROP CONSTRAINT compras_estado_recepcion_check;
UPDATE compras SET estado_recepcion = 'COMPLETA';
ALTER TABLE compras ALTER COLUMN estado_recepcion TYPE VARCHAR(20);
ALTER TABLE compras ALTER COLUMN estado_recepcion SET DEFAULT 'COMPLETA';
ALTER TABLE compras ADD CONSTRAINT compras_estado_recepcion_check
    CHECK (estado_recepcion IN ('COMPLETA', 'CON_DIFERENCIAS'));

-- 4. Totales y estado calculados desde las líneas ------------------------------
CREATE OR REPLACE FUNCTION recalcular_compra(p_id_compra BIGINT) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE
    v_tipo   TEXT;
    v_suma   NUMERIC;
    v_ok     BOOLEAN;
    v_iva    NUMERIC := (SELECT valor FROM parametros WHERE clave = 'IVA');
    v_neto   NUMERIC;
    v_total  NUMERIC;
BEGIN
    SELECT tipo_documento INTO v_tipo FROM compras WHERE id_compra = p_id_compra;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT COALESCE(SUM(subtotal), 0), COALESCE(BOOL_AND(estado_linea = 'OK'), TRUE)
      INTO v_suma, v_ok
      FROM compra_detalle WHERE id_compra = p_id_compra;

    IF v_tipo IN ('FACTURA', 'GUIA_DESPACHO') THEN
        v_neto  := ROUND(v_suma);
        v_total := v_neto + ROUND(v_suma * v_iva);
    ELSIF v_tipo = 'BOLETA' THEN
        v_total := ROUND(v_suma);
        v_neto  := ROUND(v_total / (1 + v_iva));
    ELSE
        v_total := ROUND(v_suma);
        v_neto  := v_total;
    END IF;

    UPDATE compras
       SET monto_neto = v_neto, monto_iva = v_total - v_neto, monto_total = v_total,
           estado_recepcion = CASE WHEN v_ok THEN 'COMPLETA' ELSE 'CON_DIFERENCIAS' END
     WHERE id_compra = p_id_compra
       AND (monto_neto, monto_iva, monto_total, estado_recepcion) IS DISTINCT FROM
           (v_neto, v_total - v_neto, v_total, CASE WHEN v_ok THEN 'COMPLETA' ELSE 'CON_DIFERENCIAS' END);
END $fn$;

CREATE OR REPLACE FUNCTION fn_recalcular_compra() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
BEGIN
    IF TG_TABLE_NAME = 'compras' THEN
        PERFORM recalcular_compra(NEW.id_compra);
    ELSE
        PERFORM recalcular_compra(COALESCE(NEW.id_compra, OLD.id_compra));
        IF TG_OP = 'UPDATE' AND NEW.id_compra <> OLD.id_compra THEN
            PERFORM recalcular_compra(OLD.id_compra);
        END IF;
    END IF;
    RETURN NULL;
END $fn$;

DROP TRIGGER IF EXISTS trg_compra_detalle_totales ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_totales
    AFTER INSERT OR DELETE OR UPDATE ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_recalcular_compra();
DROP TRIGGER IF EXISTS trg_compras_totales ON compras;
CREATE TRIGGER trg_compras_totales
    AFTER UPDATE OF tipo_documento ON compras
    FOR EACH ROW EXECUTE FUNCTION fn_recalcular_compra();

-- 5. Corrección de lo recibido ------------------------------------------------
CREATE OR REPLACE FUNCTION actualizar_recepcion(
    p_id_detalle BIGINT, p_cantidad_recibida NUMERIC,
    p_observacion TEXT DEFAULT NULL, p_fecha_recepcion DATE DEFAULT NULL
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
BEGIN
    IF NOT es_usuario_activo() THEN
        RAISE EXCEPTION 'Usuario no autorizado';
    END IF;
    IF p_cantidad_recibida IS NULL OR p_cantidad_recibida < 0 THEN
        RAISE EXCEPTION 'Indica una cantidad recibida (0 o más)';
    END IF;
    UPDATE compra_detalle
       SET cantidad_recibida = p_cantidad_recibida,
           fecha_recepcion = COALESCE(p_fecha_recepcion, fecha_recepcion),
           observacion = COALESCE(p_observacion, observacion)
     WHERE id_detalle = p_id_detalle;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Línea de compra % no existe', p_id_detalle;
    END IF;
END $fn$;

-- 6. Permisos de las funciones nuevas y recálculo de las compras existentes ----
GRANT EXECUTE ON FUNCTION recalcular_compra(BIGINT), fn_recalcular_compra(),
    fn_defaults_linea_compra(), fn_folio_sin_documento() TO authenticated, service_role;
SELECT recalcular_compra(id_compra) FROM compras;

COMMIT;
