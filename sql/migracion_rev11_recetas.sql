-- ============================================================================
-- GESTOR CSP · Migración rev11 · Recetas: plantilla, porciones disponibles
-- ============================================================================
-- Qué agrega
--   * parametros.META_FOOD_COST (35 %): meta de food cost de la página Recetas.
--   * importar_recetas(): carga la plantilla de recetas (todo o nada):
--       - ingredientes nuevos,
--       - preparaciones (salsas, bases…): ingrediente elaborado + su receta,
--         con el rendimiento que calcula la app (o el que indicó el Gerente),
--       - recetas de los platos (1 porción). Cada plato o preparación que viene
--         con ingredientes se REEMPLAZA completo; los que vienen vacíos no se tocan.
--   * v_requerimiento_producto: cuánto de cada ingrediente comprado necesita
--     1 unidad de cada producto de la carta (descompone las preparaciones).
--   * v_porciones_disponibles: cuántas porciones alcanzan con el stock actual
--     y qué ingrediente las limita.
--
-- Cómo ejecutarla: SQL Editor de Supabase → pegar todo → Run. Es re-ejecutable.
-- Requiere las migraciones rev9 y rev10.
-- ============================================================================

BEGIN;

INSERT INTO parametros (clave, valor, descripcion) VALUES
    ('META_FOOD_COST', 35, 'Meta de food cost (%) para la página Recetas')
ON CONFLICT (clave) DO NOTHING;

-- ----------------------------------------------------------------------------
-- p_datos: {
--   ingredientes:  [{nombre, nombre_normalizado, categoria, cod_unidad}],
--   preparaciones: [{nombre, nombre_normalizado, cod_unidad, rendimiento,
--                    lineas: [{ingrediente, cantidad, cod_unidad}]}],
--   platos:        [{cod_receta, lineas: [{ingrediente, cantidad, cod_unidad}]}]
-- }
-- "ingrediente" = nombre normalizado (ingrediente existente, nuevo o preparación).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION importar_recetas(p_archivo TEXT, p_hash TEXT, p_datos JSONB)
RETURNS JSONB
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_carga   BIGINT;
    x         JSONB;
    l         JSONB;
    v_cod     TEXT;
    v_rec     TEXT;
    v_ing     TEXT;
    v_elab    BOOLEAN;
    v_n       INT;
    v_nuevos  INT := 0;
    v_preps   INT := 0;
    v_platos  INT := 0;
    v_lineas  INT := 0;
    v_mal     TEXT;
BEGIN
    IF NOT COALESCE(puede_cargar(), FALSE) THEN
        RAISE EXCEPTION 'Solo el Gerente o el Administrador pueden cargar recetas.' USING ERRCODE = '42501';
    END IF;
    p_datos := COALESCE(p_datos, '{}'::JSONB);
    IF jsonb_array_length(COALESCE(p_datos -> 'platos', '[]')) + jsonb_array_length(COALESCE(p_datos -> 'preparaciones', '[]')) = 0 THEN
        RAISE EXCEPTION 'La plantilla no trae recetas: completa los ingredientes de al menos un plato.';
    END IF;

    INSERT INTO cargas (tipo_planilla, nombre_archivo, hash_archivo, estado)
    VALUES ('RECETAS', COALESCE(NULLIF(p_archivo, ''), 'recetas.xlsx'), p_hash, 'PROCESANDO')
    RETURNING id_carga INTO v_carga;

    -- 1. Ingredientes nuevos
    FOR x IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'ingredientes', '[]')) LOOP
        IF EXISTS (SELECT 1 FROM ingredientes WHERE nombre_normalizado = x ->> 'nombre_normalizado') THEN
            RAISE EXCEPTION 'El ingrediente "%" ya existe: bórralo de la hoja "Ingredientes nuevos".', x ->> 'nombre';
        END IF;
        INSERT INTO ingredientes (nombre, nombre_normalizado, categoria, cod_unidad, id_carga)
        VALUES (x ->> 'nombre', x ->> 'nombre_normalizado', NULLIF(x ->> 'categoria', ''), x ->> 'cod_unidad', v_carga);
        v_nuevos := v_nuevos + 1;
    END LOOP;

    -- 2. Preparaciones: primero todas (pueden usarse entre ellas), después sus ingredientes
    FOR x IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'preparaciones', '[]')) LOOP
        SELECT cod_ingrediente, cod_receta, es_elaborado INTO v_ing, v_rec, v_elab
          FROM ingredientes WHERE nombre_normalizado = x ->> 'nombre_normalizado';
        IF v_ing IS NOT NULL AND v_rec IS NULL THEN
            RAISE EXCEPTION '"%" ya existe como ingrediente que se compra: usa otro nombre para la preparación (ej. "% casera").',
                x ->> 'nombre', x ->> 'nombre';
        END IF;
        IF v_rec IS NULL THEN
            SELECT 'PREP-' || lpad((COALESCE(MAX(substring(cod_receta FROM '^PREP-([0-9]{1,9})$')::INT), 0) + 1)::TEXT, 3, '0')
              INTO v_rec FROM recetas;
            INSERT INTO recetas (cod_receta, nombre, rendimiento_porciones, id_carga)
            VALUES (v_rec, x ->> 'nombre', (x ->> 'rendimiento')::NUMERIC, v_carga);
            INSERT INTO ingredientes (nombre, nombre_normalizado, cod_unidad, es_elaborado, cod_receta, id_carga)
            VALUES (x ->> 'nombre', x ->> 'nombre_normalizado', x ->> 'cod_unidad', TRUE, v_rec, v_carga);
        ELSE
            UPDATE recetas SET nombre = x ->> 'nombre', rendimiento_porciones = (x ->> 'rendimiento')::NUMERIC
             WHERE cod_receta = v_rec;
            UPDATE ingredientes SET nombre = x ->> 'nombre', cod_unidad = x ->> 'cod_unidad'
             WHERE cod_ingrediente = v_ing AND (nombre, cod_unidad) IS DISTINCT FROM (x ->> 'nombre', x ->> 'cod_unidad');
        END IF;
        v_preps := v_preps + 1;
    END LOOP;

    FOR x IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'preparaciones', '[]')) LOOP
        SELECT cod_receta INTO v_rec FROM ingredientes WHERE nombre_normalizado = x ->> 'nombre_normalizado';
        DELETE FROM detalle_receta WHERE cod_receta = v_rec;
        FOR l IN SELECT * FROM jsonb_array_elements(x -> 'lineas') LOOP
            SELECT cod_ingrediente INTO v_cod FROM ingredientes WHERE nombre_normalizado = l ->> 'ingrediente';
            IF v_cod IS NULL THEN
                RAISE EXCEPTION 'En la preparación "%": el ingrediente "%" no existe.', x ->> 'nombre', l ->> 'ingrediente';
            END IF;
            INSERT INTO detalle_receta (cod_receta, cod_ingrediente, cantidad, cod_unidad, id_carga)
            VALUES (v_rec, v_cod, (l ->> 'cantidad')::NUMERIC, l ->> 'cod_unidad', v_carga);
            v_lineas := v_lineas + 1;
        END LOOP;
    END LOOP;

    -- 3. Platos (1 porción)
    FOR x IN SELECT * FROM jsonb_array_elements(COALESCE(p_datos -> 'platos', '[]')) LOOP
        v_rec := x ->> 'cod_receta';
        IF NOT EXISTS (SELECT 1 FROM carta_productos WHERE cod_receta = v_rec AND tipo = 'PLATO') THEN
            RAISE EXCEPTION 'La receta % no corresponde a un plato de la carta.', v_rec;
        END IF;
        UPDATE recetas SET rendimiento_porciones = 1 WHERE cod_receta = v_rec;
        DELETE FROM detalle_receta WHERE cod_receta = v_rec;
        FOR l IN SELECT * FROM jsonb_array_elements(x -> 'lineas') LOOP
            SELECT cod_ingrediente INTO v_cod FROM ingredientes WHERE nombre_normalizado = l ->> 'ingrediente';
            IF v_cod IS NULL THEN
                RAISE EXCEPTION 'En la receta %: el ingrediente "%" no existe.', v_rec, l ->> 'ingrediente';
            END IF;
            INSERT INTO detalle_receta (cod_receta, cod_ingrediente, cantidad, cod_unidad, id_carga)
            VALUES (v_rec, v_cod, (l ->> 'cantidad')::NUMERIC, l ->> 'cod_unidad', v_carga);
            v_lineas := v_lineas + 1;
        END LOOP;
        v_platos := v_platos + 1;
    END LOOP;

    -- Toda cantidad debe poder llevarse a la unidad del ingrediente
    SELECT string_agg(DISTINCT '"' || i.nombre || '" en ' || d.cod_unidad, ', ') INTO v_mal
      FROM detalle_receta d JOIN ingredientes i ON i.cod_ingrediente = d.cod_ingrediente
     WHERE d.id_carga = v_carga AND convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad) IS NULL;
    IF v_mal IS NOT NULL THEN
        RAISE EXCEPTION 'No se puede convertir: %. Agrega la equivalencia en Inventario → Equivalencias o usa la unidad del ingrediente.', v_mal;
    END IF;

    UPDATE cargas SET estado = 'COMPLETADA', filas_leidas = v_lineas, filas_insertadas = v_lineas
     WHERE id_carga = v_carga;
    RETURN jsonb_build_object('id_carga', v_carga, 'ingredientes', v_nuevos, 'preparaciones', v_preps,
                              'platos', v_platos, 'lineas', v_lineas);
END $fn$;

-- ----------------------------------------------------------------------------
-- Cuánto de cada ingrediente comprado (base) necesita 1 unidad vendida de cada
-- producto. cantidad NULL = no se puede calcular (falta una conversión o hay un
-- ciclo entre preparaciones).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_requerimiento_producto WITH (security_invoker = true) AS
WITH lineas AS (
    SELECT p.cod_producto, b.cod_ingrediente_base AS cod_ingrediente,
           convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad)
               / r.rendimiento_porciones * b.factor AS cantidad
    FROM carta_productos p
    JOIN recetas r ON r.cod_receta = p.cod_receta
    JOIN detalle_receta d ON d.cod_receta = r.cod_receta
    JOIN v_ingrediente_base b ON b.cod_ingrediente = d.cod_ingrediente
    WHERE p.tipo = 'PLATO'
    UNION ALL
    SELECT p.cod_producto, b.cod_ingrediente_base, p.cantidad_por_venta * b.factor
    FROM carta_productos p
    JOIN v_ingrediente_base b ON b.cod_ingrediente = p.cod_ingrediente
    WHERE p.tipo = 'REVENTA'
)
SELECT cod_producto, cod_ingrediente,
       CASE WHEN BOOL_OR(cantidad IS NULL) THEN NULL ELSE SUM(cantidad) END AS cantidad
FROM lineas
GROUP BY cod_producto, cod_ingrediente;

-- Porciones que alcanzan con el stock actual (cada producto por separado: los
-- ingredientes compartidos se cuentan para cada uno) y el ingrediente que limita.
CREATE OR REPLACE VIEW v_porciones_disponibles WITH (security_invoker = true) AS
WITH req AS (
    SELECT q.cod_producto, q.cod_ingrediente, q.cantidad,
           GREATEST(COALESCE(s.stock_teorico, 0), 0) AS stock,
           CASE WHEN q.cantidad > 0 THEN GREATEST(COALESCE(s.stock_teorico, 0), 0) / q.cantidad END AS alcanza
    FROM v_requerimiento_producto q
    LEFT JOIN v_stock_actual s ON s.cod_ingrediente = q.cod_ingrediente
),
incompletos AS (
    SELECT cod_producto FROM req GROUP BY cod_producto HAVING BOOL_OR(cantidad IS NULL)
),
limite AS (
    SELECT DISTINCT ON (r.cod_producto) r.cod_producto, r.cod_ingrediente, r.alcanza
    FROM req r
    WHERE r.alcanza IS NOT NULL
    ORDER BY r.cod_producto, r.alcanza, r.cod_ingrediente
)
SELECT p.cod_producto, p.nombre, p.categoria, p.tipo,
       CASE WHEN n.cod_producto IS NOT NULL THEN NULL ELSE FLOOR(l.alcanza)::INT END AS porciones,
       CASE WHEN n.cod_producto IS NULL THEN l.cod_ingrediente END AS cod_ingrediente_limitante,
       CASE WHEN n.cod_producto IS NULL THEN i.nombre END AS ingrediente_limitante,
       (n.cod_producto IS NOT NULL) AS calculo_incompleto
FROM carta_productos p
JOIN (SELECT DISTINCT cod_producto FROM v_requerimiento_producto) t ON t.cod_producto = p.cod_producto
LEFT JOIN incompletos n ON n.cod_producto = p.cod_producto
LEFT JOIN limite l ON l.cod_producto = p.cod_producto
LEFT JOIN ingredientes i ON i.cod_ingrediente = l.cod_ingrediente;

GRANT SELECT ON v_requerimiento_producto, v_porciones_disponibles TO authenticated, service_role;
REVOKE EXECUTE ON FUNCTION importar_recetas(TEXT, TEXT, JSONB) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION importar_recetas(TEXT, TEXT, JSONB) TO authenticated, service_role;

NOTIFY pgrst, 'reload schema';

COMMIT;
