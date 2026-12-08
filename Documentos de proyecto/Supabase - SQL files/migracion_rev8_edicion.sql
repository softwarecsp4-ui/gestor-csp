-- ============================================================================
-- Gestor CSP · Migración rev8 (2026-12-06): edición en los módulos
--
--   * guardar_compra(): guarda la edición de una compra (cabecera + productos)
--     en una sola transacción: si algo falla, la compra queda como estaba.
--   * La unidad de stock de un ingrediente no se puede cambiar si ya se usa
--     (compras, recetas, conteos, mermas, equivalencias o carta): el stock y
--     los costos quedarían mal calculados.
--
-- No cambia tablas ni datos. Se puede ejecutar más de una vez.
-- ============================================================================

-- ---------------------------------------------------------------- Editar compra
-- p_cabecera: {folio, fecha_emision, fecha_vencimiento, estado_pago, fecha_pago,
--              medio_pago, observacion}  (proveedor y tipo NO se cambian)
-- p_lineas:   [{id_detalle?, cod_ingrediente, cod_unidad, cantidad_facturada,
--               precio_unitario, cantidad_recibida?, observacion?}]
--   con id_detalle  → se actualiza (ingrediente y unidad no cambian)
--   sin id_detalle  → producto nuevo
--   las líneas actuales que no vienen → se eliminan
-- Corre con los permisos de quien la llama (RLS): solo Gerente y Administrador.
CREATE OR REPLACE FUNCTION guardar_compra(p_id_compra BIGINT, p_cabecera JSONB, p_lineas JSONB)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $$
DECLARE
    v_tipo    TEXT;
    v_folio   TEXT;
    v_l       JSONB;
    v_ids     BIGINT[];
    v_nombre  TEXT;
    v_res     JSONB;
BEGIN
    IF NOT puede_cargar() THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden editar compras.' USING ERRCODE = '42501';
    END IF;
    SELECT tipo_documento, folio INTO v_tipo, v_folio FROM compras WHERE id_compra = p_id_compra FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La compra ya no existe (¿la eliminó otra persona?). Actualiza los datos.';
    END IF;
    IF jsonb_typeof(p_lineas) IS DISTINCT FROM 'array' OR jsonb_array_length(p_lineas) = 0 THEN
        RAISE EXCEPTION 'La compra debe tener al menos un producto. Para borrarla completa usa "Eliminar compra".';
    END IF;

    -- Cabecera
    BEGIN
        UPDATE compras SET
            folio             = COALESCE(NULLIF(TRIM(p_cabecera ->> 'folio'), ''),
                                         CASE WHEN v_tipo = 'SIN_DOCUMENTO' THEN v_folio END),
            fecha_emision     = (p_cabecera ->> 'fecha_emision')::DATE,
            fecha_vencimiento = NULLIF(p_cabecera ->> 'fecha_vencimiento', '')::DATE,
            estado_pago       = COALESCE(p_cabecera ->> 'estado_pago', 'PENDIENTE'),
            fecha_pago        = CASE WHEN p_cabecera ->> 'estado_pago' = 'PAGADO'
                                     THEN NULLIF(p_cabecera ->> 'fecha_pago', '')::DATE END,
            medio_pago        = NULLIF(p_cabecera ->> 'medio_pago', ''),
            observacion       = NULLIF(TRIM(p_cabecera ->> 'observacion'), '')
        WHERE id_compra = p_id_compra;
    EXCEPTION WHEN unique_violation THEN
        RAISE EXCEPTION 'Ya existe otra compra de este proveedor con el mismo tipo y N° (%).', p_cabecera ->> 'folio';
    END;

    -- Productos que se quitaron
    SELECT COALESCE(array_agg((x ->> 'id_detalle')::BIGINT), '{}')
      INTO v_ids
      FROM jsonb_array_elements(p_lineas) x
     WHERE NULLIF(x ->> 'id_detalle', '') IS NOT NULL;
    DELETE FROM compra_detalle WHERE id_compra = p_id_compra AND id_detalle <> ALL (v_ids);

    -- Productos que se mantienen
    FOR v_l IN SELECT x FROM jsonb_array_elements(p_lineas) x WHERE NULLIF(x ->> 'id_detalle', '') IS NOT NULL LOOP
        UPDATE compra_detalle SET
            cantidad_facturada = (v_l ->> 'cantidad_facturada')::NUMERIC,
            precio_unitario    = (v_l ->> 'precio_unitario')::NUMERIC,
            cantidad_recibida  = COALESCE((v_l ->> 'cantidad_recibida')::NUMERIC, (v_l ->> 'cantidad_facturada')::NUMERIC),
            observacion        = NULLIF(TRIM(v_l ->> 'observacion'), '')
        WHERE id_detalle = (v_l ->> 'id_detalle')::BIGINT AND id_compra = p_id_compra;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Un producto de la compra ya no existe (¿lo editó otra persona?). Actualiza los datos.';
        END IF;
    END LOOP;

    -- Productos nuevos
    FOR v_l IN SELECT x FROM jsonb_array_elements(p_lineas) x WHERE NULLIF(x ->> 'id_detalle', '') IS NULL LOOP
        SELECT nombre INTO v_nombre FROM ingredientes
         WHERE cod_ingrediente = v_l ->> 'cod_ingrediente' AND activo;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'El ingrediente elegido no existe o está desactivado.';
        END IF;
        IF convertir_a_unidad_ingrediente(v_l ->> 'cod_ingrediente', 1, v_l ->> 'cod_unidad') IS NULL THEN
            RAISE EXCEPTION '"%" no se puede comprar en %: falta su equivalencia (Inventario → Equivalencias).',
                v_nombre, v_l ->> 'cod_unidad';
        END IF;
        BEGIN
            INSERT INTO compra_detalle (id_compra, cod_ingrediente, cod_unidad, cantidad_facturada,
                                        precio_unitario, cantidad_recibida, observacion)
            VALUES (p_id_compra, v_l ->> 'cod_ingrediente', v_l ->> 'cod_unidad',
                    (v_l ->> 'cantidad_facturada')::NUMERIC, (v_l ->> 'precio_unitario')::NUMERIC,
                    (v_l ->> 'cantidad_recibida')::NUMERIC, NULLIF(TRIM(v_l ->> 'observacion'), ''));
        EXCEPTION WHEN unique_violation THEN
            RAISE EXCEPTION '"%" aparece dos veces en la compra: súmalo en una sola línea.', v_nombre;
        END;
    END LOOP;

    SELECT jsonb_build_object('neto', monto_neto, 'iva', monto_iva, 'total', monto_total,
                              'estado_recepcion', estado_recepcion)
      INTO v_res FROM compras WHERE id_compra = p_id_compra;
    RETURN v_res;
END $$;

REVOKE ALL ON FUNCTION guardar_compra(BIGINT, JSONB, JSONB) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION guardar_compra(BIGINT, JSONB, JSONB) TO authenticated, service_role;

-- ---------------------------------------------------------------- Unidad de stock protegida
CREATE OR REPLACE FUNCTION fn_proteger_unidad_ingrediente() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NEW.cod_unidad IS DISTINCT FROM OLD.cod_unidad AND (
           OLD.cod_receta IS NOT NULL
        OR EXISTS (SELECT 1 FROM compra_detalle WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM detalle_receta WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM conteo_detalle WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM mermas WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM conversiones_ingrediente WHERE cod_ingrediente = OLD.cod_ingrediente)
        OR EXISTS (SELECT 1 FROM carta_productos WHERE cod_ingrediente = OLD.cod_ingrediente)) THEN
        RAISE EXCEPTION 'No se puede cambiar la unidad de stock de "%": ya tiene compras, recetas, conteos, '
                        'mermas o equivalencias. Si está mal, desactívalo y crea uno nuevo.', OLD.nombre
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_ingrediente_unidad ON ingredientes;
CREATE TRIGGER trg_ingrediente_unidad
    BEFORE UPDATE OF cod_unidad ON ingredientes
    FOR EACH ROW EXECUTE FUNCTION fn_proteger_unidad_ingrediente();

NOTIFY pgrst, 'reload schema';
