-- ============================================================================
-- GESTOR CSP · Migración rev10 · Importar desde FUDO (carta y ventas diarias)
-- ============================================================================
-- Qué agrega
--   * carta_productos.id_fudo: el "ID" del producto en FUDO. Si en FUDO se
--     renombra un producto, se reconoce igual (y el nombre viejo sigue
--     vinculado, para las ventas antiguas).
--   * importar_carta_fudo(): carga la exportación de productos de FUDO
--     (todo o nada). Crea o actualiza los productos de la carta, sus vínculos
--     de nombre, la receta (vacía) de cada plato y el ingrediente de cada
--     producto de reventa.
--   * importar_ventas_fudo(): carga la exportación de ventas de FUDO (todo o
--     nada). Si el archivo trae días que ya tienen ventas, solo los reemplaza
--     (el día completo) si se confirma.
--   * vincular_productos(): vincula nombres de FUDO a productos de la carta.
--   * revertir_carga(): ahora también revierte una carga de ventas de FUDO.
--
-- Cómo ejecutarla: SQL Editor de Supabase → pegar todo → Run. Es re-ejecutable.
-- ============================================================================

BEGIN;

ALTER TABLE carta_productos ADD COLUMN IF NOT EXISTS id_fudo INT;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_carta_id_fudo') THEN
        ALTER TABLE carta_productos ADD CONSTRAINT uq_carta_id_fudo UNIQUE (id_fudo);
    END IF;
END $$;

-- ----------------------------------------------------------------------------
-- Carta desde FUDO
-- p_productos: [{id_fudo, nombre, nombre_normalizado, categoria, precio, activo,
--                tipo (PLATO | REVENTA | SIN_COSTEO),
--                cod_ingrediente (solo REVENTA; vacío = usar o crear uno con el
--                                 mismo nombre del producto)}]
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION importar_carta_fudo(p_archivo TEXT, p_hash TEXT, p_productos JSONB)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_carga    BIGINT;
    p          JSONB;
    v_cod      TEXT;
    v_tipo     TEXT;
    v_norm     TEXT;
    v_ing      TEXT;
    v_receta   TEXT;
    v_precio   NUMERIC;
    v_antes    carta_productos%ROWTYPE;
    v_nuevos   INT := 0;
    v_act      INT := 0;
    v_precios  INT := 0;
    v_ing_new  INT := 0;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden cargar la carta.' USING ERRCODE = '42501';
    END IF;
    IF jsonb_typeof(p_productos) IS DISTINCT FROM 'array' OR jsonb_array_length(p_productos) = 0 THEN
        RAISE EXCEPTION 'El archivo no trae productos para cargar.';
    END IF;

    INSERT INTO cargas (tipo_planilla, nombre_archivo, hash_archivo, estado)
    VALUES ('CARTA', COALESCE(NULLIF(p_archivo, ''), 'productos.xlsx'), p_hash, 'PROCESANDO')
    RETURNING id_carga INTO v_carga;

    FOR p IN SELECT * FROM jsonb_array_elements(p_productos) LOOP
        v_tipo := p ->> 'tipo';
        v_norm := p ->> 'nombre_normalizado';
        v_precio := COALESCE((p ->> 'precio')::NUMERIC, 0);
        IF v_tipo NOT IN ('PLATO', 'REVENTA', 'SIN_COSTEO') THEN
            RAISE EXCEPTION 'Tipo no válido para "%": %.', p ->> 'nombre', v_tipo;
        END IF;

        -- ¿ya existe? por ID de FUDO; si no, por su nombre (vínculo ya hecho)
        SELECT * INTO v_antes FROM carta_productos WHERE id_fudo = (p ->> 'id_fudo')::INT;
        IF NOT FOUND THEN
            SELECT c.* INTO v_antes FROM producto_alias a
              JOIN carta_productos c ON c.cod_producto = a.cod_producto
             WHERE a.nombre_normalizado = v_norm AND c.id_fudo IS NULL;
        END IF;
        v_cod := CASE WHEN v_antes.cod_producto IS NOT NULL THEN v_antes.cod_producto
                      ELSE 'PRD-' || lpad(p ->> 'id_fudo', 4, '0') END;

        -- receta (plato) o ingrediente (reventa)
        v_receta := NULL;
        v_ing := NULL;
        IF v_tipo = 'PLATO' THEN
            v_receta := COALESCE(v_antes.cod_receta, v_cod);
            INSERT INTO recetas (cod_receta, nombre, rendimiento_porciones, id_carga)
            VALUES (v_receta, p ->> 'nombre', 1, v_carga)
            ON CONFLICT (cod_receta) DO NOTHING;
        ELSIF v_tipo = 'REVENTA' THEN
            v_ing := NULLIF(p ->> 'cod_ingrediente', '');
            IF v_ing IS NULL THEN
                v_ing := v_antes.cod_ingrediente;
            END IF;
            IF v_ing IS NULL THEN
                SELECT cod_ingrediente INTO v_ing FROM ingredientes WHERE nombre_normalizado = v_norm;
            END IF;
            IF v_ing IS NULL THEN
                INSERT INTO ingredientes (nombre, nombre_normalizado, cod_unidad, id_carga)
                VALUES (p ->> 'nombre', v_norm, 'UN', v_carga)
                RETURNING cod_ingrediente INTO v_ing;
                v_ing_new := v_ing_new + 1;
            ELSIF NOT EXISTS (SELECT 1 FROM ingredientes WHERE cod_ingrediente = v_ing AND cod_receta IS NULL) THEN
                RAISE EXCEPTION 'El ingrediente elegido para "%" no existe o es una preparación con receta.', p ->> 'nombre';
            END IF;
        END IF;

        IF v_antes.cod_producto IS NULL THEN
            INSERT INTO carta_productos (cod_producto, nombre, categoria, tipo, cod_receta, cod_ingrediente,
                                         precio_venta, activo, id_fudo, id_carga)
            VALUES (v_cod, p ->> 'nombre', p ->> 'categoria', v_tipo, v_receta, v_ing, v_precio,
                    COALESCE((p ->> 'activo')::BOOLEAN, TRUE), (p ->> 'id_fudo')::INT, v_carga);
            v_nuevos := v_nuevos + 1;
        ELSE
            UPDATE carta_productos
               SET nombre = p ->> 'nombre', categoria = p ->> 'categoria', tipo = v_tipo,
                   cod_receta = v_receta, cod_ingrediente = v_ing, precio_venta = v_precio,
                   activo = COALESCE((p ->> 'activo')::BOOLEAN, TRUE), id_fudo = (p ->> 'id_fudo')::INT
             WHERE cod_producto = v_cod;
            IF v_antes.precio_venta IS DISTINCT FROM v_precio THEN
                v_precios := v_precios + 1;
            END IF;
            IF (v_antes.nombre, v_antes.categoria, v_antes.tipo, v_antes.activo, v_antes.cod_ingrediente)
               IS DISTINCT FROM (p ->> 'nombre', p ->> 'categoria', v_tipo,
                                 COALESCE((p ->> 'activo')::BOOLEAN, TRUE), v_ing)
               OR v_antes.precio_venta IS DISTINCT FROM v_precio OR v_antes.id_fudo IS NULL THEN
                v_act := v_act + 1;
            END IF;
        END IF;

        -- vínculo del nombre de FUDO (si cambió de nombre, el viejo se conserva)
        INSERT INTO producto_alias (nombre_normalizado, nombre_fudo, cod_producto, id_carga)
        VALUES (v_norm, p ->> 'nombre', v_cod, v_carga)
        ON CONFLICT (nombre_normalizado) DO UPDATE
            SET cod_producto = EXCLUDED.cod_producto, nombre_fudo = EXCLUDED.nombre_fudo;
    END LOOP;

    UPDATE cargas
       SET estado = 'COMPLETADA', filas_leidas = jsonb_array_length(p_productos),
           filas_insertadas = v_nuevos, filas_actualizadas = v_act
     WHERE id_carga = v_carga;
    RETURN jsonb_build_object('id_carga', v_carga, 'nuevos', v_nuevos, 'actualizados', v_act,
                              'precios', v_precios, 'ingredientes', v_ing_new);
END $fn$;

-- ----------------------------------------------------------------------------
-- Ventas desde FUDO
-- p_datos: {ventas: [...], lineas: [...], modificadores: [...], pagos: [...],
--           descuentos: [...], envios: [...], propinas: [...]}
--   (columnas con el mismo nombre que en las tablas; ver la app)
-- p_reemplazar: si el archivo trae días que ya tienen ventas, TRUE los
--   reemplaza completos (se borran todas las ventas de esos días); FALSE se
--   detiene sin cambiar nada.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION importar_ventas_fudo(p_archivo TEXT, p_hash TEXT, p_datos JSONB,
                                                p_reemplazar BOOLEAN DEFAULT FALSE)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_carga      BIGINT;
    v_dias       DATE[];
    v_ocupados   TEXT;
    v_ids        BIGINT[];
    v_borradas   INT := 0;
    v_ventas     INT;
    v_lineas     INT;
    v_mods       INT;
    v_pagos      INT;
    v_desc       INT;
    v_envios     INT;
    v_propinas   INT;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden cargar ventas.' USING ERRCODE = '42501';
    END IF;
    IF jsonb_array_length(COALESCE(p_datos -> 'ventas', '[]'::JSONB)) = 0 THEN
        RAISE EXCEPTION 'El archivo no trae ventas para cargar.';
    END IF;

    SELECT array_agg(DISTINCT (x ->> 'fecha')::DATE), array_agg((x ->> 'id_venta')::BIGINT)
      INTO v_dias, v_ids
      FROM jsonb_array_elements(p_datos -> 'ventas') x;

    SELECT string_agg(to_char(fecha, 'DD-MM-YYYY') || ' (' || n || ' ventas)', ', ' ORDER BY fecha)
      INTO v_ocupados
      FROM (SELECT fecha, count(*) AS n FROM ventas WHERE fecha = ANY (v_dias) GROUP BY fecha) d;
    IF v_ocupados IS NOT NULL AND NOT COALESCE(p_reemplazar, FALSE) THEN
        RAISE EXCEPTION 'Ya hay ventas cargadas de: %. Confirma que quieres reemplazar esos días.', v_ocupados
            USING ERRCODE = '23505';
    END IF;

    INSERT INTO cargas (tipo_planilla, nombre_archivo, hash_archivo, periodo_desde, periodo_hasta, estado)
    SELECT 'FUDO_VENTAS', COALESCE(NULLIF(p_archivo, ''), 'ventas.xlsx'), p_hash, min(d), max(d), 'PROCESANDO'
      FROM unnest(v_dias) d
    RETURNING id_carga INTO v_carga;

    -- días completos que se reemplazan (y la misma venta si quedó en otro día)
    DELETE FROM ventas WHERE fecha = ANY (v_dias) OR id_venta = ANY (v_ids);
    GET DIAGNOSTICS v_borradas = ROW_COUNT;

    INSERT INTO ventas (id_venta, fecha, fecha_hora_creacion, fecha_hora_cierre, caja, estado, cliente, mesa,
                        sala, personas, camarero, total, fiscal, tipo_venta, comentario, origen, id_origen, id_carga)
    SELECT x.id_venta, x.fecha, x.fecha_hora_creacion, x.fecha_hora_cierre, x.caja, x.estado, x.cliente, x.mesa,
           x.sala, x.personas, x.camarero, x.total, x.fiscal, x.tipo_venta, x.comentario, x.origen, x.id_origen,
           v_carga
      FROM jsonb_to_recordset(p_datos -> 'ventas') AS x(
           id_venta BIGINT, fecha DATE, fecha_hora_creacion TIMESTAMP, fecha_hora_cierre TIMESTAMP, caja TEXT,
           estado TEXT, cliente TEXT, mesa TEXT, sala TEXT, personas SMALLINT, camarero TEXT, total NUMERIC,
           fiscal BOOLEAN, tipo_venta TEXT, comentario TEXT, origen TEXT, id_origen TEXT);
    GET DIAGNOSTICS v_ventas = ROW_COUNT;

    INSERT INTO venta_lineas (id_venta, creado_en, producto_fudo, producto_normalizado, categoria_fudo, cantidad,
                              monto, creada_por, cocina, cancelada, cancelada_por, motivo_cancelacion, comentario)
    SELECT x.id_venta, x.creado_en, x.producto_fudo, x.producto_normalizado, x.categoria_fudo, x.cantidad,
           x.monto, x.creada_por, x.cocina, COALESCE(x.cancelada, FALSE), x.cancelada_por, x.motivo_cancelacion,
           x.comentario
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'lineas', '[]'::JSONB)) AS x(
           id_venta BIGINT, creado_en TIMESTAMP, producto_fudo TEXT, producto_normalizado TEXT, categoria_fudo TEXT,
           cantidad NUMERIC, monto NUMERIC, creada_por TEXT, cocina TEXT, cancelada BOOLEAN, cancelada_por TEXT,
           motivo_cancelacion TEXT, comentario TEXT);
    GET DIAGNOSTICS v_lineas = ROW_COUNT;

    INSERT INTO venta_modificadores (id_venta, id_adicion_fudo, creado_en, producto_fudo, grupo_modificador,
                                     modificador_fudo, modificador_normalizado, cantidad, precio, cancelada)
    SELECT x.id_venta, x.id_adicion_fudo, x.creado_en, x.producto_fudo, x.grupo_modificador, x.modificador_fudo,
           x.modificador_normalizado, COALESCE(x.cantidad, 1), COALESCE(x.precio, 0), COALESCE(x.cancelada, FALSE)
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'modificadores', '[]'::JSONB)) AS x(
           id_venta BIGINT, id_adicion_fudo BIGINT, creado_en TIMESTAMP, producto_fudo TEXT, grupo_modificador TEXT,
           modificador_fudo TEXT, modificador_normalizado TEXT, cantidad NUMERIC, precio NUMERIC, cancelada BOOLEAN);
    GET DIAGNOSTICS v_mods = ROW_COUNT;

    INSERT INTO venta_pagos (id_venta, fecha_hora_pago, medio_pago, monto, cancelado)
    SELECT x.id_venta, x.fecha_hora_pago, x.medio_pago, x.monto, COALESCE(x.cancelado, FALSE)
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'pagos', '[]'::JSONB)) AS x(
           id_venta BIGINT, fecha_hora_pago TIMESTAMP, medio_pago TEXT, monto NUMERIC, cancelado BOOLEAN);
    GET DIAGNOSTICS v_pagos = ROW_COUNT;

    INSERT INTO venta_descuentos (id_venta, creado_en, nombre, valor, porcentaje, creado_por, cancelado)
    SELECT x.id_venta, x.creado_en, x.nombre, COALESCE(x.valor, 0), x.porcentaje, x.creado_por,
           COALESCE(x.cancelado, FALSE)
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'descuentos', '[]'::JSONB)) AS x(
           id_venta BIGINT, creado_en TIMESTAMP, nombre TEXT, valor NUMERIC, porcentaje NUMERIC, creado_por TEXT,
           cancelado BOOLEAN);
    GET DIAGNOSTICS v_desc = ROW_COUNT;

    INSERT INTO venta_costos_envio (id_venta, creado_en, valor, cancelado)
    SELECT x.id_venta, x.creado_en, COALESCE(x.valor, 0), COALESCE(x.cancelado, FALSE)
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'envios', '[]'::JSONB)) AS x(
           id_venta BIGINT, creado_en TIMESTAMP, valor NUMERIC, cancelado BOOLEAN);
    GET DIAGNOSTICS v_envios = ROW_COUNT;

    INSERT INTO venta_propinas (id_venta, valor, creado_por, cancelada)
    SELECT x.id_venta, COALESCE(x.valor, 0), x.creado_por, COALESCE(x.cancelada, FALSE)
      FROM jsonb_to_recordset(COALESCE(p_datos -> 'propinas', '[]'::JSONB)) AS x(
           id_venta BIGINT, valor NUMERIC, creado_por TEXT, cancelada BOOLEAN);
    GET DIAGNOSTICS v_propinas = ROW_COUNT;

    UPDATE cargas
       SET estado = 'COMPLETADA', filas_leidas = v_ventas, filas_insertadas = v_ventas
     WHERE id_carga = v_carga;
    RETURN jsonb_build_object('id_carga', v_carga, 'ventas', v_ventas, 'lineas', v_lineas, 'modificadores', v_mods,
                              'pagos', v_pagos, 'descuentos', v_desc, 'envios', v_envios, 'propinas', v_propinas,
                              'reemplazadas', v_borradas,
                              'dias', (SELECT jsonb_agg(d ORDER BY d) FROM unnest(v_dias) d));
END $fn$;

-- ----------------------------------------------------------------------------
-- Vincular nombres de FUDO a la carta: p_items = [{nombre_fudo, nombre_normalizado, cod_producto}]
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION vincular_productos(p_items JSONB)
RETURNS INT
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    x    JSONB;
    v_n  INT := 0;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden vincular productos.' USING ERRCODE = '42501';
    END IF;
    FOR x IN SELECT * FROM jsonb_array_elements(COALESCE(p_items, '[]'::JSONB)) LOOP
        IF NOT EXISTS (SELECT 1 FROM carta_productos WHERE cod_producto = x ->> 'cod_producto') THEN
            RAISE EXCEPTION 'El producto de la carta % no existe.', x ->> 'cod_producto';
        END IF;
        INSERT INTO producto_alias (nombre_normalizado, nombre_fudo, cod_producto)
        VALUES (x ->> 'nombre_normalizado', x ->> 'nombre_fudo', x ->> 'cod_producto')
        ON CONFLICT (nombre_normalizado) DO UPDATE SET cod_producto = EXCLUDED.cod_producto;
        v_n := v_n + 1;
    END LOOP;
    RETURN v_n;
END $fn$;

-- ----------------------------------------------------------------------------
-- revertir_carga: además de las plantillas, las cargas de ventas de FUDO
-- (borra las ventas que esa carga dejó; si un día se reemplazó después con
-- otra carga, esas ventas ya son de la otra carga y no se tocan).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION revertir_carga(p_id_carga BIGINT)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_estado  TEXT;
    v_tipo    TEXT;
    v_comp    INT := 0;
    v_ing     INT := 0;
    v_prov    INT := 0;
    v_ventas  INT := 0;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden revertir cargas.' USING ERRCODE = '42501';
    END IF;
    SELECT estado, tipo_planilla INTO v_estado, v_tipo FROM cargas WHERE id_carga = p_id_carga FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No existe la carga N° %.', p_id_carga;
    END IF;
    IF v_tipo NOT IN ('COMPRAS', 'INGREDIENTES', 'PROVEEDORES', 'LIBRO_COMPLETO', 'FUDO_VENTAS') THEN
        RAISE EXCEPTION 'La carga N° % (%) no se revierte desde aquí: solo las plantillas de compras, ingredientes y proveedores, y las ventas de FUDO.', p_id_carga, v_tipo;
    END IF;
    IF v_estado <> 'COMPLETADA' THEN
        RAISE EXCEPTION 'Solo se puede revertir una carga completada (la N° % está %).', p_id_carga, v_estado;
    END IF;

    IF v_tipo = 'FUDO_VENTAS' THEN
        DELETE FROM ventas WHERE id_carga = p_id_carga;            -- sus líneas, pagos, etc. con ellas
        GET DIAGNOSTICS v_ventas = ROW_COUNT;
    ELSE
        BEGIN
            DELETE FROM compras WHERE id_carga = p_id_carga;
            GET DIAGNOSTICS v_comp = ROW_COUNT;
            DELETE FROM ingredientes WHERE id_carga = p_id_carga;
            GET DIAGNOSTICS v_ing = ROW_COUNT;
            DELETE FROM proveedores WHERE id_carga = p_id_carga;
            GET DIAGNOSTICS v_prov = ROW_COUNT;
        EXCEPTION WHEN foreign_key_violation THEN
            RAISE EXCEPTION 'No se puede revertir la carga N° %: algunos de sus proveedores o ingredientes ya se usan en otros registros (compras, recetas, conteos o carta). Corrige o elimina esos registros primero.', p_id_carga
                USING ERRCODE = '23503';
        END;
    END IF;

    UPDATE cargas SET estado = 'REVERTIDA' WHERE id_carga = p_id_carga;
    RETURN jsonb_build_object('id_carga', p_id_carga, 'compras', v_comp, 'ingredientes', v_ing,
                              'proveedores', v_prov, 'ventas', v_ventas);
END $fn$;

REVOKE EXECUTE ON FUNCTION importar_carta_fudo(TEXT, TEXT, JSONB),
                           importar_ventas_fudo(TEXT, TEXT, JSONB, BOOLEAN),
                           vincular_productos(JSONB), revertir_carga(BIGINT) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION importar_carta_fudo(TEXT, TEXT, JSONB),
                          importar_ventas_fudo(TEXT, TEXT, JSONB, BOOLEAN),
                          vincular_productos(JSONB), revertir_carga(BIGINT) TO authenticated, service_role;

NOTIFY pgrst, 'reload schema';

COMMIT;
