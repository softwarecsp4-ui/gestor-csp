-- ============================================================================
-- Gestor CSP · Migración a la revisión 6 del esquema v2
--   * Medios de pago: tabla `medios_pago` (Gerente y Administrador la
--     administran). Compras y gastos solo aceptan medios de esa lista.
--   * Categorías de ingredientes: tabla `categorias_ingrediente`. El
--     ingrediente solo acepta una categoría de la lista; una categoría con
--     ingredientes no se puede eliminar.
--   * Código de ingrediente automático: ING-0001, ING-0002… (si no se indica).
--   * Envases (CAJA, SACO, MALLA…): el Administrador también puede crearlos y
--     eliminarlos si no están en uso. Las medidas físicas (KG, L, UN…) siguen
--     siendo solo del Gerente. Al eliminar un envase se borran sus alias y
--     equivalencias.
--   * Fecha de pago: si el estado es PAGADO y no se indica, se usa la fecha
--     del documento.
--
-- Se ejecuta UNA vez sobre una base en revisión 5. Es re-ejecutable y corre
-- en una transacción: si algo falla, no queda nada a medias.
-- Los valores que ya existan (medios de pago escritos a mano, categorías) se
-- pasan a las tablas nuevas; las variantes de escritura ("debito", "Débito ")
-- se unifican.
-- ============================================================================
BEGIN;

-- Los ajustes de esta migración no son ediciones de usuarios: no se auditan
ALTER TABLE compras DISABLE TRIGGER trg_auditoria;
ALTER TABLE gastos_operacionales DISABLE TRIGGER trg_auditoria;
ALTER TABLE ingredientes DISABLE TRIGGER trg_auditoria;

-- Clave de comparación: minúsculas, sin espacios extra ni tildes
CREATE OR REPLACE FUNCTION pg_temp.clave(t TEXT) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $fn$
    SELECT translate(lower(regexp_replace(btrim(t), '\s+', ' ', 'g')), 'áéíóúüàèìòù', 'aeiouuaeiou');
$fn$;
-- Cómo queda escrito un valor nuevo: sin espacios extra y con mayúscula inicial
CREATE OR REPLACE FUNCTION pg_temp.limpio(t TEXT) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $fn$
    SELECT upper(left(x, 1)) || substr(x, 2) FROM (SELECT regexp_replace(btrim(t), '\s+', ' ', 'g') AS x) s;
$fn$;

-- ----------------------------------------------------------------------------
-- 1. Medios de pago
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS medios_pago (
    nombre  VARCHAR(30) PRIMARY KEY CHECK (nombre = btrim(nombre) AND nombre <> ''),
    activo  BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_medios_pago_nombre ON medios_pago (lower(nombre));

INSERT INTO medios_pago (nombre) VALUES
    ('Efectivo'), ('Transferencia'), ('Débito'), ('Crédito'), ('Cheque')
ON CONFLICT DO NOTHING;

-- Medios escritos a mano en compras y gastos que no están en la lista
INSERT INTO medios_pago (nombre)
SELECT DISTINCT ON (pg_temp.clave(v)) pg_temp.limpio(v)
FROM (SELECT medio_pago AS v FROM compras
      UNION ALL SELECT medio_pago FROM gastos_operacionales) x
WHERE NULLIF(btrim(v), '') IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM medios_pago m WHERE pg_temp.clave(m.nombre) = pg_temp.clave(x.v))
ORDER BY pg_temp.clave(v), btrim(v) <> pg_temp.limpio(v), v   -- prefiere la ya bien escrita
ON CONFLICT DO NOTHING;

UPDATE compras c
   SET medio_pago = (SELECT m.nombre FROM medios_pago m
                      WHERE pg_temp.clave(m.nombre) = pg_temp.clave(c.medio_pago)
                      ORDER BY m.nombre LIMIT 1)
 WHERE c.medio_pago IS NOT NULL;
UPDATE gastos_operacionales g
   SET medio_pago = (SELECT m.nombre FROM medios_pago m
                      WHERE pg_temp.clave(m.nombre) = pg_temp.clave(g.medio_pago)
                      ORDER BY m.nombre LIMIT 1)
 WHERE g.medio_pago IS NOT NULL;

ALTER TABLE compras DROP CONSTRAINT IF EXISTS compras_medio_pago_fkey;
ALTER TABLE compras ADD CONSTRAINT compras_medio_pago_fkey
    FOREIGN KEY (medio_pago) REFERENCES medios_pago(nombre) ON UPDATE CASCADE;
ALTER TABLE gastos_operacionales DROP CONSTRAINT IF EXISTS gastos_operacionales_medio_pago_fkey;
ALTER TABLE gastos_operacionales ADD CONSTRAINT gastos_operacionales_medio_pago_fkey
    FOREIGN KEY (medio_pago) REFERENCES medios_pago(nombre) ON UPDATE CASCADE;

-- ----------------------------------------------------------------------------
-- 2. Categorías de ingredientes
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categorias_ingrediente (
    nombre  VARCHAR(40) PRIMARY KEY CHECK (nombre = btrim(nombre) AND nombre <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_categorias_ingrediente_nombre ON categorias_ingrediente (lower(nombre));

INSERT INTO categorias_ingrediente (nombre)
SELECT DISTINCT ON (pg_temp.clave(categoria)) pg_temp.limpio(categoria)
FROM ingredientes i
WHERE NULLIF(btrim(categoria), '') IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM categorias_ingrediente c
                  WHERE pg_temp.clave(c.nombre) = pg_temp.clave(i.categoria))
ORDER BY pg_temp.clave(categoria), btrim(categoria) <> pg_temp.limpio(categoria), categoria
ON CONFLICT DO NOTHING;

UPDATE ingredientes i
   SET categoria = (SELECT c.nombre FROM categorias_ingrediente c
                     WHERE pg_temp.clave(c.nombre) = pg_temp.clave(i.categoria)
                     ORDER BY c.nombre LIMIT 1)
 WHERE i.categoria IS NOT NULL;

ALTER TABLE ingredientes DROP CONSTRAINT IF EXISTS ingredientes_categoria_fkey;
ALTER TABLE ingredientes ADD CONSTRAINT ingredientes_categoria_fkey
    FOREIGN KEY (categoria) REFERENCES categorias_ingrediente(nombre) ON UPDATE CASCADE;

-- ----------------------------------------------------------------------------
-- 3. Código de ingrediente automático: ING-0001, ING-0002…
--    Sigue después del mayor código ING-n que ya exista.
-- ----------------------------------------------------------------------------
CREATE SEQUENCE IF NOT EXISTS seq_cod_ingrediente;
SELECT setval('seq_cod_ingrediente',
              COALESCE(MAX(substring(cod_ingrediente FROM '^ING-([0-9]{1,15})$')::BIGINT), 0) + 1,
              FALSE)
FROM ingredientes;

CREATE OR REPLACE FUNCTION fn_cod_ingrediente() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $fn$
DECLARE
    v_n BIGINT;
    v_cod TEXT;
BEGIN
    IF NULLIF(btrim(NEW.cod_ingrediente), '') IS NULL THEN
        LOOP
            v_n := nextval('seq_cod_ingrediente');
            v_cod := 'ING-' || CASE WHEN v_n < 10000 THEN lpad(v_n::TEXT, 4, '0') ELSE v_n::TEXT END;
            EXIT WHEN NOT EXISTS (SELECT 1 FROM ingredientes WHERE cod_ingrediente = v_cod);
        END LOOP;
        NEW.cod_ingrediente := v_cod;
    END IF;
    RETURN NEW;
END $fn$;

DROP TRIGGER IF EXISTS trg_ingredientes_codigo ON ingredientes;
CREATE TRIGGER trg_ingredientes_codigo
    BEFORE INSERT ON ingredientes
    FOR EACH ROW EXECUTE FUNCTION fn_cod_ingrediente();

-- ----------------------------------------------------------------------------
-- 4. Envases: alias y equivalencias se borran con el envase
-- ----------------------------------------------------------------------------
ALTER TABLE unidad_alias DROP CONSTRAINT IF EXISTS unidad_alias_cod_unidad_fkey;
ALTER TABLE unidad_alias ADD CONSTRAINT unidad_alias_cod_unidad_fkey
    FOREIGN KEY (cod_unidad) REFERENCES unidades_medida(cod_unidad)
    ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE conversiones_ingrediente DROP CONSTRAINT IF EXISTS conversiones_ingrediente_cod_unidad_fkey;
ALTER TABLE conversiones_ingrediente ADD CONSTRAINT conversiones_ingrediente_cod_unidad_fkey
    FOREIGN KEY (cod_unidad) REFERENCES unidades_medida(cod_unidad) ON DELETE CASCADE;

-- Gerente: todo el catálogo (política "escritura"). Administrador: solo envases.
DROP POLICY IF EXISTS envases ON unidades_medida;
CREATE POLICY envases ON unidades_medida FOR ALL TO authenticated
    USING ((SELECT puede_cargar()) AND tipo = 'empaque')
    WITH CHECK ((SELECT puede_cargar()) AND tipo = 'empaque' AND factor_a_base = 1);

-- ----------------------------------------------------------------------------
-- 5. Fecha de pago por defecto = fecha del documento
--    (argumento del trigger: columna con la fecha del documento)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_fecha_pago_por_defecto() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $fn$
BEGIN
    IF NEW.estado_pago = 'PAGADO' AND NEW.fecha_pago IS NULL THEN
        NEW.fecha_pago := (to_jsonb(NEW) ->> TG_ARGV[0])::DATE;
    END IF;
    RETURN NEW;
END $fn$;

DROP TRIGGER IF EXISTS trg_compras_fecha_pago ON compras;
CREATE TRIGGER trg_compras_fecha_pago
    BEFORE INSERT OR UPDATE ON compras
    FOR EACH ROW EXECUTE FUNCTION fn_fecha_pago_por_defecto('fecha_emision');
DROP TRIGGER IF EXISTS trg_gastos_fecha_pago ON gastos_operacionales;
CREATE TRIGGER trg_gastos_fecha_pago
    BEFORE INSERT OR UPDATE ON gastos_operacionales
    FOR EACH ROW EXECUTE FUNCTION fn_fecha_pago_por_defecto('fecha_documento');

-- ----------------------------------------------------------------------------
-- 6. Auditoría, RLS y permisos de las tablas nuevas
-- ----------------------------------------------------------------------------
DROP TRIGGER IF EXISTS trg_auditoria ON medios_pago;
CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON medios_pago
    FOR EACH ROW EXECUTE FUNCTION fn_auditoria('nombre');
DROP TRIGGER IF EXISTS trg_auditoria ON categorias_ingrediente;
CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON categorias_ingrediente
    FOR EACH ROW EXECUTE FUNCTION fn_auditoria('nombre');
DROP TRIGGER IF EXISTS trg_auditoria ON conversiones_ingrediente;
CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON conversiones_ingrediente
    FOR EACH ROW EXECUTE FUNCTION fn_auditoria('cod_ingrediente', 'cod_unidad');

ALTER TABLE medios_pago ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lectura ON medios_pago;
CREATE POLICY lectura ON medios_pago FOR SELECT TO authenticated
    USING ((SELECT es_usuario_activo()));
DROP POLICY IF EXISTS escritura ON medios_pago;
CREATE POLICY escritura ON medios_pago FOR ALL TO authenticated
    USING ((SELECT puede_cargar())) WITH CHECK ((SELECT puede_cargar()));

ALTER TABLE categorias_ingrediente ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lectura ON categorias_ingrediente;
CREATE POLICY lectura ON categorias_ingrediente FOR SELECT TO authenticated
    USING ((SELECT es_usuario_activo()));
DROP POLICY IF EXISTS escritura ON categorias_ingrediente;
CREATE POLICY escritura ON categorias_ingrediente FOR ALL TO authenticated
    USING ((SELECT puede_cargar())) WITH CHECK ((SELECT puede_cargar()));

REVOKE ALL ON medios_pago, categorias_ingrediente FROM anon;
GRANT SELECT, INSERT, UPDATE, DELETE ON medios_pago, categorias_ingrediente TO authenticated;
GRANT ALL ON medios_pago, categorias_ingrediente TO service_role;
GRANT USAGE, SELECT ON SEQUENCE seq_cod_ingrediente TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION fn_cod_ingrediente(), fn_fecha_pago_por_defecto() TO authenticated, service_role;

ALTER TABLE compras ENABLE TRIGGER trg_auditoria;
ALTER TABLE gastos_operacionales ENABLE TRIGGER trg_auditoria;
ALTER TABLE ingredientes ENABLE TRIGGER trg_auditoria;

COMMIT;

-- Comprobación (opcional): debe mostrar los medios de pago y las categorías
-- SELECT * FROM medios_pago ORDER BY nombre;
-- SELECT * FROM categorias_ingrediente ORDER BY nombre;
