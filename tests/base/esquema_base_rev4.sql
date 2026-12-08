-- ============================================================================
-- GESTOR CSP · Con Sabor Peruano · ESQUEMA v2 (Supabase / PostgreSQL 15+)
-- ============================================================================
-- Flujo:  Excel (planillas propias + export de FUDO) → Streamlit (valida y carga)
--         → Supabase (este esquema) → Looker Studio (KPIs, vía vistas v_*)
--
-- Principios del v2
--   1. Todo dato masivo entra por una CARGA de Excel, registrada en `cargas`.
--   2. Las ventas se guardan tal como las exporta FUDO (ticket, líneas,
--      modificadores, pagos, propinas, descuentos, envíos). El Id de FUDO es la
--      clave natural: subir dos veces el mismo archivo NO duplica ventas.
--   3. Lo que se vende (carta) se separa de cómo se prepara (recetas) y de lo que
--      se compra y almacena (ingredientes).
--   4. El stock NO se sobrescribe: se calcula como último conteo físico
--      + compras recibidas − consumo teórico de ventas − mermas (v_stock_actual).
--   5. Los cálculos (costos, consumo, stock) viven en vistas SQL: si se corrige
--      una receta o un alias, todo el historial se recalcula solo.
--   6. Usuarios ligados a Supabase Auth; RLS por rol (Gerente, Administrador,
--      Funcionario). Sin políticas "allow_all".
--   7. Los ingredientes elaborados (salsas, bases) se costean con su receta y,
--      al vender, se descomponen en los ingredientes que se compran.
--
-- Revisión 2 (2026-12-06): costo de elaborados en cascada, fecha de recepción
-- en compras, calendario 2020–2040 con año ISO, ingresos sin doble conteo de
-- modificadores + cuadratura por venta, políticas RLS optimizadas, auditoría
-- con clave compuesta, protección del último Gerente y del correo,
-- correo_por_rut() solo para la service role.
-- Revisión 3 (2026-12-06): corregir una recepción conserva su fecha; ciclos y
-- cascadas de más de 6 niveles entre elaborados dejan el costo vacío
-- (v_elaborados_con_ciclo); no se pueden contar ni comprar elaborados con receta.
-- Revisión 4 (2026-12-06): estado_pago solo PAGADO / PENDIENTE (se elimina
-- NO_PAGADO; "vencido" lo calcula v_cuentas_por_pagar con la fecha de vencimiento).
--
-- Cómo ejecutarlo
--   * En un proyecto Supabase VACÍO (de pruebas), SQL Editor → pegar → Run.
--   * Si detecta tablas del esquema anterior (boletas / ventas.cod_venta) se
--     detiene sin cambiar nada.
--   * Es re-ejecutable: usa IF NOT EXISTS / OR REPLACE / ON CONFLICT.
--   * Todo corre en una transacción: si algo falla, no queda nada a medias.
--
-- Convenciones
--   * RUT canónico: sin puntos, con guion y DV en mayúscula → '76123456-8'.
--   * Montos en CLP. precio_unitario de compras = precio tal como figura en el
--     documento: NETO si es factura (el IVA se recupera), BRUTO si es boleta
--     (el IVA es costo). Así, en ambos casos, precio_unitario = costo real.
--   * Ventas FUDO: montos BRUTOS (con IVA). Las vistas calculan el neto con el
--     parámetro IVA de la tabla `parametros`.
--   * Nombres normalizados (columnas *_normalizado): los calcula la app como
--     minúsculas + sin espacios extra + sin tildes (ej. 'Jugo Maracuyá' →
--     'jugo maracuya'). Así un cambio menor de escritura en FUDO no rompe el vínculo.
-- ============================================================================

BEGIN;

-- ----------------------------------------------------------------------------
-- 0. Protección: no ejecutar sobre el esquema anterior
-- ----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'boletas')
       OR EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = 'public' AND table_name = 'ventas'
                    AND column_name = 'cod_venta') THEN
        RAISE EXCEPTION 'Se detectó el esquema anterior (boletas / ventas.cod_venta). '
                        'Ejecute el v2 en un proyecto Supabase vacío.';
    END IF;
END $$;

-- ----------------------------------------------------------------------------
-- 1. Parámetros generales
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parametros (
    clave        VARCHAR(40) PRIMARY KEY,
    valor        NUMERIC(14, 4) NOT NULL,
    descripcion  TEXT
);

INSERT INTO parametros (clave, valor, descripcion) VALUES
    ('IVA', 0.19, 'Tasa de IVA vigente (Chile)'),
    ('DIAS_ALERTA_VENCIMIENTO', 7, 'Días de anticipación para alertar documentos por vencer'),
    ('DIAS_COSTO_PROMEDIO', 90, 'Ventana en días para el costo promedio de compra')
ON CONFLICT (clave) DO NOTHING;

-- Fecha de hoy en Chile (Supabase corre en UTC: a las 22:00 de Chile ya es
-- "mañana" en UTC). Usar hoy() en vez de CURRENT_DATE.
CREATE OR REPLACE FUNCTION hoy() RETURNS DATE
LANGUAGE sql STABLE AS $$
    SELECT (NOW() AT TIME ZONE 'America/Santiago')::DATE;
$$;

-- ----------------------------------------------------------------------------
-- 2. Dimensión calendario (2020-01-01 a 2040-12-31)
--    dim_id = YYYYMMDD. Las tablas con fecha lo calculan solas (columna generada).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_calendario (
    dim_id            INT PRIMARY KEY,
    fecha             DATE NOT NULL UNIQUE,
    dia_semana        VARCHAR(10) NOT NULL,
    dia_semana_num    SMALLINT NOT NULL,          -- 1 = lunes … 7 = domingo
    semana_iso        SMALLINT NOT NULL,
    anio_iso          SMALLINT NOT NULL,          -- año al que pertenece la semana ISO
    mes_num           SMALLINT NOT NULL,
    mes               VARCHAR(12) NOT NULL,
    trimestre         SMALLINT NOT NULL,
    anio              SMALLINT NOT NULL,
    anio_mes          CHAR(7) NOT NULL,           -- '2026-11'
    es_fin_de_semana  BOOLEAN NOT NULL
);

INSERT INTO dim_calendario (dim_id, fecha, dia_semana, dia_semana_num, semana_iso, anio_iso,
                            mes_num, mes, trimestre, anio, anio_mes, es_fin_de_semana)
SELECT
    TO_CHAR(d, 'YYYYMMDD')::INT,
    d::DATE,
    (ARRAY['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo'])[EXTRACT(ISODOW FROM d)::INT],
    EXTRACT(ISODOW FROM d)::SMALLINT,
    EXTRACT(WEEK FROM d)::SMALLINT,
    EXTRACT(ISOYEAR FROM d)::SMALLINT,
    EXTRACT(MONTH FROM d)::SMALLINT,
    (ARRAY['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto',
           'Septiembre','Octubre','Noviembre','Diciembre'])[EXTRACT(MONTH FROM d)::INT],
    EXTRACT(QUARTER FROM d)::SMALLINT,
    EXTRACT(YEAR FROM d)::SMALLINT,
    TO_CHAR(d, 'YYYY-MM'),
    EXTRACT(ISODOW FROM d) IN (6, 7)
FROM GENERATE_SERIES('2020-01-01'::DATE, '2040-12-31'::DATE, INTERVAL '1 day') AS d
ON CONFLICT (dim_id) DO NOTHING;

-- ----------------------------------------------------------------------------
-- 3. Unidades de medida
--    tipo 'empaque' (caja, saco, bandeja…) no tiene conversión general: se
--    convierte por ingrediente en `conversiones_ingrediente`.
--    Cucharada/cucharadita son volumen; para ingredientes en masa (sal, azúcar)
--    también se usa `conversiones_ingrediente`.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS unidades_medida (
    cod_unidad     VARCHAR(10) PRIMARY KEY,
    nombre         VARCHAR(30) NOT NULL,
    tipo           VARCHAR(10) NOT NULL CHECK (tipo IN ('masa', 'volumen', 'unidad', 'empaque')),
    factor_a_base  NUMERIC(14, 6) NOT NULL CHECK (factor_a_base > 0)  -- base: KG, L, UN
);

INSERT INTO unidades_medida (cod_unidad, nombre, tipo, factor_a_base) VALUES
    ('KG',   'Kilogramo',   'masa',    1),
    ('G',    'Gramo',       'masa',    0.001),
    ('L',    'Litro',       'volumen', 1),
    ('ML',   'Mililitro',   'volumen', 0.001),
    ('CDA',  'Cucharada',   'volumen', 0.015),
    ('CDTA', 'Cucharadita', 'volumen', 0.005),
    ('UN',   'Unidad',      'unidad',  1),
    ('CAJA', 'Caja',        'empaque', 1),
    ('SACO', 'Saco',        'empaque', 1),
    ('BAND', 'Bandeja',     'empaque', 1),
    ('PAQ',  'Paquete',     'empaque', 1)
ON CONFLICT (cod_unidad) DO NOTHING;

-- Cómo se escribe cada unidad en las planillas → código del catálogo
CREATE TABLE IF NOT EXISTS unidad_alias (
    alias       VARCHAR(30) PRIMARY KEY,      -- siempre en minúsculas y sin tildes
    cod_unidad  VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad)
);

INSERT INTO unidad_alias (alias, cod_unidad) VALUES
    ('kg','KG'), ('kgs','KG'), ('kilo','KG'), ('kilos','KG'), ('kilogramo','KG'), ('kilogramos','KG'),
    ('g','G'), ('gr','G'), ('grs','G'), ('gramo','G'), ('gramos','G'),
    ('l','L'), ('lt','L'), ('lts','L'), ('litro','L'), ('litros','L'),
    ('ml','ML'), ('cc','ML'), ('mililitro','ML'), ('mililitros','ML'),
    ('cda','CDA'), ('cucharada','CDA'), ('cucharadas','CDA'),
    ('cdta','CDTA'), ('cucharadita','CDTA'), ('cucharaditas','CDTA'),
    ('un','UN'), ('ud','UN'), ('uds','UN'), ('und','UN'), ('unidad','UN'), ('unidades','UN'),
    ('caja','CAJA'), ('cajas','CAJA'), ('saco','SACO'), ('sacos','SACO'),
    ('bandeja','BAND'), ('bandejas','BAND'), ('paquete','PAQ'), ('paquetes','PAQ')
ON CONFLICT (alias) DO NOTHING;

-- ----------------------------------------------------------------------------
-- 4. Usuarios (perfil ligado a Supabase Auth)
--    La cuenta (correo + contraseña) vive en auth.users; aquí solo el perfil.
--    Los crea el Gerente desde la app (que usa la service role key en el
--    servidor). El login es por RUT: la app (en el servidor, con la service
--    role key) obtiene el correo con correo_por_rut() y autentica contra
--    Supabase Auth. El correo solo se cambia desde la app (trigger en sec. 15)
--    y siempre debe quedar al menos un Gerente activo.
--
--    PRIMER GERENTE (una sola vez, después de ejecutar este script):
--      1. Authentication → Users → Add user (correo + contraseña).
--      2. Ejecutar, reemplazando los valores:
--         INSERT INTO usuarios (id, rut, nombre, correo, rol)
--         SELECT id, '12345678-5', 'Nombre Gerente', email, 'Gerente'
--         FROM auth.users WHERE email = 'gerente@ejemplo.cl';
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS usuarios (
    id          UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    rut         VARCHAR(10) NOT NULL UNIQUE CHECK (rut ~ '^[0-9]{7,8}-[0-9K]$'),
    nombre      VARCHAR(100) NOT NULL,
    correo      VARCHAR(150) NOT NULL UNIQUE,
    rol         VARCHAR(20) NOT NULL CHECK (rol IN ('Gerente', 'Administrador', 'Funcionario')),
    activo      BOOLEAN NOT NULL DEFAULT TRUE,
    creado_en   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    creado_por  UUID REFERENCES usuarios(id)
);

-- Funciones de rol (SECURITY DEFINER para que las políticas no se bloqueen
-- leyendo la propia tabla usuarios)
CREATE OR REPLACE FUNCTION rol_actual() RETURNS TEXT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT rol FROM usuarios WHERE id = auth.uid() AND activo;
$$;

CREATE OR REPLACE FUNCTION es_usuario_activo() RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT rol_actual() IS NOT NULL;
$$;

CREATE OR REPLACE FUNCTION puede_cargar() RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT COALESCE(rol_actual() IN ('Gerente', 'Administrador'), FALSE);
$$;

CREATE OR REPLACE FUNCTION es_gerente() RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT COALESCE(rol_actual() = 'Gerente', FALSE);
$$;

-- Login por RUT: devuelve el correo de un usuario activo. Solo la puede usar
-- la service role (servidor de Streamlit): la clave anónima no puede
-- consultar correos a partir de RUTs.
CREATE OR REPLACE FUNCTION correo_por_rut(p_rut TEXT) RETURNS TEXT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT correo FROM usuarios WHERE rut = UPPER(p_rut) AND activo;
$$;

REVOKE ALL ON FUNCTION correo_por_rut(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION correo_por_rut(TEXT) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION correo_por_rut(TEXT) TO service_role;

-- Login: correo y estado de la cuenta (activa o no). La app valida primero la
-- contraseña y solo entonces avisa "cuenta desactivada"; con contraseña
-- incorrecta el mensaje es siempre el genérico (no revela qué RUT existen).
CREATE OR REPLACE FUNCTION cuenta_por_rut(p_rut TEXT)
RETURNS TABLE (correo VARCHAR, activo BOOLEAN)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT u.correo, u.activo FROM usuarios u WHERE u.rut = UPPER(p_rut);
$$;

REVOKE ALL ON FUNCTION cuenta_por_rut(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION cuenta_por_rut(TEXT) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION cuenta_por_rut(TEXT) TO service_role;

-- ----------------------------------------------------------------------------
-- 5. Registro de cargas (trazabilidad de cada Excel subido)
--    Revertir una carga = borrar las filas con ese id_carga y marcarla
--    REVERTIDA. Ojo: solo deshace inserciones; las filas que la carga
--    actualizó quedan registradas en auditoria_cambios.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cargas (
    id_carga        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo_planilla   VARCHAR(20) NOT NULL CHECK (tipo_planilla IN (
                        'FUDO_VENTAS', 'COMPRAS', 'PROVEEDORES', 'INGREDIENTES',
                        'RECETAS', 'CARTA', 'ALIAS_PRODUCTOS', 'GASTOS', 'CONTEO',
                        'MERMAS', 'LIBRO_COMPLETO')),
    nombre_archivo  VARCHAR(255) NOT NULL,
    hash_archivo    CHAR(64),                    -- SHA-256: avisa si se sube el mismo archivo
    ruta_storage    TEXT,                        -- respaldo del archivo en Supabase Storage
    periodo_desde   DATE,
    periodo_hasta   DATE,
    filas_leidas    INT NOT NULL DEFAULT 0,
    filas_insertadas   INT NOT NULL DEFAULT 0,
    filas_actualizadas INT NOT NULL DEFAULT 0,
    filas_rechazadas   INT NOT NULL DEFAULT 0,
    errores         JSONB,                       -- [{hoja, fila, columna, mensaje}]
    estado          VARCHAR(15) NOT NULL DEFAULT 'PROCESANDO' CHECK (estado IN (
                        'PROCESANDO', 'COMPLETADA', 'CON_ERRORES', 'FALLIDA', 'REVERTIDA')),
    creado_por      UUID REFERENCES usuarios(id) DEFAULT auth.uid(),
    creado_en       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cargas_tipo_fecha ON cargas(tipo_planilla, creado_en DESC);
CREATE INDEX IF NOT EXISTS idx_cargas_hash ON cargas(hash_archivo);

-- ----------------------------------------------------------------------------
-- 6. Proveedores
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proveedores (
    rut_proveedor  VARCHAR(10) PRIMARY KEY CHECK (rut_proveedor ~ '^[0-9]{7,8}-[0-9K]$'),
    nombre         VARCHAR(120) NOT NULL,
    giro           VARCHAR(120),
    contacto       VARCHAR(100),
    telefono       VARCHAR(20),
    email          VARCHAR(120),
    direccion      VARCHAR(150),
    activo         BOOLEAN NOT NULL DEFAULT TRUE,
    id_carga       BIGINT REFERENCES cargas(id_carga)
);

-- ----------------------------------------------------------------------------
-- 7. Recetas (cómo se prepara) — cantidades para TODO el rendimiento
--    Costo por porción = Σ ingredientes / rendimiento_porciones.
--    La planilla actual no trae rendimiento → 1 (cantidades por porción).
--    Receta de un ELABORADO (ej. salsa huancaína): rendimiento_porciones es la
--    cantidad producida en la unidad del ingrediente elaborado
--    (ej. salsa en G que rinde 2000 → 2000).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS recetas (
    cod_receta             VARCHAR(20) PRIMARY KEY,
    nombre                 VARCHAR(100) NOT NULL,
    rendimiento_porciones  NUMERIC(10, 2) NOT NULL DEFAULT 1 CHECK (rendimiento_porciones > 0),
    activo                 BOOLEAN NOT NULL DEFAULT TRUE,
    notas                  TEXT,
    id_carga               BIGINT REFERENCES cargas(id_carga)
);

-- ----------------------------------------------------------------------------
-- 8. Ingredientes (lo que se compra y se almacena, y los elaborados)
--    cod_unidad = unidad en que se controla el stock y se escriben las recetas.
--    es_elaborado = preparación interna (ej. salsa huancaína) — columna
--    "preparado" de la planilla (0 = directo, 1 = elaborado).
--    cod_receta = receta con que se prepara el elaborado: su costo sale de esa
--    receta y su consumo se descompone en los ingredientes base. Un elaborado
--    sin receta queda con "costo incompleto" hasta que se le asigne una.
--    Ya NO hay stock_actual: ver v_stock_actual.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ingredientes (
    cod_ingrediente     VARCHAR(20) PRIMARY KEY,
    nombre              VARCHAR(100) NOT NULL,
    nombre_normalizado  VARCHAR(100) NOT NULL UNIQUE,   -- permite cargar compras por nombre
    categoria           VARCHAR(40),                     -- Carnes, Verduras, Abarrotes, Bebidas…
    cod_unidad          VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    stock_minimo        NUMERIC(12, 3) NOT NULL DEFAULT 0 CHECK (stock_minimo >= 0),
    activo              BOOLEAN NOT NULL DEFAULT TRUE,
    es_elaborado        BOOLEAN NOT NULL DEFAULT FALSE,
    cod_receta          VARCHAR(20) REFERENCES recetas(cod_receta),
    id_carga            BIGINT REFERENCES cargas(id_carga),
    CONSTRAINT ck_ingrediente_receta CHECK (cod_receta IS NULL OR es_elaborado)
);

-- Conversiones que dependen del ingrediente:
--   1 [cod_unidad] = factor [unidad del ingrediente]
--   ej. Huevo (UN): 1 BAND = 30 · Arroz (G): 1 SACO = 25000 · Sal (G): 1 CDA = 18
CREATE TABLE IF NOT EXISTS conversiones_ingrediente (
    cod_ingrediente  VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente) ON DELETE CASCADE,
    cod_unidad       VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    factor           NUMERIC(14, 6) NOT NULL CHECK (factor > 0),
    PRIMARY KEY (cod_ingrediente, cod_unidad)
);

-- Ingredientes de cada receta (pueden ser elaborados)
CREATE TABLE IF NOT EXISTS detalle_receta (
    id_detalle       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cod_receta       VARCHAR(20) NOT NULL REFERENCES recetas(cod_receta) ON DELETE CASCADE,
    cod_ingrediente  VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente),
    cantidad         NUMERIC(12, 3) NOT NULL CHECK (cantidad > 0),
    cod_unidad       VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    id_carga         BIGINT REFERENCES cargas(id_carga),
    UNIQUE (cod_receta, cod_ingrediente)
);

-- ----------------------------------------------------------------------------
-- 9. Carta (lo que se vende) y vínculo con FUDO
--    tipo PLATO      → se costea con su receta
--    tipo REVENTA    → descuenta un ingrediente directo (ej. bebida en lata)
--    tipo SIN_COSTEO → no descuenta inventario (ej. "Jugos" cuyo sabor viene
--                      como modificador, o un menú del día variable)
--    precio_venta = precio de carta CON IVA (como en FUDO).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS carta_productos (
    cod_producto        VARCHAR(20) PRIMARY KEY,
    nombre              VARCHAR(120) NOT NULL,
    categoria           VARCHAR(60),
    tipo                VARCHAR(12) NOT NULL CHECK (tipo IN ('PLATO', 'REVENTA', 'SIN_COSTEO')),
    cod_receta          VARCHAR(20) REFERENCES recetas(cod_receta),
    cod_ingrediente     VARCHAR(20) REFERENCES ingredientes(cod_ingrediente),
    cantidad_por_venta  NUMERIC(12, 3) NOT NULL DEFAULT 1 CHECK (cantidad_por_venta > 0),
    precio_venta        NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (precio_venta >= 0),
    activo              BOOLEAN NOT NULL DEFAULT TRUE,
    id_carga            BIGINT REFERENCES cargas(id_carga),
    CONSTRAINT ck_carta_tipo CHECK (
        (tipo = 'PLATO'      AND cod_receta IS NOT NULL AND cod_ingrediente IS NULL) OR
        (tipo = 'REVENTA'    AND cod_ingrediente IS NOT NULL AND cod_receta IS NULL) OR
        (tipo = 'SIN_COSTEO' AND cod_receta IS NULL AND cod_ingrediente IS NULL))
);

-- Historial de precios (lo llena un trigger al cambiar precio_venta)
CREATE TABLE IF NOT EXISTS historial_precios_carta (
    cod_producto   VARCHAR(20) NOT NULL REFERENCES carta_productos(cod_producto) ON DELETE CASCADE,
    vigente_desde  DATE NOT NULL,
    precio_venta   NUMERIC(12, 2) NOT NULL,
    PRIMARY KEY (cod_producto, vigente_desde)
);

-- Nombre en FUDO (producto o modificador) → producto de la carta.
-- FUDO no exporta códigos, por eso el vínculo es por nombre normalizado.
CREATE TABLE IF NOT EXISTS producto_alias (
    nombre_normalizado  VARCHAR(150) PRIMARY KEY,
    nombre_fudo         VARCHAR(150) NOT NULL,     -- tal cual lo escribe FUDO
    cod_producto        VARCHAR(20) NOT NULL REFERENCES carta_productos(cod_producto),
    creado_en           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    id_carga            BIGINT REFERENCES cargas(id_carga)
);

CREATE INDEX IF NOT EXISTS idx_alias_producto ON producto_alias(cod_producto);

-- ----------------------------------------------------------------------------
-- 10. Compras (facturas, boletas y guías de proveedores de INSUMOS)
--     Clave natural: proveedor + tipo de documento + folio.
--     estado_recepcion se recalcula solo desde el detalle (trigger).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compras (
    id_compra          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rut_proveedor      VARCHAR(10) NOT NULL REFERENCES proveedores(rut_proveedor),
    tipo_documento     VARCHAR(15) NOT NULL DEFAULT 'BOLETA'
                       CHECK (tipo_documento IN ('FACTURA', 'BOLETA', 'GUIA_DESPACHO', 'OTRO')),
    folio              VARCHAR(30) NOT NULL,
    fecha_emision      DATE NOT NULL,
    dim_id             INT GENERATED ALWAYS AS (
                           (EXTRACT(YEAR FROM fecha_emision) * 10000
                          + EXTRACT(MONTH FROM fecha_emision) * 100
                          + EXTRACT(DAY FROM fecha_emision))::INT) STORED
                       REFERENCES dim_calendario(dim_id),
    fecha_vencimiento  DATE,
    fecha_pago         DATE,                       -- fecha efectiva de pago
    estado_pago        VARCHAR(10) NOT NULL DEFAULT 'PENDIENTE'
                       CHECK (estado_pago IN ('PAGADO', 'PENDIENTE')),  -- vencido: se calcula
    estado_recepcion   VARCHAR(25) NOT NULL DEFAULT 'NO_RECIBIDO'
                       CHECK (estado_recepcion IN ('RECIBIDO', 'PARCIALMENTE_RECIBIDO', 'NO_RECIBIDO')),
    medio_pago         VARCHAR(30),
    monto_neto         NUMERIC(12, 2),
    monto_iva          NUMERIC(12, 2),
    monto_total        NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (monto_total >= 0),
    observacion        TEXT,
    id_carga           BIGINT REFERENCES cargas(id_carga),
    creado_en          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_compra_documento UNIQUE (rut_proveedor, tipo_documento, folio),
    CONSTRAINT ck_compra_pago CHECK (estado_pago <> 'PAGADO' OR fecha_pago IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_compras_fecha ON compras(fecha_emision);
CREATE INDEX IF NOT EXISTS idx_compras_pago ON compras(estado_pago, fecha_vencimiento);

-- cod_unidad = unidad en que se COMPRA (puede diferir de la del ingrediente).
-- cantidad_recibida NULL = recepción aún no informada.
-- fecha_recepcion: se completa sola (trigger) si no viene en la planilla.
CREATE TABLE IF NOT EXISTS compra_detalle (
    id_detalle         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_compra          BIGINT NOT NULL REFERENCES compras(id_compra) ON DELETE CASCADE,
    cod_ingrediente    VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente),
    cod_unidad         VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    cantidad_pedida    NUMERIC(12, 3) NOT NULL CHECK (cantidad_pedida > 0),
    cantidad_recibida  NUMERIC(12, 3) CHECK (cantidad_recibida >= 0),
    fecha_recepcion    DATE,
    precio_unitario    NUMERIC(12, 2) NOT NULL CHECK (precio_unitario >= 0),
    subtotal           NUMERIC(14, 2) GENERATED ALWAYS AS (cantidad_pedida * precio_unitario) STORED,
    observacion        TEXT,
    id_carga           BIGINT REFERENCES cargas(id_carga),
    UNIQUE (id_compra, cod_ingrediente)
);

CREATE INDEX IF NOT EXISTS idx_compra_detalle_ing ON compra_detalle(cod_ingrediente);

-- ----------------------------------------------------------------------------
-- 11. Gastos operacionales (NO son insumos: no pasan por inventario)
--     tipo_costo FIJO/VARIABLE permite calcular punto de equilibrio en Looker.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categorias_gasto (
    cod_categoria  VARCHAR(25) PRIMARY KEY,
    nombre         VARCHAR(60) NOT NULL,
    tipo_costo     VARCHAR(8) NOT NULL CHECK (tipo_costo IN ('FIJO', 'VARIABLE')),
    activo         BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO categorias_gasto (cod_categoria, nombre, tipo_costo) VALUES
    ('ARRIENDO',          'Arriendo',                     'FIJO'),
    ('GASTOS_COMUNES',    'Gastos comunes',               'FIJO'),
    ('LUZ',               'Electricidad',                 'VARIABLE'),
    ('AGUA',              'Agua',                         'VARIABLE'),
    ('GAS',               'Gas',                          'VARIABLE'),
    ('INTERNET_TELEFONO', 'Internet y telefonía',         'FIJO'),
    ('REMUNERACIONES',    'Remuneraciones',               'FIJO'),
    ('LEYES_SOCIALES',    'Leyes sociales',               'FIJO'),
    ('CONTABILIDAD',      'Contabilidad y asesorías',     'FIJO'),
    ('PATENTES_PERMISOS', 'Patentes y permisos',          'FIJO'),
    ('SOFTWARE',          'Software y suscripciones (FUDO, etc.)', 'FIJO'),
    ('MANTENCION',        'Mantención y reparaciones',    'VARIABLE'),
    ('LIMPIEZA',          'Artículos de limpieza',        'VARIABLE'),
    ('DESECHABLES',       'Envases y desechables',        'VARIABLE'),
    ('COMISION_DELIVERY', 'Comisiones apps de delivery',  'VARIABLE'),
    ('COMISION_TARJETAS', 'Comisiones medios de pago',    'VARIABLE'),
    ('MARKETING',         'Publicidad y marketing',       'VARIABLE'),
    ('OTROS',             'Otros gastos',                 'VARIABLE')
ON CONFLICT (cod_categoria) DO NOTHING;

-- periodo = mes al que corresponde el gasto (primer día del mes).
-- Clave natural: categoría + período + proveedor + folio (NULL cuenta como
-- valor: un solo "ARRIENDO sin folio" por mes).
CREATE TABLE IF NOT EXISTS gastos_operacionales (
    id_gasto           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cod_categoria      VARCHAR(25) NOT NULL REFERENCES categorias_gasto(cod_categoria),
    periodo            DATE NOT NULL CHECK (EXTRACT(DAY FROM periodo) = 1),
    fecha_documento    DATE NOT NULL,
    dim_id             INT GENERATED ALWAYS AS (
                           (EXTRACT(YEAR FROM fecha_documento) * 10000
                          + EXTRACT(MONTH FROM fecha_documento) * 100
                          + EXTRACT(DAY FROM fecha_documento))::INT) STORED
                       REFERENCES dim_calendario(dim_id),
    rut_proveedor      VARCHAR(10) REFERENCES proveedores(rut_proveedor),
    tipo_documento     VARCHAR(15) CHECK (tipo_documento IN ('FACTURA', 'BOLETA', 'OTRO')),
    folio              VARCHAR(30),
    descripcion        VARCHAR(200),
    monto_neto         NUMERIC(12, 2),
    monto_iva          NUMERIC(12, 2),
    monto_total        NUMERIC(12, 2) NOT NULL CHECK (monto_total >= 0),
    fecha_vencimiento  DATE,
    fecha_pago         DATE,
    estado_pago        VARCHAR(10) NOT NULL DEFAULT 'PENDIENTE'
                       CHECK (estado_pago IN ('PAGADO', 'PENDIENTE')),  -- vencido: se calcula
    medio_pago         VARCHAR(30),
    id_carga           BIGINT REFERENCES cargas(id_carga),
    creado_en          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_gasto UNIQUE NULLS NOT DISTINCT (cod_categoria, periodo, rut_proveedor, folio),
    CONSTRAINT ck_gasto_pago CHECK (estado_pago <> 'PAGADO' OR fecha_pago IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_gastos_periodo ON gastos_operacionales(periodo);
CREATE INDEX IF NOT EXISTS idx_gastos_pago ON gastos_operacionales(estado_pago, fecha_vencimiento);

-- ----------------------------------------------------------------------------
-- 12. Ventas (export de FUDO, hoja por hoja)
--     Estrategia de carga: upsert de `ventas` por id_venta y, para cada venta
--     del archivo, borrar y reinsertar sus hojas hijas (FUDO no exporta un id
--     por línea). Re-subir un archivo es seguro.
--     Timestamps en hora local de Chile, tal como FUDO los exporta.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ventas (
    id_venta             BIGINT PRIMARY KEY,         -- "Id" de FUDO
    fecha                DATE NOT NULL,              -- "Fecha" (día comercial)
    dim_id               INT GENERATED ALWAYS AS (
                             (EXTRACT(YEAR FROM fecha) * 10000
                            + EXTRACT(MONTH FROM fecha) * 100
                            + EXTRACT(DAY FROM fecha))::INT) STORED
                         REFERENCES dim_calendario(dim_id),
    fecha_hora_creacion  TIMESTAMP NOT NULL,         -- "Creación"
    fecha_hora_cierre    TIMESTAMP,                  -- "Cerrada"
    caja                 VARCHAR(50),
    estado               VARCHAR(30) NOT NULL,       -- "Cerrada", "Cancelada"…
    cliente              VARCHAR(120),
    mesa                 VARCHAR(20),
    sala                 VARCHAR(50),
    personas             SMALLINT CHECK (personas >= 0),
    camarero             VARCHAR(100),
    total                NUMERIC(12, 2) NOT NULL,    -- bruto, sin propina
    fiscal               BOOLEAN,
    tipo_venta           VARCHAR(30),                -- Local, Mostrador, Delivery…
    comentario           TEXT,
    origen               VARCHAR(50),                -- app de delivery u otro origen
    id_origen            VARCHAR(80),
    id_carga             BIGINT REFERENCES cargas(id_carga)
);

CREATE INDEX IF NOT EXISTS idx_ventas_fecha ON ventas(fecha);

-- Hoja "Adiciones": una línea por producto agregado a la venta.
-- monto = precio total de la línea (cantidad × precio unitario), bruto.
CREATE TABLE IF NOT EXISTS venta_lineas (
    id_linea             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta             BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    creado_en            TIMESTAMP,
    producto_fudo        VARCHAR(150) NOT NULL,
    producto_normalizado VARCHAR(150) NOT NULL,
    categoria_fudo       VARCHAR(80),
    cantidad             NUMERIC(10, 3) NOT NULL,
    monto                NUMERIC(12, 2) NOT NULL,
    creada_por           VARCHAR(100),
    cocina               VARCHAR(50),
    cancelada            BOOLEAN NOT NULL DEFAULT FALSE,
    cancelada_por        VARCHAR(100),
    motivo_cancelacion   VARCHAR(150),
    comentario           TEXT
);

CREATE INDEX IF NOT EXISTS idx_venta_lineas_venta ON venta_lineas(id_venta);
CREATE INDEX IF NOT EXISTS idx_venta_lineas_producto ON venta_lineas(producto_normalizado);

-- Hoja "Adiciones de Modificadores" (ej. Jugos → "Jugo Maracuyá")
CREATE TABLE IF NOT EXISTS venta_modificadores (
    id_modificador           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta                 BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    id_adicion_fudo          BIGINT,
    creado_en                TIMESTAMP,
    producto_fudo            VARCHAR(150),            -- producto al que pertenece
    grupo_modificador        VARCHAR(100),
    modificador_fudo         VARCHAR(150) NOT NULL,
    modificador_normalizado  VARCHAR(150) NOT NULL,
    cantidad                 NUMERIC(10, 3) NOT NULL DEFAULT 1,
    precio                   NUMERIC(12, 2) NOT NULL DEFAULT 0,
    cancelada                BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_venta_mod_venta ON venta_modificadores(id_venta);
CREATE INDEX IF NOT EXISTS idx_venta_mod_nombre ON venta_modificadores(modificador_normalizado);

-- Hoja "Pagos": una venta puede pagarse con varios medios
CREATE TABLE IF NOT EXISTS venta_pagos (
    id_pago          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta         BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    fecha_hora_pago  TIMESTAMP,
    medio_pago       VARCHAR(50) NOT NULL,
    monto            NUMERIC(12, 2) NOT NULL,
    cancelado        BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_venta_pagos_venta ON venta_pagos(id_venta);

-- Hoja "Descuentos"
CREATE TABLE IF NOT EXISTS venta_descuentos (
    id_descuento  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta      BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    creado_en     TIMESTAMP,
    nombre        VARCHAR(100),
    valor         NUMERIC(12, 2) NOT NULL DEFAULT 0,
    porcentaje    NUMERIC(6, 2),
    creado_por    VARCHAR(100),
    cancelado     BOOLEAN NOT NULL DEFAULT FALSE
);

-- Hoja "Costos de Envío"
CREATE TABLE IF NOT EXISTS venta_costos_envio (
    id_envio   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta   BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    creado_en  TIMESTAMP,
    valor      NUMERIC(12, 2) NOT NULL DEFAULT 0,
    cancelado  BOOLEAN NOT NULL DEFAULT FALSE
);

-- Hoja "Propinas": NO es ingreso del restaurante, se guarda aparte
CREATE TABLE IF NOT EXISTS venta_propinas (
    id_propina  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_venta    BIGINT NOT NULL REFERENCES ventas(id_venta) ON DELETE CASCADE,
    valor       NUMERIC(12, 2) NOT NULL DEFAULT 0,
    creado_por  VARCHAR(100),
    cancelada   BOOLEAN NOT NULL DEFAULT FALSE
);

-- ----------------------------------------------------------------------------
-- 13. Inventario físico y mermas
--     Un conteo fija el stock real del ingrediente al CIERRE de ese día.
--     El primer conteo es el stock inicial (la columna stock_actual de la
--     planilla de ingredientes se carga como un conteo).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conteos_inventario (
    id_conteo    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fecha        DATE NOT NULL UNIQUE,
    dim_id       INT GENERATED ALWAYS AS (
                     (EXTRACT(YEAR FROM fecha) * 10000
                    + EXTRACT(MONTH FROM fecha) * 100
                    + EXTRACT(DAY FROM fecha))::INT) STORED
                 REFERENCES dim_calendario(dim_id),
    responsable  VARCHAR(100),
    observacion  TEXT,
    id_carga     BIGINT REFERENCES cargas(id_carga)
);

-- cantidad_contada en la unidad del ingrediente
CREATE TABLE IF NOT EXISTS conteo_detalle (
    id_conteo         BIGINT NOT NULL REFERENCES conteos_inventario(id_conteo) ON DELETE CASCADE,
    cod_ingrediente   VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente),
    cantidad_contada  NUMERIC(12, 3) NOT NULL CHECK (cantidad_contada >= 0),
    PRIMARY KEY (id_conteo, cod_ingrediente)
);

CREATE TABLE IF NOT EXISTS mermas (
    id_merma         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fecha            DATE NOT NULL,
    dim_id           INT GENERATED ALWAYS AS (
                         (EXTRACT(YEAR FROM fecha) * 10000
                        + EXTRACT(MONTH FROM fecha) * 100
                        + EXTRACT(DAY FROM fecha))::INT) STORED
                     REFERENCES dim_calendario(dim_id),
    cod_ingrediente  VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente),
    cantidad         NUMERIC(12, 3) NOT NULL CHECK (cantidad > 0),
    cod_unidad       VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    motivo           VARCHAR(20) NOT NULL CHECK (motivo IN (
                         'VENCIMIENTO', 'DETERIORO', 'ERROR_PREPARACION',
                         'DEVOLUCION_CLIENTE', 'ACCIDENTE', 'OTRO')),
    observacion      TEXT,
    id_carga         BIGINT REFERENCES cargas(id_carga)
);

CREATE INDEX IF NOT EXISTS idx_mermas_fecha ON mermas(fecha);

-- ----------------------------------------------------------------------------
-- 14. Auditoría de cambios (ediciones puntuales y actualizaciones por carga)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auditoria_cambios (
    id_auditoria  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tabla         VARCHAR(60) NOT NULL,
    registro      TEXT NOT NULL,             -- valor de la clave primaria
    operacion     VARCHAR(10) NOT NULL,      -- UPDATE / DELETE
    cambios       JSONB NOT NULL,            -- {campo: {antes, despues}} o fila borrada
    usuario_id    UUID DEFAULT auth.uid(),
    fecha         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_auditoria_tabla ON auditoria_cambios(tabla, registro);

-- ============================================================================
-- 15. FUNCIONES Y TRIGGERS
-- ============================================================================

-- Convierte una cantidad expresada en p_unidad a la unidad del ingrediente.
-- Devuelve NULL si no hay forma de convertir (falta una conversión).
CREATE OR REPLACE FUNCTION convertir_a_unidad_ingrediente(
    p_cod_ingrediente TEXT, p_cantidad NUMERIC, p_unidad TEXT
) RETURNS NUMERIC
LANGUAGE sql STABLE SET search_path = public AS $$
    SELECT CASE
             WHEN p_unidad = i.cod_unidad THEN p_cantidad
             WHEN ci.factor IS NOT NULL THEN p_cantidad * ci.factor
             WHEN uo.tipo = ud.tipo AND uo.tipo <> 'empaque'
                  THEN p_cantidad * uo.factor_a_base / ud.factor_a_base
           END
    FROM ingredientes i
    JOIN unidades_medida ud ON ud.cod_unidad = i.cod_unidad
    JOIN unidades_medida uo ON uo.cod_unidad = p_unidad
    LEFT JOIN conversiones_ingrediente ci
           ON ci.cod_ingrediente = i.cod_ingrediente AND ci.cod_unidad = p_unidad
    WHERE i.cod_ingrediente = p_cod_ingrediente;
$$;

-- fecha_recepcion de una línea de compra:
--   * sin cantidad recibida → NULL
--   * fecha explícita → se respeta
--   * corrección de una línea ya recibida, sin fecha → conserva la original
--     (si no, la mercadería podría quedar después de un conteo y sumarse dos veces)
--   * recepción nueva al cargar la planilla, sin fecha → fecha de emisión
--   * recepción nueva informada después (edición en la app), sin fecha → hoy()
CREATE OR REPLACE FUNCTION fn_fecha_recepcion() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
    IF COALESCE(NEW.cantidad_recibida, 0) = 0 THEN
        NEW.fecha_recepcion := NULL;
    ELSIF NEW.fecha_recepcion IS NULL THEN
        IF TG_OP = 'UPDATE' AND OLD.fecha_recepcion IS NOT NULL
           AND COALESCE(OLD.cantidad_recibida, 0) > 0 THEN
            NEW.fecha_recepcion := OLD.fecha_recepcion;
        ELSIF TG_OP = 'INSERT' THEN
            NEW.fecha_recepcion := (SELECT fecha_emision FROM compras WHERE id_compra = NEW.id_compra);
        ELSE
            NEW.fecha_recepcion := hoy();
        END IF;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_compra_detalle_fecha_recepcion ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_fecha_recepcion
    BEFORE INSERT OR UPDATE OF cantidad_recibida, fecha_recepcion ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_fecha_recepcion();

-- Los elaborados con receta no se cuentan ni se compran: se controlan a través
-- de sus ingredientes. Si se aceptaran, el dato se guardaría sin efecto alguno.
-- (Un elaborado SIN receta, ej. una salsa que se compra hecha, sí se permite.)
CREATE OR REPLACE FUNCTION fn_validar_no_elaborado() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
DECLARE
    v_receta TEXT;
BEGIN
    SELECT cod_receta INTO v_receta FROM ingredientes WHERE cod_ingrediente = NEW.cod_ingrediente;
    IF v_receta IS NOT NULL THEN
        RAISE EXCEPTION 'El ingrediente % es un elaborado con receta (%): no se % porque se controla a través de sus ingredientes',
            NEW.cod_ingrediente, v_receta,
            CASE TG_TABLE_NAME WHEN 'conteo_detalle' THEN 'cuenta' ELSE 'compra' END;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_conteo_no_elaborado ON conteo_detalle;
CREATE TRIGGER trg_conteo_no_elaborado
    BEFORE INSERT OR UPDATE OF cod_ingrediente ON conteo_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_validar_no_elaborado();

DROP TRIGGER IF EXISTS trg_compra_no_elaborado ON compra_detalle;
CREATE TRIGGER trg_compra_no_elaborado
    BEFORE INSERT OR UPDATE OF cod_ingrediente ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_validar_no_elaborado();

-- Y al revés: no se puede asignar una receta a un ingrediente que ya tiene
-- compras o conteos (esa historia dejaría de contar en silencio).
CREATE OR REPLACE FUNCTION fn_validar_receta_ingrediente() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
    IF NEW.cod_receta IS NOT NULL AND OLD.cod_receta IS NULL
       AND (EXISTS (SELECT 1 FROM compra_detalle WHERE cod_ingrediente = NEW.cod_ingrediente)
            OR EXISTS (SELECT 1 FROM conteo_detalle WHERE cod_ingrediente = NEW.cod_ingrediente)) THEN
        RAISE EXCEPTION 'El ingrediente % ya tiene compras o conteos registrados: cree un ingrediente elaborado nuevo para asignarle la receta %',
            NEW.cod_ingrediente, NEW.cod_receta;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_ingrediente_receta ON ingredientes;
CREATE TRIGGER trg_ingrediente_receta
    BEFORE UPDATE OF cod_receta ON ingredientes
    FOR EACH ROW EXECUTE FUNCTION fn_validar_receta_ingrediente();

-- estado_recepcion de la compra derivado de sus líneas
CREATE OR REPLACE FUNCTION fn_recalcular_recepcion() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_id BIGINT := COALESCE(NEW.id_compra, OLD.id_compra);
BEGIN
    UPDATE compras c SET estado_recepcion = r.estado
    FROM (
        SELECT CASE
                 WHEN BOOL_AND(COALESCE(cantidad_recibida, 0) >= cantidad_pedida) THEN 'RECIBIDO'
                 WHEN BOOL_AND(COALESCE(cantidad_recibida, 0) = 0) THEN 'NO_RECIBIDO'
                 ELSE 'PARCIALMENTE_RECIBIDO'
               END AS estado
        FROM compra_detalle WHERE id_compra = v_id
        HAVING COUNT(*) > 0
    ) r
    WHERE c.id_compra = v_id AND c.estado_recepcion IS DISTINCT FROM r.estado;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS trg_compra_detalle_recepcion ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_recepcion
    AFTER INSERT OR DELETE OR UPDATE OF cantidad_recibida, cantidad_pedida ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_recalcular_recepcion();

-- Historial de precios de carta
CREATE OR REPLACE FUNCTION fn_historial_precio() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.precio_venta IS DISTINCT FROM OLD.precio_venta THEN
        INSERT INTO historial_precios_carta (cod_producto, vigente_desde, precio_venta)
        VALUES (NEW.cod_producto, hoy(), NEW.precio_venta)
        ON CONFLICT (cod_producto, vigente_desde) DO UPDATE SET precio_venta = EXCLUDED.precio_venta;
    END IF;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS trg_carta_historial_precio ON carta_productos;
CREATE TRIGGER trg_carta_historial_precio
    AFTER INSERT OR UPDATE OF precio_venta ON carta_productos
    FOR EACH ROW EXECUTE FUNCTION fn_historial_precio();

-- Protección de usuarios:
--   * siempre debe quedar al menos un Gerente activo;
--   * el correo solo lo cambia la app con la service role key (debe coincidir
--     con auth.users.email, o el login por RUT deja de funcionar).
-- (SECURITY INVOKER a propósito: current_user es el rol real de quien edita)
CREATE OR REPLACE FUNCTION fn_proteger_usuarios() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
DECLARE
    v_deja_de_ser_gerente BOOLEAN := FALSE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.correo IS DISTINCT FROM OLD.correo
           AND current_user NOT IN ('service_role', 'postgres', 'supabase_admin') THEN
            RAISE EXCEPTION 'El correo solo se cambia desde Gestión de usuarios';
        END IF;
        v_deja_de_ser_gerente := OLD.rol = 'Gerente' AND OLD.activo
                                 AND (NEW.rol <> 'Gerente' OR NOT NEW.activo);
    ELSE
        v_deja_de_ser_gerente := OLD.rol = 'Gerente' AND OLD.activo;
    END IF;

    IF v_deja_de_ser_gerente AND NOT EXISTS (
        SELECT 1 FROM usuarios WHERE rol = 'Gerente' AND activo AND id <> OLD.id) THEN
        RAISE EXCEPTION 'Debe quedar al menos un Gerente activo';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_proteger_usuarios ON usuarios;
CREATE TRIGGER trg_proteger_usuarios
    BEFORE UPDATE OR DELETE ON usuarios
    FOR EACH ROW EXECUTE FUNCTION fn_proteger_usuarios();

-- Auditoría genérica. Argumentos del trigger = columnas de la clave primaria
-- (si son varias, el registro queda como 'valor1|valor2').
CREATE OR REPLACE FUNCTION fn_auditoria() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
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
            IF k <> 'id_carga' AND (v_new -> k) IS DISTINCT FROM (v_old -> k) THEN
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
END $$;

DO $$
DECLARE
    t RECORD;
BEGIN
    FOR t IN SELECT * FROM (VALUES
        ('usuarios', 'id'), ('proveedores', 'rut_proveedor'),
        ('ingredientes', 'cod_ingrediente'), ('recetas', 'cod_receta'),
        ('detalle_receta', 'id_detalle'), ('carta_productos', 'cod_producto'),
        ('producto_alias', 'nombre_normalizado'), ('compras', 'id_compra'),
        ('compra_detalle', 'id_detalle'), ('gastos_operacionales', 'id_gasto'),
        ('conteo_detalle', 'id_conteo,cod_ingrediente'), ('mermas', 'id_merma')
    ) AS v(tabla, pk) LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_auditoria ON %I', t.tabla);
        EXECUTE format('CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION fn_auditoria(%s)',
                       t.tabla,
                       (SELECT string_agg(quote_literal(c), ', ')
                          FROM unnest(string_to_array(t.pk, ',')) AS c));
    END LOOP;
END $$;

-- Edición puntual de recepción, permitida a TODO usuario activo (incluido
-- Funcionario, que normalmente recibe la mercadería). Gerente y Administrador
-- además pueden editar compras directamente (RLS).
-- Sin p_fecha_recepcion: una recepción nueva queda con fecha hoy(); una
-- corrección de cantidad conserva la fecha original.
CREATE OR REPLACE FUNCTION actualizar_recepcion(
    p_id_detalle BIGINT, p_cantidad_recibida NUMERIC,
    p_observacion TEXT DEFAULT NULL, p_fecha_recepcion DATE DEFAULT NULL
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NOT es_usuario_activo() THEN
        RAISE EXCEPTION 'Usuario no autorizado';
    END IF;
    IF p_cantidad_recibida IS NOT NULL AND p_cantidad_recibida < 0 THEN
        RAISE EXCEPTION 'La cantidad recibida no puede ser negativa';
    END IF;
    UPDATE compra_detalle
       SET cantidad_recibida = p_cantidad_recibida,
           fecha_recepcion = p_fecha_recepcion,
           observacion = COALESCE(p_observacion, observacion)
     WHERE id_detalle = p_id_detalle;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Línea de compra % no existe', p_id_detalle;
    END IF;
END $$;

REVOKE ALL ON FUNCTION actualizar_recepcion(BIGINT, NUMERIC, TEXT, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION actualizar_recepcion(BIGINT, NUMERIC, TEXT, DATE) TO authenticated;

-- ============================================================================
-- 16. VISTAS (capa semántica para la app y para Looker Studio)
--     security_invoker = true → respetan el RLS del usuario que consulta.
--     Cadena de costos:
--       v_costo_compra (lo comprado) ─┐
--       v_ingrediente_base (elaborados → ingredientes comprados) ─┴→ v_costo_ingrediente
--       → v_costo_receta → v_carta_costos → v_ventas_detalle
-- ============================================================================

-- Costo de COMPRA por unidad del ingrediente (en su propia unidad)
CREATE OR REPLACE VIEW v_costo_compra WITH (security_invoker = true) AS
WITH lineas AS (
    SELECT d.cod_ingrediente, c.fecha_emision, d.id_detalle, d.subtotal,
           convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_pedida, d.cod_unidad) AS cantidad_base
    FROM compra_detalle d
    JOIN compras c ON c.id_compra = d.id_compra
),
ultimo AS (
    SELECT DISTINCT ON (cod_ingrediente)
           cod_ingrediente, fecha_emision AS fecha_ultima_compra,
           subtotal / NULLIF(cantidad_base, 0) AS costo_unitario_ultimo
    FROM lineas
    WHERE cantidad_base IS NOT NULL
    ORDER BY cod_ingrediente, fecha_emision DESC, id_detalle DESC
),
promedio AS (
    SELECT cod_ingrediente,
           SUM(subtotal) / NULLIF(SUM(cantidad_base), 0) AS costo_unitario_promedio
    FROM lineas
    WHERE cantidad_base IS NOT NULL
      AND fecha_emision >= hoy() - (SELECT valor::INT FROM parametros WHERE clave = 'DIAS_COSTO_PROMEDIO')
    GROUP BY cod_ingrediente
)
SELECT i.cod_ingrediente, u.fecha_ultima_compra, u.costo_unitario_ultimo, p.costo_unitario_promedio,
       EXISTS (SELECT 1 FROM lineas l WHERE l.cod_ingrediente = i.cod_ingrediente
                                        AND l.cantidad_base IS NULL) AS tiene_unidad_sin_conversion
FROM ingredientes i
LEFT JOIN ultimo u ON u.cod_ingrediente = i.cod_ingrediente
LEFT JOIN promedio p ON p.cod_ingrediente = i.cod_ingrediente;

-- Árbol de descomposición de cada ingrediente (uso interno de las dos vistas
-- siguientes). Cada fila: ingrediente raíz → ingrediente alcanzado, con el
-- factor acumulado y la ruta de recetas recorridas.
CREATE OR REPLACE VIEW v_arbol_ingredientes WITH (security_invoker = true) AS
WITH RECURSIVE arbol (cod_ingrediente, cod_actual, factor, ruta, nivel) AS (
    SELECT i.cod_ingrediente, i.cod_ingrediente, 1::NUMERIC, ARRAY[]::VARCHAR[], 0
    FROM ingredientes i
  UNION ALL
    SELECT a.cod_ingrediente, d.cod_ingrediente,
           a.factor * convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad)
                    / r.rendimiento_porciones,
           a.ruta || r.cod_receta, a.nivel + 1
    FROM arbol a
    JOIN ingredientes x ON x.cod_ingrediente = a.cod_actual AND x.cod_receta IS NOT NULL
    JOIN recetas r ON r.cod_receta = x.cod_receta
    JOIN detalle_receta d ON d.cod_receta = r.cod_receta
    WHERE NOT (r.cod_receta = ANY (a.ruta)) AND a.nivel < 6
)
SELECT a.cod_ingrediente, a.cod_actual, a.factor, a.ruta, a.nivel,
       x.cod_receta AS receta_actual,
       CASE WHEN x.cod_receta IS NULL THEN NULL
            WHEN x.cod_receta = ANY (a.ruta) THEN 'CICLO'
            WHEN a.nivel >= 6 THEN 'PROFUNDIDAD_MAXIMA'
       END AS problema
FROM arbol a
JOIN ingredientes x ON x.cod_ingrediente = a.cod_actual;

-- Elaborados cuya descomposición no se pudo completar: hay un ciclo entre
-- recetas (A usa B y B usa A) o más de 6 niveles de elaborados. Su costo queda
-- vacío y los platos que los usan aparecen con "costo incompleto".
CREATE OR REPLACE VIEW v_elaborados_con_ciclo WITH (security_invoker = true) AS
SELECT a.cod_ingrediente, i.nombre, i.cod_receta, a.problema,
       a.cod_actual AS ingrediente_donde_se_corta,
       array_to_string(a.ruta || a.receta_actual, ' → ') AS ruta_recetas
FROM v_arbol_ingredientes a
JOIN ingredientes i ON i.cod_ingrediente = a.cod_ingrediente
WHERE a.problema IS NOT NULL;

-- Descompone cada ingrediente en ingredientes "base" (los que se compran):
--   ingrediente normal   → él mismo, factor 1
--   elaborado con receta → los ingredientes de su receta, en cascada,
--                          por 1 unidad del elaborado
-- factor = cantidad del ingrediente base (en su unidad) por 1 unidad del ingrediente.
-- factor NULL = descomposición incompleta (falta una conversión, hay un ciclo o
-- se superan 6 niveles): el costo queda vacío en vez de mostrar uno parcial.
CREATE OR REPLACE VIEW v_ingrediente_base WITH (security_invoker = true) AS
WITH incompletos AS (
    SELECT DISTINCT cod_ingrediente FROM v_arbol_ingredientes WHERE problema IS NOT NULL
)
SELECT a.cod_ingrediente, a.cod_actual AS cod_ingrediente_base,
       CASE WHEN BOOL_OR(a.factor IS NULL) OR BOOL_OR(n.cod_ingrediente IS NOT NULL) THEN NULL
            ELSE SUM(a.factor) END AS factor
FROM v_arbol_ingredientes a
LEFT JOIN incompletos n ON n.cod_ingrediente = a.cod_ingrediente
WHERE a.receta_actual IS NULL
GROUP BY a.cod_ingrediente, a.cod_actual;

-- Costo por unidad de cada ingrediente (comprado o elaborado): último y promedio
CREATE OR REPLACE VIEW v_costo_ingrediente WITH (security_invoker = true) AS
SELECT i.cod_ingrediente, i.nombre, i.categoria, i.cod_unidad, i.es_elaborado, i.cod_receta,
       cc.fecha_ultima_compra,
       CASE WHEN COUNT(b.cod_ingrediente_base) = 0
                 OR BOOL_OR(b.factor IS NULL OR cb.costo_unitario_ultimo IS NULL) THEN NULL
            ELSE SUM(b.factor * cb.costo_unitario_ultimo) END AS costo_unitario_ultimo,
       CASE WHEN COUNT(b.cod_ingrediente_base) = 0
                 OR BOOL_OR(b.factor IS NULL OR cb.costo_unitario_promedio IS NULL) THEN NULL
            ELSE SUM(b.factor * cb.costo_unitario_promedio) END AS costo_unitario_promedio,
       cc.tiene_unidad_sin_conversion
FROM ingredientes i
LEFT JOIN v_costo_compra cc ON cc.cod_ingrediente = i.cod_ingrediente
LEFT JOIN v_ingrediente_base b ON b.cod_ingrediente = i.cod_ingrediente
LEFT JOIN v_costo_compra cb ON cb.cod_ingrediente = b.cod_ingrediente_base
GROUP BY i.cod_ingrediente, i.nombre, i.categoria, i.cod_unidad, i.es_elaborado, i.cod_receta,
         cc.fecha_ultima_compra, cc.tiene_unidad_sin_conversion;

-- Escandallo: costo por porción de cada receta (al último costo de compra)
CREATE OR REPLACE VIEW v_costo_receta WITH (security_invoker = true) AS
SELECT r.cod_receta, r.nombre, r.rendimiento_porciones,
       SUM(convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad)
           * ci.costo_unitario_ultimo) / r.rendimiento_porciones AS costo_porcion,
       COUNT(d.id_detalle) AS n_ingredientes,
       COUNT(d.id_detalle) FILTER (
           WHERE ci.costo_unitario_ultimo IS NULL
              OR convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad) IS NULL
       ) AS n_ingredientes_sin_costo
FROM recetas r
LEFT JOIN detalle_receta d ON d.cod_receta = r.cod_receta
LEFT JOIN v_costo_ingrediente ci ON ci.cod_ingrediente = d.cod_ingrediente
GROUP BY r.cod_receta, r.nombre, r.rendimiento_porciones;

-- Costo teórico y margen de cada producto de la carta
CREATE OR REPLACE VIEW v_carta_costos WITH (security_invoker = true) AS
SELECT p.cod_producto, p.nombre, p.categoria, p.tipo, p.activo,
       p.precio_venta,
       ROUND(p.precio_venta / (1 + iva.valor), 2) AS precio_neto,
       CASE p.tipo
           WHEN 'PLATO'   THEN cr.costo_porcion
           WHEN 'REVENTA' THEN ci.costo_unitario_ultimo * p.cantidad_por_venta
           ELSE 0
       END AS costo_teorico,
       CASE WHEN p.tipo = 'PLATO' THEN cr.n_ingredientes_sin_costo > 0
            WHEN p.tipo = 'REVENTA' THEN ci.costo_unitario_ultimo IS NULL
            ELSE FALSE END AS costo_incompleto
FROM carta_productos p
CROSS JOIN (SELECT valor FROM parametros WHERE clave = 'IVA') iva
LEFT JOIN v_costo_receta cr ON cr.cod_receta = p.cod_receta
LEFT JOIN v_costo_ingrediente ci ON ci.cod_ingrediente = p.cod_ingrediente;

-- Línea de venta enriquecida (una fila por producto vendido o modificador).
-- INGRESOS: solo las líneas de producto suman monto_bruto. Los modificadores
-- muestran su precio en precio_modificador (informativo) y aportan consumo de
-- insumos, pero NO se suman como ingreso, para no contar dos veces la venta.
-- La vista v_ventas_cuadratura verifica, venta por venta, que esto cuadre con
-- el total de FUDO.
CREATE OR REPLACE VIEW v_ventas_detalle WITH (security_invoker = true) AS
WITH items AS (
    SELECT l.id_venta, 'PRODUCTO'::TEXT AS origen_item, l.producto_fudo AS nombre_fudo,
           l.producto_normalizado AS nombre_normalizado, l.categoria_fudo,
           l.cantidad, l.monto, 0::NUMERIC AS precio_modificador,
           l.cancelada, l.motivo_cancelacion
    FROM venta_lineas l
    UNION ALL
    SELECT m.id_venta, 'MODIFICADOR', m.modificador_fudo, m.modificador_normalizado,
           m.grupo_modificador, m.cantidad, 0, m.precio, m.cancelada, NULL
    FROM venta_modificadores m
)
SELECT v.id_venta, v.fecha, v.dim_id, v.fecha_hora_creacion,
       EXTRACT(HOUR FROM v.fecha_hora_creacion)::SMALLINT AS hora,
       v.tipo_venta, v.sala, v.origen, v.estado AS estado_venta,
       it.origen_item, it.nombre_fudo, it.nombre_normalizado, it.categoria_fudo,
       a.cod_producto, cc.nombre AS producto_carta, cc.categoria AS categoria_carta, cc.tipo AS tipo_producto,
       it.cantidad, it.monto AS monto_bruto,
       ROUND(it.monto / (1 + iva.valor), 2) AS monto_neto,
       it.precio_modificador,
       it.cantidad * cc.costo_teorico AS costo_teorico,
       it.cancelada, it.motivo_cancelacion,
       (a.cod_producto IS NOT NULL) AS vinculado
FROM items it
JOIN ventas v ON v.id_venta = it.id_venta
CROSS JOIN (SELECT valor FROM parametros WHERE clave = 'IVA') iva
LEFT JOIN producto_alias a ON a.nombre_normalizado = it.nombre_normalizado
LEFT JOIN v_carta_costos cc ON cc.cod_producto = a.cod_producto;

-- Cuadratura por venta: total FUDO vs líneas − descuentos + envíos.
-- Si una venta no cuadra y su diferencia es igual a la suma de modificadores,
-- FUDO cobra los modificadores aparte y hay que sumarlos como ingreso.
CREATE OR REPLACE VIEW v_ventas_cuadratura WITH (security_invoker = true) AS
SELECT v.id_venta, v.fecha, v.estado, v.total,
       COALESCE(l.lineas, 0) AS suma_lineas,
       COALESCE(m.modificadores, 0) AS suma_modificadores,
       COALESCE(d.descuentos, 0) AS suma_descuentos,
       COALESCE(e.envios, 0) AS suma_envios,
       v.total - (COALESCE(l.lineas, 0) - COALESCE(d.descuentos, 0) + COALESCE(e.envios, 0)) AS diferencia,
       ABS(v.total - (COALESCE(l.lineas, 0) - COALESCE(d.descuentos, 0) + COALESCE(e.envios, 0))) < 1 AS cuadra
FROM ventas v
LEFT JOIN (SELECT id_venta, SUM(monto) AS lineas FROM venta_lineas
           WHERE NOT cancelada GROUP BY id_venta) l ON l.id_venta = v.id_venta
LEFT JOIN (SELECT id_venta, SUM(precio) AS modificadores FROM venta_modificadores
           WHERE NOT cancelada GROUP BY id_venta) m ON m.id_venta = v.id_venta
LEFT JOIN (SELECT id_venta, SUM(valor) AS descuentos FROM venta_descuentos
           WHERE NOT cancelado GROUP BY id_venta) d ON d.id_venta = v.id_venta
LEFT JOIN (SELECT id_venta, SUM(valor) AS envios FROM venta_costos_envio
           WHERE NOT cancelado GROUP BY id_venta) e ON e.id_venta = v.id_venta;

-- Consumo teórico de ingredientes BASE por día, según ventas y recetas
-- (los elaborados se descomponen en los ingredientes que se compran).
CREATE OR REPLACE VIEW v_consumo_teorico WITH (security_invoker = true) AS
WITH vendidos AS (
    SELECT vd.fecha, vd.cod_producto, SUM(vd.cantidad) AS cantidad
    FROM v_ventas_detalle vd
    WHERE NOT vd.cancelada
      AND vd.estado_venta NOT ILIKE 'cancel%' AND vd.estado_venta NOT ILIKE 'anul%'
      AND vd.cod_producto IS NOT NULL
    GROUP BY vd.fecha, vd.cod_producto
),
directo AS (
    SELECT s.fecha, d.cod_ingrediente,
           s.cantidad * convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad, d.cod_unidad)
                      / r.rendimiento_porciones AS cantidad
    FROM vendidos s
    JOIN carta_productos p ON p.cod_producto = s.cod_producto AND p.tipo = 'PLATO'
    JOIN recetas r ON r.cod_receta = p.cod_receta
    JOIN detalle_receta d ON d.cod_receta = r.cod_receta
    UNION ALL
    SELECT s.fecha, p.cod_ingrediente, s.cantidad * p.cantidad_por_venta
    FROM vendidos s
    JOIN carta_productos p ON p.cod_producto = s.cod_producto AND p.tipo = 'REVENTA'
)
SELECT di.fecha, b.cod_ingrediente_base AS cod_ingrediente,
       SUM(di.cantidad * b.factor) AS cantidad
FROM directo di
JOIN v_ingrediente_base b ON b.cod_ingrediente = di.cod_ingrediente
GROUP BY di.fecha, b.cod_ingrediente_base;

-- Kardex de ingredientes base (+ entra, − sale), en la unidad del ingrediente.
-- Las compras entran en su fecha de RECEPCIÓN (o de emisión si no se informó).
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
GROUP BY fecha, cod_ingrediente
UNION ALL
SELECT m.fecha, b.cod_ingrediente_base, 'MERMA',
       -convertir_a_unidad_ingrediente(m.cod_ingrediente, m.cantidad, m.cod_unidad) * b.factor,
       m.motivo
FROM mermas m
JOIN v_ingrediente_base b ON b.cod_ingrediente = m.cod_ingrediente;

-- Stock teórico actual = último conteo + movimientos posteriores.
-- Solo ingredientes base: los elaborados con receta se controlan a través de
-- los ingredientes con que se preparan.
CREATE OR REPLACE VIEW v_stock_actual WITH (security_invoker = true) AS
WITH ultimo_conteo AS (
    SELECT DISTINCT ON (cd.cod_ingrediente)
           cd.cod_ingrediente, c.fecha, cd.cantidad_contada
    FROM conteo_detalle cd
    JOIN conteos_inventario c ON c.id_conteo = cd.id_conteo
    ORDER BY cd.cod_ingrediente, c.fecha DESC
),
stock AS (
    SELECT i.cod_ingrediente,
           uc.fecha AS fecha_ultimo_conteo,
           COALESCE(uc.cantidad_contada, 0)
             + COALESCE(SUM(m.cantidad), 0) AS stock_teorico
    FROM ingredientes i
    LEFT JOIN ultimo_conteo uc ON uc.cod_ingrediente = i.cod_ingrediente
    LEFT JOIN v_movimientos_inventario m
           ON m.cod_ingrediente = i.cod_ingrediente
          AND m.fecha > COALESCE(uc.fecha, '-infinity'::DATE)
    WHERE i.cod_receta IS NULL
    GROUP BY i.cod_ingrediente, uc.fecha, uc.cantidad_contada
)
SELECT i.cod_ingrediente, i.nombre, i.categoria, i.cod_unidad, i.activo,
       s.fecha_ultimo_conteo, s.stock_teorico, i.stock_minimo,
       (i.activo AND s.stock_teorico <= i.stock_minimo) AS bajo_minimo,
       s.stock_teorico * ci.costo_unitario_ultimo AS stock_valorizado
FROM ingredientes i
JOIN stock s ON s.cod_ingrediente = i.cod_ingrediente
LEFT JOIN v_costo_compra ci ON ci.cod_ingrediente = i.cod_ingrediente;

-- Diferencias de inventario: físico contado vs teórico esperado ese día
CREATE OR REPLACE VIEW v_diferencias_conteo WITH (security_invoker = true) AS
WITH conteos AS (
    SELECT c.fecha, cd.cod_ingrediente, cd.cantidad_contada,
           LAG(c.fecha) OVER w AS fecha_anterior,
           LAG(cd.cantidad_contada) OVER w AS cantidad_anterior
    FROM conteo_detalle cd
    JOIN conteos_inventario c ON c.id_conteo = cd.id_conteo
    WINDOW w AS (PARTITION BY cd.cod_ingrediente ORDER BY c.fecha)
)
SELECT k.fecha, k.cod_ingrediente, i.nombre, i.cod_unidad,
       k.fecha_anterior,
       k.cantidad_anterior + COALESCE(SUM(m.cantidad), 0) AS cantidad_teorica,
       k.cantidad_contada,
       k.cantidad_contada - (k.cantidad_anterior + COALESCE(SUM(m.cantidad), 0)) AS diferencia
FROM conteos k
JOIN ingredientes i ON i.cod_ingrediente = k.cod_ingrediente AND i.cod_receta IS NULL
LEFT JOIN v_movimientos_inventario m
       ON m.cod_ingrediente = k.cod_ingrediente
      AND m.fecha > k.fecha_anterior AND m.fecha <= k.fecha
WHERE k.fecha_anterior IS NOT NULL
GROUP BY k.fecha, k.cod_ingrediente, i.nombre, i.cod_unidad,
         k.fecha_anterior, k.cantidad_anterior, k.cantidad_contada;

-- Documentos por pagar (compras + gastos) con situación de vencimiento
CREATE OR REPLACE VIEW v_cuentas_por_pagar WITH (security_invoker = true) AS
WITH docs AS (
    SELECT 'COMPRA'::TEXT AS origen, c.id_compra AS id_documento, c.rut_proveedor,
           c.tipo_documento, c.folio, c.fecha_emision, c.fecha_vencimiento,
           c.monto_total, c.estado_pago
    FROM compras c
    UNION ALL
    SELECT 'GASTO', g.id_gasto, g.rut_proveedor, g.tipo_documento, g.folio,
           g.fecha_documento, g.fecha_vencimiento, g.monto_total, g.estado_pago
    FROM gastos_operacionales g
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

-- Nombres de FUDO que aún no están vinculados a la carta
CREATE OR REPLACE VIEW v_productos_sin_vincular WITH (security_invoker = true) AS
SELECT vd.nombre_normalizado, MIN(vd.nombre_fudo) AS nombre_fudo,
       MIN(vd.origen_item) AS origen_item, MIN(vd.categoria_fudo) AS categoria_fudo,
       SUM(vd.cantidad) AS cantidad_vendida, SUM(vd.monto_bruto) AS monto_bruto,
       MIN(vd.fecha) AS primera_venta, MAX(vd.fecha) AS ultima_venta
FROM v_ventas_detalle vd
WHERE NOT vd.vinculado
GROUP BY vd.nombre_normalizado;

-- Estado de la última carga de cada tipo de planilla.
-- SOLO PARA LA APP (cruza cargas y usuarios; no usar en Looker).
CREATE OR REPLACE VIEW v_ultimas_cargas WITH (security_invoker = true) AS
SELECT DISTINCT ON (c.tipo_planilla)
       c.tipo_planilla, c.id_carga, c.nombre_archivo, c.estado,
       c.periodo_desde, c.periodo_hasta,
       c.filas_insertadas, c.filas_actualizadas, c.filas_rechazadas,
       u.nombre AS cargado_por, c.creado_en
FROM cargas c
LEFT JOIN usuarios u ON u.id = c.creado_por
WHERE c.estado <> 'REVERTIDA'
ORDER BY c.tipo_planilla, c.creado_en DESC;

-- ============================================================================
-- 17. ROW LEVEL SECURITY
--   Lectura:   todo usuario activo (Gerente, Administrador, Funcionario).
--   Escritura: Gerente y Administrador (cargas y ediciones puntuales).
--   Funcionario: solo lectura + actualizar_recepcion().
--   usuarios:  cada uno ve su perfil; el Gerente ve y edita todos. Las altas
--              las hace la app con la service role key (que omite RLS).
--   anon:      sin acceso a nada.
--   Las funciones van dentro de (SELECT …) para que PostgreSQL las evalúe una
--   vez por consulta y no una vez por fila (recomendación de Supabase).
-- ============================================================================
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'parametros', 'dim_calendario', 'unidades_medida', 'unidad_alias',
        'cargas', 'proveedores', 'ingredientes', 'conversiones_ingrediente',
        'recetas', 'detalle_receta', 'carta_productos', 'historial_precios_carta',
        'producto_alias', 'compras', 'compra_detalle', 'categorias_gasto',
        'gastos_operacionales', 'ventas', 'venta_lineas', 'venta_modificadores',
        'venta_pagos', 'venta_descuentos', 'venta_costos_envio', 'venta_propinas',
        'conteos_inventario', 'conteo_detalle', 'mermas'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS lectura ON %I', t);
        EXECUTE format('CREATE POLICY lectura ON %I FOR SELECT TO authenticated '
                       'USING ((SELECT es_usuario_activo()))', t);
        EXECUTE format('DROP POLICY IF EXISTS escritura ON %I', t);
        EXECUTE format('CREATE POLICY escritura ON %I FOR ALL TO authenticated '
                       'USING ((SELECT puede_cargar())) WITH CHECK ((SELECT puede_cargar()))', t);
    END LOOP;
END $$;

-- Catálogos de sistema: solo el Gerente los modifica
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['parametros', 'dim_calendario', 'unidades_medida', 'categorias_gasto'] LOOP
        EXECUTE format('DROP POLICY IF EXISTS escritura ON %I', t);
        EXECUTE format('CREATE POLICY escritura ON %I FOR ALL TO authenticated '
                       'USING ((SELECT es_gerente())) WITH CHECK ((SELECT es_gerente()))', t);
    END LOOP;
END $$;

ALTER TABLE usuarios ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lectura ON usuarios;
CREATE POLICY lectura ON usuarios FOR SELECT TO authenticated
    USING (id = (SELECT auth.uid()) OR (SELECT es_gerente()));
DROP POLICY IF EXISTS edicion_gerente ON usuarios;
CREATE POLICY edicion_gerente ON usuarios FOR UPDATE TO authenticated
    USING ((SELECT es_gerente())) WITH CHECK ((SELECT es_gerente()));

ALTER TABLE auditoria_cambios ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lectura ON auditoria_cambios;
CREATE POLICY lectura ON auditoria_cambios FOR SELECT TO authenticated
    USING ((SELECT puede_cargar()));
-- (los registros de auditoría solo los inserta el trigger; nadie los edita)

-- ----------------------------------------------------------------------------
-- 17b. PERMISOS DE LA API (Data API / PostgREST)
--   En los proyectos nuevos de Supabase las tablas creadas por SQL ya no
--   quedan expuestas a los roles de la API: sin esto, la app recibe
--   "permission denied for table ...". Esto solo abre la puerta; qué filas
--   ve o modifica cada usuario lo siguen decidiendo las políticas RLS.
--   authenticated: SELECT en todo; INSERT/UPDATE/DELETE en tablas (no en
--                  vistas ni en la auditoría, que solo escribe el trigger).
--   service_role:  todo (servidor: login por RUT y gestión de usuarios).
--   anon:          nada.
-- ----------------------------------------------------------------------------
GRANT USAGE ON SCHEMA public TO authenticated, service_role;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO authenticated;   -- tablas y vistas
GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;

GRANT INSERT, UPDATE, DELETE ON
    parametros, dim_calendario, unidades_medida, unidad_alias, usuarios, cargas,
    proveedores, recetas, ingredientes, conversiones_ingrediente, detalle_receta,
    carta_productos, historial_precios_carta, producto_alias, compras, compra_detalle,
    categorias_gasto, gastos_operacionales, ventas, venta_lineas, venta_modificadores,
    venta_pagos, venta_descuentos, venta_costos_envio, venta_propinas,
    conteos_inventario, conteo_detalle, mermas
TO authenticated;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated, service_role;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO authenticated, service_role;
-- Las funciones de login siguen siendo exclusivas del servidor
REVOKE EXECUTE ON FUNCTION correo_por_rut(TEXT) FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION cuenta_por_rut(TEXT) FROM PUBLIC, anon, authenticated;

COMMIT;

-- ============================================================================
-- 18. (OPCIONAL) USUARIO DE SOLO LECTURA PARA LOOKER STUDIO
--   Ejecutar aparte, reemplazando la contraseña. Conectar Looker con el
--   conector PostgreSQL al "Session pooler" de Supabase (Project Settings →
--   Database → Connection string), usuario: looker_lector.<project-ref>
--   No tiene acceso a usuarios, auditoria_cambios ni cargas, por lo que la
--   vista v_ultimas_cargas (solo para la app) no funciona desde Looker.
-- ============================================================================
-- CREATE ROLE looker_lector LOGIN PASSWORD 'REEMPLAZAR_POR_UNA_CLAVE_SEGURA';
-- GRANT USAGE ON SCHEMA public TO looker_lector;
-- GRANT SELECT ON ALL TABLES IN SCHEMA public TO looker_lector;
-- REVOKE SELECT ON usuarios, auditoria_cambios, cargas, v_ultimas_cargas FROM looker_lector;
-- DO $$
-- DECLARE t TEXT;
-- BEGIN
--     FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public'
--              AND tablename NOT IN ('usuarios', 'auditoria_cambios', 'cargas') LOOP
--         EXECUTE format('DROP POLICY IF EXISTS lectura_looker ON %I', t);
--         EXECUTE format('CREATE POLICY lectura_looker ON %I FOR SELECT TO looker_lector USING (true)', t);
--     END LOOP;
-- END $$;
-- ============================================================================
-- FIN DEL SCRIPT
-- ============================================================================
