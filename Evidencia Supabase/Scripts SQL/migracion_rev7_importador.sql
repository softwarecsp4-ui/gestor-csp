-- ============================================================================
-- Gestor CSP · Migración a la revisión 7 del esquema v2: importador
--   * importar_plantilla(archivo, hash, datos): carga una plantilla completa
--     (proveedores, ingredientes con su envase, compras con sus líneas) en UNA
--     transacción: si algo falla, no se guarda nada. Orden de dependencias:
--     proveedores → ingredientes → compras, así una compra puede usar un
--     proveedor o ingrediente nuevo del mismo archivo. Queda registrada en
--     `cargas` (quién, cuándo, archivo, filas).
--   * revertir_carga(id_carga): borra lo que creó esa carga y la marca
--     REVERTIDA. No se puede si sus proveedores o ingredientes ya se usan en
--     otros registros.
--   Ambas corren con los permisos de quien las llama: solo Gerente y
--   Administrador (RLS). Los borrados al revertir quedan en la auditoría.
--
-- Se ejecuta UNA vez sobre una base en revisión 6. Es re-ejecutable.
-- ============================================================================
BEGIN;

CREATE OR REPLACE FUNCTION importar_plantilla(p_archivo TEXT, p_hash TEXT, p_datos JSONB)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_carga      BIGINT;
    v_modulos    TEXT[];
    v_lista      TEXT;
    v_cod        TEXT;
    v_id_compra  BIGINT;
    v_prov       INT := 0;
    v_ing        INT := 0;
    v_conv       INT := 0;
    v_comp       INT := 0;
    v_lin        INT := 0;
    r            JSONB;
    l            JSONB;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden cargar planillas.'
            USING ERRCODE = '42501';
    END IF;
    p_datos := COALESCE(p_datos, '{}'::JSONB);
    v_modulos := ARRAY(SELECT k FROM unnest(ARRAY['proveedores', 'ingredientes', 'compras']) AS k
                       WHERE jsonb_array_length(COALESCE(p_datos -> k, '[]'::JSONB)) > 0);
    IF cardinality(v_modulos) = 0 THEN
        RAISE EXCEPTION 'La planilla no tiene datos para cargar.';
    END IF;

    -- Lo que ya existe se rechaza (la plantilla solo crea registros nuevos)
    SELECT string_agg(x ->> 'rut_proveedor', ', ') INTO v_lista
      FROM jsonb_array_elements(COALESCE(p_datos -> 'proveedores', '[]'::JSONB)) x
     WHERE EXISTS (SELECT 1 FROM proveedores p WHERE p.rut_proveedor = x ->> 'rut_proveedor');
    IF v_lista IS NOT NULL THEN
        RAISE EXCEPTION 'Estos proveedores ya existen: %. Para corregirlos, edítalos en la app.', v_lista
            USING ERRCODE = '23505';
    END IF;
    SELECT string_agg(x ->> 'nombre', ', ') INTO v_lista
      FROM jsonb_array_elements(COALESCE(p_datos -> 'ingredientes', '[]'::JSONB)) x
     WHERE EXISTS (SELECT 1 FROM ingredientes i WHERE i.nombre_normalizado = x ->> 'nombre_normalizado');
    IF v_lista IS NOT NULL THEN
        RAISE EXCEPTION 'Estos ingredientes ya existen: %. Para corregirlos, edítalos en la app.', v_lista
            USING ERRCODE = '23505';
    END IF;
    SELECT string_agg(x ->> 'folio', ', ') INTO v_lista
      FROM jsonb_array_elements(COALESCE(p_datos -> 'compras', '[]'::JSONB)) x
     WHERE NULLIF(x ->> 'folio', '') IS NOT NULL
       AND EXISTS (SELECT 1 FROM compras c
                    WHERE c.rut_proveedor = x ->> 'rut_proveedor'
                      AND c.tipo_documento = x ->> 'tipo_documento'
                      AND c.folio = btrim(x ->> 'folio'));
    IF v_lista IS NOT NULL THEN
        RAISE EXCEPTION 'Estas boletas/facturas ya están cargadas (N°): %. Para corregirlas, edítalas en Compras.', v_lista
            USING ERRCODE = '23505';
    END IF;

    INSERT INTO cargas (tipo_planilla, nombre_archivo, hash_archivo, estado)
    VALUES (CASE WHEN cardinality(v_modulos) > 1 THEN 'LIBRO_COMPLETO' ELSE upper(v_modulos[1]) END,
            left(COALESCE(NULLIF(btrim(p_archivo), ''), 'Planilla sin nombre'), 255),
            NULLIF(p_hash, ''), 'PROCESANDO')
    RETURNING id_carga INTO v_carga;

    -- 1. Proveedores
    INSERT INTO proveedores (rut_proveedor, nombre, giro, contacto, telefono, email, direccion, id_carga)
    SELECT x.rut_proveedor, x.nombre, x.giro, x.contacto, x.telefono, x.email, x.direccion, v_carga
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'proveedores', '[]'::JSONB))
           AS x(rut_proveedor TEXT, nombre TEXT, giro TEXT, contacto TEXT, telefono TEXT,
                email TEXT, direccion TEXT);
    GET DIAGNOSTICS v_prov = ROW_COUNT;

    -- 2. Ingredientes (código automático) y su envase de compra
    FOR r IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'ingredientes', '[]'::JSONB)) LOOP
        INSERT INTO ingredientes (nombre, nombre_normalizado, categoria, cod_unidad, stock_minimo,
                                  es_elaborado, id_carga)
        VALUES (r ->> 'nombre', r ->> 'nombre_normalizado', NULLIF(r ->> 'categoria', ''),
                r ->> 'cod_unidad', COALESCE((r ->> 'stock_minimo')::NUMERIC, 0),
                COALESCE((r ->> 'es_elaborado')::BOOLEAN, FALSE), v_carga)
        RETURNING cod_ingrediente INTO v_cod;
        v_ing := v_ing + 1;
        IF NULLIF(r ->> 'envase', '') IS NOT NULL THEN
            INSERT INTO conversiones_ingrediente (cod_ingrediente, cod_unidad, factor)
            VALUES (v_cod, r ->> 'envase', (r ->> 'contenido_envase')::NUMERIC);
            v_conv := v_conv + 1;
        END IF;
    END LOOP;

    -- 3. Compras y sus líneas
    FOR r IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'compras', '[]'::JSONB)) LOOP
        INSERT INTO compras (rut_proveedor, tipo_documento, folio, fecha_emision, fecha_vencimiento,
                             estado_pago, fecha_pago, medio_pago, id_carga)
        VALUES (r ->> 'rut_proveedor', r ->> 'tipo_documento', NULLIF(btrim(r ->> 'folio'), ''),
                (r ->> 'fecha_emision')::DATE, (r ->> 'fecha_vencimiento')::DATE,
                COALESCE(NULLIF(r ->> 'estado_pago', ''), 'PENDIENTE'), (r ->> 'fecha_pago')::DATE,
                NULLIF(r ->> 'medio_pago', ''), v_carga)
        RETURNING id_compra INTO v_id_compra;
        v_comp := v_comp + 1;

        FOR l IN SELECT * FROM jsonb_array_elements(COALESCE(r -> 'lineas', '[]'::JSONB)) LOOP
            v_cod := NULLIF(l ->> 'cod_ingrediente', '');
            IF v_cod IS NULL THEN
                SELECT cod_ingrediente INTO v_cod FROM ingredientes
                 WHERE nombre_normalizado = l ->> 'ingrediente_normalizado';
            END IF;
            IF v_cod IS NULL THEN
                RAISE EXCEPTION 'No se encontró el ingrediente "%".', l ->> 'ingrediente';
            END IF;
            IF convertir_a_unidad_ingrediente(v_cod, 1, l ->> 'cod_unidad') IS NULL THEN
                RAISE EXCEPTION 'Falta la equivalencia de % para el ingrediente "%" (Inventario → Equivalencias).',
                    l ->> 'cod_unidad', l ->> 'ingrediente';
            END IF;
            INSERT INTO compra_detalle (id_compra, cod_ingrediente, cod_unidad, cantidad_facturada,
                                        cantidad_recibida, precio_unitario, observacion, id_carga)
            VALUES (v_id_compra, v_cod, l ->> 'cod_unidad', (l ->> 'cantidad_facturada')::NUMERIC,
                    (l ->> 'cantidad_recibida')::NUMERIC, (l ->> 'precio_unitario')::NUMERIC,
                    NULLIF(l ->> 'observacion', ''), v_carga);
            v_lin := v_lin + 1;
        END LOOP;
        IF NOT EXISTS (SELECT 1 FROM compra_detalle WHERE id_compra = v_id_compra) THEN
            RAISE EXCEPTION 'La boleta N° % no tiene productos.', r ->> 'folio';
        END IF;
    END LOOP;

    UPDATE cargas
       SET estado = 'COMPLETADA',
           filas_leidas = v_prov + v_ing + v_lin,
           filas_insertadas = v_prov + v_ing + v_lin
     WHERE id_carga = v_carga;

    RETURN jsonb_build_object('id_carga', v_carga, 'proveedores', v_prov, 'ingredientes', v_ing,
                              'equivalencias', v_conv, 'compras', v_comp, 'lineas', v_lin);
END $fn$;

CREATE OR REPLACE FUNCTION revertir_carga(p_id_carga BIGINT)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_estado  TEXT;
    v_tipo    TEXT;
    v_comp    INT;
    v_ing     INT;
    v_prov    INT;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden revertir cargas.' USING ERRCODE = '42501';
    END IF;
    SELECT estado, tipo_planilla INTO v_estado, v_tipo FROM cargas WHERE id_carga = p_id_carga FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No existe la carga N° %.', p_id_carga;
    END IF;
    IF v_tipo NOT IN ('COMPRAS', 'INGREDIENTES', 'PROVEEDORES', 'LIBRO_COMPLETO') THEN
        RAISE EXCEPTION 'La carga N° % (%) no se revierte desde aquí: solo las plantillas de compras, ingredientes y proveedores.', p_id_carga, v_tipo;
    END IF;
    IF v_estado <> 'COMPLETADA' THEN
        RAISE EXCEPTION 'Solo se puede revertir una carga completada (la N° % está %).', p_id_carga, v_estado;
    END IF;

    BEGIN
        DELETE FROM compras WHERE id_carga = p_id_carga;          -- sus líneas se borran con ellas
        GET DIAGNOSTICS v_comp = ROW_COUNT;
        DELETE FROM ingredientes WHERE id_carga = p_id_carga;     -- y sus equivalencias
        GET DIAGNOSTICS v_ing = ROW_COUNT;
        DELETE FROM proveedores WHERE id_carga = p_id_carga;
        GET DIAGNOSTICS v_prov = ROW_COUNT;
    EXCEPTION WHEN foreign_key_violation THEN
        RAISE EXCEPTION 'No se puede revertir la carga N° %: algunos de sus proveedores o ingredientes ya se usan en otros registros (compras, recetas, conteos o carta). Corrige o elimina esos registros primero.', p_id_carga
            USING ERRCODE = '23503';
    END;

    UPDATE cargas SET estado = 'REVERTIDA' WHERE id_carga = p_id_carga;
    RETURN jsonb_build_object('id_carga', p_id_carga, 'compras', v_comp, 'ingredientes', v_ing,
                              'proveedores', v_prov);
END $fn$;

REVOKE ALL ON FUNCTION importar_plantilla(TEXT, TEXT, JSONB), revertir_carga(BIGINT) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION importar_plantilla(TEXT, TEXT, JSONB), revertir_carga(BIGINT) TO authenticated, service_role;

COMMIT;
