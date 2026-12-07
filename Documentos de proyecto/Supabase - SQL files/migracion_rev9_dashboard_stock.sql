-- ============================================================================
-- Gestor CSP · Migración rev9 (2026-12-07): Dashboard y ajuste de stock
--
--   * ajustes_app: configuraciones de texto de la app. Por ahora, el link del
--     informe de Looker Studio (Data Studio) que se muestra en el Dashboard.
--     Lo editan el Gerente y el Administrador en Configuración.
--   * ajustar_stock(): guarda el stock REAL de uno o varios ingredientes en
--     una fecha (queda como conteo físico de ese día: el stock se recalcula
--     desde ahí). Todo o nada.
--   * eliminar_ajuste_stock(): deshace el ajuste de un ingrediente en una fecha.
--
-- No borra ni cambia datos existentes. Se puede ejecutar más de una vez.
-- ============================================================================

-- ---------------------------------------------------------------- Ajustes de la app
CREATE TABLE IF NOT EXISTS ajustes_app (
    clave            VARCHAR(40) PRIMARY KEY,
    valor            TEXT,
    descripcion      TEXT,
    actualizado_en   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actualizado_por  UUID REFERENCES usuarios(id) ON DELETE SET NULL,
    -- Solo se aceptan informes de Looker Studio (se muestran dentro de la app)
    CONSTRAINT ck_ajuste_looker CHECK (
        clave <> 'LOOKER_URL' OR valor IS NULL
        OR valor ~ '^https://(lookerstudio|datastudio)\.google\.com/embed/reporting/[A-Za-z0-9_-]+(/page/[A-Za-z0-9_-]+)?$')
);

INSERT INTO ajustes_app (clave, valor, descripcion) VALUES
    ('LOOKER_URL', NULL, 'Link para insertar el informe de Looker Studio en el Dashboard')
ON CONFLICT (clave) DO NOTHING;

-- Quién y cuándo lo cambió
CREATE OR REPLACE FUNCTION fn_ajustes_app_firma() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
    NEW.actualizado_en := NOW();
    NEW.actualizado_por := (SELECT id FROM usuarios WHERE id = auth.uid());
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_ajustes_app_firma ON ajustes_app;
CREATE TRIGGER trg_ajustes_app_firma
    BEFORE INSERT OR UPDATE ON ajustes_app
    FOR EACH ROW EXECUTE FUNCTION fn_ajustes_app_firma();

DROP TRIGGER IF EXISTS trg_auditoria ON ajustes_app;
CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON ajustes_app
    FOR EACH ROW EXECUTE FUNCTION fn_auditoria('clave');

ALTER TABLE ajustes_app ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lectura ON ajustes_app;
CREATE POLICY lectura ON ajustes_app FOR SELECT TO authenticated
    USING ((SELECT es_usuario_activo()));
DROP POLICY IF EXISTS escritura ON ajustes_app;
CREATE POLICY escritura ON ajustes_app FOR UPDATE TO authenticated
    USING ((SELECT puede_cargar())) WITH CHECK ((SELECT puede_cargar()));

REVOKE ALL ON ajustes_app FROM anon;
GRANT SELECT, UPDATE ON ajustes_app TO authenticated;
GRANT ALL ON ajustes_app TO service_role;

-- ---------------------------------------------------------------- Ajustar stock
-- p_items: [{cod_ingrediente, cantidad}]  cantidad = stock real al CIERRE de
-- p_fecha, en la unidad del ingrediente. Si ese día ya tiene un ajuste o conteo,
-- se suma a él (y reemplaza la cantidad del mismo ingrediente).
-- Corre con los permisos de quien la llama (RLS): solo Gerente y Administrador.
CREATE OR REPLACE FUNCTION ajustar_stock(p_fecha DATE, p_items JSONB, p_observacion TEXT DEFAULT NULL)
RETURNS INT
LANGUAGE plpgsql SET search_path = public AS $$
DECLARE
    v_id      BIGINT;
    v_i       JSONB;
    v_cod     TEXT;
    v_cant    NUMERIC;
    v_nombre  TEXT;
    v_receta  TEXT;
    v_vistos  TEXT[] := '{}';
    v_obs     TEXT := NULLIF(btrim(COALESCE(p_observacion, '')), '');
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden ajustar el stock.' USING ERRCODE = '42501';
    END IF;
    IF p_fecha IS NULL OR p_fecha > hoy() THEN
        RAISE EXCEPTION 'La fecha del ajuste no puede ser futura.';
    END IF;
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'No hay cambios de stock para guardar.';
    END IF;

    INSERT INTO conteos_inventario (fecha, responsable, observacion)
    VALUES (p_fecha, (SELECT nombre FROM usuarios WHERE id = auth.uid()), v_obs)
    ON CONFLICT (fecha) DO UPDATE
        SET observacion = CASE
                WHEN v_obs IS NULL THEN conteos_inventario.observacion
                WHEN conteos_inventario.observacion IS NULL THEN v_obs
                ELSE conteos_inventario.observacion || ' · ' || v_obs END
    RETURNING id_conteo INTO v_id;

    FOR v_i IN SELECT * FROM jsonb_array_elements(p_items) LOOP
        v_cod := v_i ->> 'cod_ingrediente';
        SELECT nombre, cod_receta INTO v_nombre, v_receta FROM ingredientes WHERE cod_ingrediente = v_cod;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'No existe el ingrediente %.', COALESCE(v_cod, '(vacío)');
        END IF;
        IF v_receta IS NOT NULL THEN
            RAISE EXCEPTION '"%" se prepara con receta: su stock se controla con los ingredientes con que se hace.', v_nombre;
        END IF;
        IF v_cod = ANY (v_vistos) THEN
            RAISE EXCEPTION '"%" aparece dos veces.', v_nombre;
        END IF;
        v_vistos := v_vistos || v_cod;
        BEGIN
            v_cant := (v_i ->> 'cantidad')::NUMERIC;
        EXCEPTION WHEN invalid_text_representation THEN
            v_cant := NULL;
        END;
        IF v_cant IS NULL OR v_cant < 0 THEN
            RAISE EXCEPTION 'El stock de "%" debe ser un número igual o mayor que 0.', v_nombre;
        END IF;
        INSERT INTO conteo_detalle (id_conteo, cod_ingrediente, cantidad_contada)
        VALUES (v_id, v_cod, v_cant)
        ON CONFLICT (id_conteo, cod_ingrediente) DO UPDATE SET cantidad_contada = EXCLUDED.cantidad_contada;
    END LOOP;

    RETURN cardinality(v_vistos);
END $$;

-- Deshace el ajuste (o conteo) de un ingrediente en una fecha. Si el día queda
-- sin ingredientes, se borra también el día.
CREATE OR REPLACE FUNCTION eliminar_ajuste_stock(p_fecha DATE, p_cod_ingrediente TEXT)
RETURNS VOID
LANGUAGE plpgsql SET search_path = public AS $$
DECLARE
    v_id BIGINT;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden deshacer ajustes de stock.' USING ERRCODE = '42501';
    END IF;
    SELECT id_conteo INTO v_id FROM conteos_inventario WHERE fecha = p_fecha;
    DELETE FROM conteo_detalle WHERE id_conteo = v_id AND cod_ingrediente = p_cod_ingrediente;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No hay un ajuste de ese ingrediente el %.', to_char(p_fecha, 'DD-MM-YYYY');
    END IF;
    DELETE FROM conteos_inventario c
     WHERE c.id_conteo = v_id AND NOT EXISTS (SELECT 1 FROM conteo_detalle d WHERE d.id_conteo = v_id);
END $$;

REVOKE EXECUTE ON FUNCTION ajustar_stock(DATE, JSONB, TEXT), eliminar_ajuste_stock(DATE, TEXT) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION ajustar_stock(DATE, JSONB, TEXT), eliminar_ajuste_stock(DATE, TEXT) TO authenticated, service_role;

NOTIFY pgrst, 'reload schema';
