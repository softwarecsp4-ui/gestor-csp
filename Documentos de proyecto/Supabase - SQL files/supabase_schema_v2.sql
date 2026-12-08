-- ============================================================================
-- GESTOR CSP · Con Sabor Peruano · ESQUEMA v2 (Supabase / PostgreSQL 15+)
-- ============================================================================
-- Flujo:  Excel (planillas propias + export de FUDO) → Streamlit (valida y carga)
--         → Supabase (este esquema) → Data Studio (KPIs, vía vistas v_*)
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
-- Revisión 5 (2026-12-06): recepción por línea (cantidad facturada vs recibida,
-- estado OK/FALTANTE/SOBRANTE; la boleta queda COMPLETA o CON_DIFERENCIAS),
-- totales de la compra calculados desde sus líneas, compras sin documento
-- (folio automático SD-AAAAMMDD-n), cuenta_por_rut y permisos de la API (17b).
-- Revisión 3 (2026-12-06): corregir una recepción conserva su fecha; ciclos y
-- cascadas de más de 6 niveles entre elaborados dejan el costo vacío
-- (v_elaborados_con_ciclo); no se pueden contar ni comprar elaborados con receta.
-- Revisión 4 (2026-12-06): estado_pago solo PAGADO / PENDIENTE (se elimina
-- NO_PAGADO; "vencido" lo calcula v_cuentas_por_pagar con la fecha de vencimiento).
-- Revisión 6 (2026-12-06): medios de pago y categorías de ingredientes como
-- catálogos (medios_pago, categorias_ingrediente); código de ingrediente
-- automático ING-0001; el Administrador también administra envases; fecha de
-- pago por defecto = fecha del documento cuando el estado es PAGADO.
-- Revisión 7 (2026-12-06): importar_plantilla() carga una plantilla completa
-- (proveedores → ingredientes → compras) todo o nada y la registra en cargas;
-- revertir_carga() deshace una carga de plantilla.
-- Revisión 8 (2026-12-06): guardar_compra() edita una compra todo o nada;
-- la unidad de stock de un ingrediente en uso no se puede cambiar.
-- Revisión 9 (2026-12-07): ajustes_app (link del informe de Data Studio para el
-- Dashboard); ajustar_stock() / eliminar_ajuste_stock() registran o deshacen el
-- stock real de ingredientes (queda como conteo físico del día).
-- Revisión 10 (2026-12-07): importar_carta_fudo() carga la exportación de productos
-- de FUDO (carta, precios con historial, recetas vacías de los platos e ingredientes
-- de reventa); importar_ventas_fudo() carga las ventas (reemplaza días ya cargados
-- solo si se confirma); vincular_productos(); revertir_carga() también revierte
-- ventas de FUDO; carta_productos.id_fudo.
-- Revisión 11 (2026-12-07): importar_recetas() carga la plantilla de recetas (platos,
-- preparaciones con rendimiento e ingredientes nuevos); v_requerimiento_producto y
-- v_porciones_disponibles; parámetro META_FOOD_COST.
-- Revisión 12 (2026-12-07): esquema `reportes` con una vista por KPI para Data
-- Studio y usuario de solo lectura looker_lector (sin acceso a las tablas).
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
                ON UPDATE CASCADE ON DELETE CASCADE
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
-- 8a. Categorías de ingredientes (las administran Gerente y Administrador;
--     una categoría con ingredientes no se puede eliminar)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categorias_ingrediente (
    nombre  VARCHAR(40) PRIMARY KEY CHECK (nombre = btrim(nombre) AND nombre <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_categorias_ingrediente_nombre ON categorias_ingrediente (lower(nombre));

-- ----------------------------------------------------------------------------
-- 8. Ingredientes (lo que se compra y se almacena, y los elaborados)
--    cod_ingrediente: si no se indica, se asigna solo (ING-0001, ING-0002…).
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
    categoria           VARCHAR(40) REFERENCES categorias_ingrediente(nombre) ON UPDATE CASCADE,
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
    cod_unidad       VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad) ON DELETE CASCADE,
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
-- 10a. Medios de pago de compras y gastos (los administran Gerente y
--      Administrador; uno ya usado se desactiva en vez de eliminarse).
--      Las ventas de FUDO traen sus propios medios (venta_pagos).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS medios_pago (
    nombre  VARCHAR(30) PRIMARY KEY CHECK (nombre = btrim(nombre) AND nombre <> ''),
    activo  BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_medios_pago_nombre ON medios_pago (lower(nombre));

INSERT INTO medios_pago (nombre) VALUES
    ('Efectivo'), ('Transferencia'), ('Débito'), ('Crédito'), ('Cheque')
ON CONFLICT DO NOTHING;

-- ----------------------------------------------------------------------------
-- 10. Compras (facturas, boletas y guías de proveedores de INSUMOS)
--     Clave natural: proveedor + tipo de documento + folio (N° Boleta/Factura).
--     Sin documento (feria, verdulería): tipo SIN_DOCUMENTO y, si no se indica
--     folio, se genera solo: SD-AAAAMMDD-n.
--     Se calculan solos desde las líneas (trigger), no se ingresan:
--       estado_recepcion: COMPLETA si todo llegó como se facturó, si no CON_DIFERENCIAS.
--       monto_neto / monto_iva / monto_total: FACTURA y GUIA_DESPACHO tienen
--       precios netos (total = neto + IVA); BOLETA, precios con IVA (se desglosa);
--       SIN_DOCUMENTO y OTRO, total sin desglose de IVA.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compras (
    id_compra          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rut_proveedor      VARCHAR(10) NOT NULL REFERENCES proveedores(rut_proveedor),
    tipo_documento     VARCHAR(15) NOT NULL DEFAULT 'BOLETA'
                       CHECK (tipo_documento IN ('FACTURA', 'BOLETA', 'GUIA_DESPACHO',
                                                 'SIN_DOCUMENTO', 'OTRO')),
    folio              VARCHAR(30) NOT NULL,         -- N° Boleta/Factura (texto: admite números largos)
    fecha_emision      DATE NOT NULL,
    dim_id             INT GENERATED ALWAYS AS (
                           (EXTRACT(YEAR FROM fecha_emision) * 10000
                          + EXTRACT(MONTH FROM fecha_emision) * 100
                          + EXTRACT(DAY FROM fecha_emision))::INT) STORED
                       REFERENCES dim_calendario(dim_id),
    fecha_vencimiento  DATE,
    fecha_pago         DATE,                       -- fecha efectiva de pago (PAGADO sin fecha → fecha_emision)
    estado_pago        VARCHAR(10) NOT NULL DEFAULT 'PENDIENTE'
                       CHECK (estado_pago IN ('PAGADO', 'PENDIENTE')),  -- vencido: se calcula
    estado_recepcion   VARCHAR(20) NOT NULL DEFAULT 'COMPLETA'
                       CHECK (estado_recepcion IN ('COMPLETA', 'CON_DIFERENCIAS')),
    medio_pago         VARCHAR(30) REFERENCES medios_pago(nombre) ON UPDATE CASCADE,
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
-- cantidad_facturada: lo que dice el documento (base del monto y del costo).
-- cantidad_recibida: lo que llegó en buen estado (base del stock). Si no se
--   indica, se asume igual a la facturada (trigger). Ej.: facturan 10 kg de
--   tomate y llegan 5 → recibida 5, estado FALTANTE, observación con el detalle.
-- fecha_recepcion: NULL = el día de emisión del documento (lo normal: la
--   factura llega con la mercadería); solo se informa si fue otro día.
CREATE TABLE IF NOT EXISTS compra_detalle (
    id_detalle         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_compra          BIGINT NOT NULL REFERENCES compras(id_compra) ON DELETE CASCADE,
    cod_ingrediente    VARCHAR(20) NOT NULL REFERENCES ingredientes(cod_ingrediente),
    cod_unidad         VARCHAR(10) NOT NULL REFERENCES unidades_medida(cod_unidad),
    cantidad_facturada NUMERIC(12, 3) NOT NULL CHECK (cantidad_facturada > 0),
    cantidad_recibida  NUMERIC(12, 3) NOT NULL CHECK (cantidad_recibida >= 0),
    estado_linea       VARCHAR(10) GENERATED ALWAYS AS (
                           CASE WHEN cantidad_recibida = cantidad_facturada THEN 'OK'
                                WHEN cantidad_recibida < cantidad_facturada THEN 'FALTANTE'
                                ELSE 'SOBRANTE' END) STORED,
    fecha_recepcion    DATE,
    precio_unitario    NUMERIC(12, 2) NOT NULL CHECK (precio_unitario >= 0),
    subtotal           NUMERIC(14, 2) GENERATED ALWAYS AS (cantidad_facturada * precio_unitario) STORED,
    observacion        TEXT,
    id_carga           BIGINT REFERENCES cargas(id_carga),
    UNIQUE (id_compra, cod_ingrediente)
);

CREATE INDEX IF NOT EXISTS idx_compra_detalle_ing ON compra_detalle(cod_ingrediente);

-- ----------------------------------------------------------------------------
-- 11. Gastos operacionales (NO son insumos: no pasan por inventario)
--     tipo_costo FIJO/VARIABLE permite calcular punto de equilibrio en Data Studio.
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
    medio_pago         VARCHAR(30) REFERENCES medios_pago(nombre) ON UPDATE CASCADE,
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

-- Línea de compra: si no se informa la cantidad recibida, llegó lo facturado.
CREATE OR REPLACE FUNCTION fn_defaults_linea_compra() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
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
END $$;

DROP TRIGGER IF EXISTS trg_compra_detalle_fecha_recepcion ON compra_detalle;
DROP TRIGGER IF EXISTS trg_compra_detalle_defaults ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_defaults
    BEFORE INSERT OR UPDATE OF cantidad_recibida, cantidad_facturada ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_defaults_linea_compra();

-- Compra sin documento: folio automático SD-AAAAMMDD-n (n por proveedor y día)
CREATE OR REPLACE FUNCTION fn_folio_sin_documento() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path = public AS $$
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
END $$;

DROP TRIGGER IF EXISTS trg_compras_folio ON compras;
CREATE TRIGGER trg_compras_folio
    BEFORE INSERT OR UPDATE OF tipo_documento, folio ON compras
    FOR EACH ROW EXECUTE FUNCTION fn_folio_sin_documento();

-- La unidad de stock no cambia si el ingrediente ya se usa (stock y costos quedarían mal).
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

-- Estado de recepción y montos de la compra, derivados de sus líneas
CREATE OR REPLACE FUNCTION recalcular_compra(p_id_compra BIGINT) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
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
        RETURN;                                    -- la compra se está borrando
    END IF;
    SELECT COALESCE(SUM(subtotal), 0), COALESCE(BOOL_AND(estado_linea = 'OK'), TRUE)
      INTO v_suma, v_ok
      FROM compra_detalle WHERE id_compra = p_id_compra;

    IF v_tipo IN ('FACTURA', 'GUIA_DESPACHO') THEN          -- precios netos
        v_neto  := ROUND(v_suma);
        v_total := v_neto + ROUND(v_suma * v_iva);
    ELSIF v_tipo = 'BOLETA' THEN                            -- precios con IVA
        v_total := ROUND(v_suma);
        v_neto  := ROUND(v_total / (1 + v_iva));
    ELSE                                                    -- sin desglose
        v_total := ROUND(v_suma);
        v_neto  := v_total;
    END IF;

    UPDATE compras
       SET monto_neto = v_neto, monto_iva = v_total - v_neto, monto_total = v_total,
           estado_recepcion = CASE WHEN v_ok THEN 'COMPLETA' ELSE 'CON_DIFERENCIAS' END
     WHERE id_compra = p_id_compra
       AND (monto_neto, monto_iva, monto_total, estado_recepcion) IS DISTINCT FROM
           (v_neto, v_total - v_neto, v_total, CASE WHEN v_ok THEN 'COMPLETA' ELSE 'CON_DIFERENCIAS' END);
END $$;

CREATE OR REPLACE FUNCTION fn_recalcular_compra() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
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
END $$;

DROP TRIGGER IF EXISTS trg_compra_detalle_recepcion ON compra_detalle;
DROP TRIGGER IF EXISTS trg_compra_detalle_totales ON compra_detalle;
CREATE TRIGGER trg_compra_detalle_totales
    AFTER INSERT OR DELETE OR UPDATE ON compra_detalle
    FOR EACH ROW EXECUTE FUNCTION fn_recalcular_compra();
DROP TRIGGER IF EXISTS trg_compras_totales ON compras;
CREATE TRIGGER trg_compras_totales
    AFTER UPDATE OF tipo_documento ON compras
    FOR EACH ROW EXECUTE FUNCTION fn_recalcular_compra();
DROP FUNCTION IF EXISTS fn_recalcular_recepcion();
DROP FUNCTION IF EXISTS fn_fecha_recepcion();

-- Código de ingrediente automático: ING-0001, ING-0002… (sigue después del
-- mayor código ING-n existente; salta los que ya se usaron a mano)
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

-- Pagado sin fecha de pago → la fecha del documento (argumento: esa columna)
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
        ('conteo_detalle', 'id_conteo,cod_ingrediente'), ('mermas', 'id_merma'),
        ('medios_pago', 'nombre'), ('categorias_ingrediente', 'nombre'),
        ('conversiones_ingrediente', 'cod_ingrediente,cod_unidad')
    ) AS v(tabla, pk) LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_auditoria ON %I', t.tabla);
        EXECUTE format('CREATE TRIGGER trg_auditoria AFTER UPDATE OR DELETE ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION fn_auditoria(%s)',
                       t.tabla,
                       (SELECT string_agg(quote_literal(c), ', ')
                          FROM unnest(string_to_array(t.pk, ',')) AS c));
    END LOOP;
END $$;

-- Importador de plantillas (todo o nada) y reversión de cargas. Corren con los
-- permisos de quien las llama: solo Gerente y Administrador (RLS + puede_cargar).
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

-- Edición de una compra (cabecera + productos) todo o nada.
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

-- Edición puntual de recepción, permitida a TODO usuario activo (incluido
-- Funcionario, que normalmente recibe la mercadería). Gerente y Administrador
-- además pueden editar compras directamente (RLS).
-- Corrige lo recibido de una línea (ej. llegaron 5 kg de 10). Sin
-- p_fecha_recepcion la línea conserva su fecha (NULL = día de emisión).
CREATE OR REPLACE FUNCTION actualizar_recepcion(
    p_id_detalle BIGINT, p_cantidad_recibida NUMERIC,
    p_observacion TEXT DEFAULT NULL, p_fecha_recepcion DATE DEFAULT NULL
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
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
END $$;

REVOKE ALL ON FUNCTION actualizar_recepcion(BIGINT, NUMERIC, TEXT, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION actualizar_recepcion(BIGINT, NUMERIC, TEXT, DATE) TO authenticated;

-- ============================================================================
-- 16. VISTAS (capa semántica para la app y para Data Studio)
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
           convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_facturada, d.cod_unidad) AS cantidad_base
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
-- Las compras entran con lo RECIBIDO, en su fecha de recepción (o de emisión si no se informó).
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
-- SOLO PARA LA APP (cruza cargas y usuarios; no usar en Data Studio).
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
        'conteos_inventario', 'conteo_detalle', 'mermas', 'medios_pago',
        'categorias_ingrediente'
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

-- Envases (CAJA, SACO, MALLA…): también el Administrador. Las medidas físicas
-- (KG, L, UN…) y sus factores siguen siendo solo del Gerente.
DROP POLICY IF EXISTS envases ON unidades_medida;
CREATE POLICY envases ON unidades_medida FOR ALL TO authenticated
    USING ((SELECT puede_cargar()) AND tipo = 'empaque')
    WITH CHECK ((SELECT puede_cargar()) AND tipo = 'empaque' AND factor_a_base = 1);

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
    conteos_inventario, conteo_detalle, mermas, medios_pago, categorias_ingrediente
TO authenticated;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated, service_role;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO authenticated, service_role;
-- Las funciones de login siguen siendo exclusivas del servidor
REVOKE EXECUTE ON FUNCTION correo_por_rut(TEXT) FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION cuenta_por_rut(TEXT) FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION importar_plantilla(TEXT, TEXT, JSONB), revertir_carga(BIGINT) FROM PUBLIC, anon;
REVOKE EXECUTE ON FUNCTION guardar_compra(BIGINT, JSONB, JSONB) FROM PUBLIC, anon;

-- ============================================================================
-- 17c. Revisión 9: ajustes de la app (Dashboard) y ajuste de stock
-- ============================================================================
-- ---------------------------------------------------------------- Ajustes de la app
CREATE TABLE IF NOT EXISTS ajustes_app (
    clave            VARCHAR(40) PRIMARY KEY,
    valor            TEXT,
    descripcion      TEXT,
    actualizado_en   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actualizado_por  UUID REFERENCES usuarios(id) ON DELETE SET NULL,
    -- Solo se aceptan informes de Data Studio (se muestran dentro de la app)
    CONSTRAINT ck_ajuste_looker CHECK (
        clave <> 'LOOKER_URL' OR valor IS NULL
        OR valor ~ '^https://(lookerstudio|datastudio)\.google\.com/embed/reporting/[A-Za-z0-9_-]+(/page/[A-Za-z0-9_-]+)?$')
);

INSERT INTO ajustes_app (clave, valor, descripcion) VALUES
    ('LOOKER_URL', NULL, 'Link para insertar el informe de Data Studio en el Dashboard')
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

-- ============================================================================
-- 17d. Revisión 10: importar desde FUDO (carta y ventas diarias), vincular
--      nombres de FUDO a la carta y revertir cargas de ventas
-- ============================================================================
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

-- ============================================================================
-- 17e. Revisión 11: carga de recetas (plantilla), meta de food cost y
--      porciones disponibles
-- ============================================================================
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

-- ============================================================================
-- 17f. Revisión 12: vistas para Data Studio (esquemas reportes y
--      reportes_calc) y usuario de solo lectura looker_lector.
--      Después de instalar: ALTER ROLE looker_lector PASSWORD '…'; (aparte)
-- ============================================================================
-- Solo contienen vistas y funciones calculadas (no guardan datos): se recrean
-- desde cero en cada ejecución.
DROP SCHEMA IF EXISTS reportes CASCADE;
DROP SCHEMA IF EXISTS reportes_calc CASCADE;
CREATE SCHEMA reportes;
COMMENT ON SCHEMA reportes IS 'Vistas de solo lectura para Data Studio (no expuesto en la API).';
CREATE SCHEMA reportes_calc;
COMMENT ON SCHEMA reportes_calc IS 'Cálculos de los KPI (privado: ni la API ni Data Studio lo ven directamente).';
REVOKE ALL ON SCHEMA reportes, reportes_calc FROM PUBLIC;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'looker_lector') THEN
        CREATE ROLE looker_lector LOGIN NOINHERIT;   -- la clave se asigna aparte (ALTER ROLE … PASSWORD)
    END IF;
END $$;
ALTER ROLE looker_lector SET default_transaction_read_only = on;
ALTER ROLE looker_lector SET statement_timeout = '60s';
ALTER ROLE looker_lector SET search_path = reportes;

-- ----------------------------------------------------------------------------
-- Base: ventas válidas (no canceladas ni anuladas) con su calendario
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.ventas_validas AS
SELECT v.*, c.anio_mes, c.anio, c.mes_num, c.mes, c.dia_semana, c.dia_semana_num, c.semana_iso
FROM public.ventas v
JOIN public.dim_calendario c ON c.dim_id = v.dim_id
WHERE v.estado NOT ILIKE 'cancel%' AND v.estado NOT ILIKE 'anul%';

-- Ítems vendidos (productos y modificadores) de ventas válidas, sin líneas canceladas
CREATE OR REPLACE VIEW reportes_calc.items_vendidos AS
SELECT d.*
FROM public.v_ventas_detalle d
WHERE NOT d.cancelada AND d.estado_venta NOT ILIKE 'cancel%' AND d.estado_venta NOT ILIKE 'anul%';

-- ----------------------------------------------------------------------------
-- KPI 1 · Food cost y KPI 2 · Margen bruto (por día)
--   food cost % = costo_teorico / ventas_netas_costeadas  (en Data Studio: SUM/SUM)
--   ventas_netas_costeadas = ventas netas de los productos cuyo costo se conoce
--   (si un plato aún no tiene receta o un ingrediente no tiene compras, no se
--    mezcla en el %: así el indicador no se ve artificialmente bajo).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ventas_diarias AS
WITH iva AS (SELECT valor FROM public.parametros WHERE clave = 'IVA'),
meta AS (SELECT valor FROM public.parametros WHERE clave = 'META_FOOD_COST'),
tickets AS (
    SELECT fecha, COUNT(*) AS tickets, SUM(total) AS ventas_brutas, SUM(COALESCE(personas, 0)) AS personas
    FROM reportes_calc.ventas_validas GROUP BY fecha
),
items AS (
    SELECT fecha,
           SUM(costo_teorico) FILTER (WHERE costo_teorico IS NOT NULL) AS costo_teorico,
           SUM(monto_neto) FILTER (WHERE origen_item = 'PRODUCTO' AND costo_teorico IS NOT NULL
                                     AND tipo_producto IN ('PLATO', 'REVENTA')) AS ventas_netas_costeadas,
           SUM(monto_neto) FILTER (WHERE origen_item = 'PRODUCTO') AS ventas_netas_productos,
           SUM(monto_bruto) FILTER (WHERE origen_item = 'PRODUCTO' AND NOT vinculado) AS ventas_sin_vincular
    FROM reportes_calc.items_vendidos GROUP BY fecha
),
desc_ AS (
    SELECT v.fecha, SUM(d.valor) AS descuentos
    FROM public.venta_descuentos d JOIN reportes_calc.ventas_validas v ON v.id_venta = d.id_venta
    WHERE NOT d.cancelado GROUP BY v.fecha
)
SELECT t.fecha, c.anio_mes, c.anio, c.mes, c.dia_semana, c.dia_semana_num,
       t.tickets, t.personas,
       t.ventas_brutas,
       ROUND(t.ventas_brutas / (1 + iva.valor), 0) AS ventas_netas,
       ROUND(t.ventas_brutas - t.ventas_brutas / (1 + iva.valor), 0) AS iva,
       COALESCE(de.descuentos, 0) AS descuentos,
       ROUND(COALESCE(i.costo_teorico, 0), 0) AS costo_teorico,
       ROUND(COALESCE(i.ventas_netas_costeadas, 0), 0) AS ventas_netas_costeadas,
       ROUND(t.ventas_brutas / (1 + iva.valor) - COALESCE(i.costo_teorico, 0), 0) AS margen_bruto,
       ROUND(100 * i.costo_teorico / NULLIF(i.ventas_netas_costeadas, 0), 1) AS food_cost_pct,
       meta.valor AS meta_food_cost_pct,
       ROUND(100 * COALESCE(i.ventas_netas_costeadas, 0) / NULLIF(i.ventas_netas_productos, 0), 1) AS cobertura_costeo_pct,
       COALESCE(i.ventas_sin_vincular, 0) AS ventas_sin_vincular
FROM tickets t
JOIN public.dim_calendario c ON c.fecha = t.fecha
CROSS JOIN iva CROSS JOIN meta
LEFT JOIN items i ON i.fecha = t.fecha
LEFT JOIN desc_ de ON de.fecha = t.fecha;

-- KPI 2 · Margen bruto en cascada (formato largo para el gráfico de cascada)
CREATE OR REPLACE VIEW reportes_calc.kpi_margen_cascada AS
SELECT anio_mes, 1 AS orden, 'Ventas (con IVA)'::TEXT AS concepto, SUM(ventas_brutas) AS monto
FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes
UNION ALL
SELECT anio_mes, 2, 'IVA', -SUM(iva) FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes
UNION ALL
SELECT anio_mes, 3, 'Costo de ingredientes', -SUM(costo_teorico) FROM reportes_calc.kpi_ventas_diarias GROUP BY anio_mes;

-- ----------------------------------------------------------------------------
-- KPI 3 · Ingeniería de menú (por mes y producto) – método Kasavana y Smith
--   popular   = participación en unidades ≥ 70 % de (1 / n° de productos)
--   rentable  = margen unitario ≥ margen unitario promedio ponderado del mes
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ingenieria_menu AS
WITH base AS (
    SELECT c.anio_mes, i.cod_producto, i.producto_carta AS producto, i.categoria_carta AS categoria,
           SUM(i.cantidad) AS unidades, SUM(i.monto_neto) AS ventas_netas, SUM(i.costo_teorico) AS costo_teorico
    FROM reportes_calc.items_vendidos i
    JOIN public.dim_calendario c ON c.dim_id = i.dim_id
    WHERE i.origen_item = 'PRODUCTO' AND i.tipo_producto IN ('PLATO', 'REVENTA')
    GROUP BY c.anio_mes, i.cod_producto, i.producto_carta, i.categoria_carta
    HAVING BOOL_AND(i.costo_teorico IS NOT NULL) AND SUM(i.cantidad) > 0
),
mes AS (
    SELECT anio_mes, COUNT(*) AS n, SUM(unidades) AS unidades,
           (SUM(ventas_netas) - SUM(costo_teorico)) / NULLIF(SUM(unidades), 0) AS margen_unitario_promedio
    FROM base GROUP BY anio_mes
)
SELECT b.anio_mes, b.cod_producto, b.producto, b.categoria, b.unidades,
       ROUND(b.ventas_netas, 0) AS ventas_netas, ROUND(b.costo_teorico, 0) AS costo_teorico,
       ROUND(b.ventas_netas - b.costo_teorico, 0) AS margen_total,
       ROUND((b.ventas_netas - b.costo_teorico) / b.unidades, 0) AS margen_unitario,
       ROUND(100 * b.unidades / m.unidades, 1) AS participacion_pct,
       ROUND(m.margen_unitario_promedio, 0) AS margen_unitario_promedio,
       ROUND(100 * 0.7 / m.n, 1) AS umbral_popularidad_pct,
       CASE WHEN b.unidades / m.unidades >= 0.7 / m.n THEN
                 CASE WHEN (b.ventas_netas - b.costo_teorico) / b.unidades >= m.margen_unitario_promedio
                      THEN 'Estrella' ELSE 'Caballo de batalla' END
            ELSE CASE WHEN (b.ventas_netas - b.costo_teorico) / b.unidades >= m.margen_unitario_promedio
                      THEN 'Incógnita' ELSE 'Perro' END
       END AS clasificacion
FROM base b JOIN mes m ON m.anio_mes = b.anio_mes;

-- ----------------------------------------------------------------------------
-- KPI 4 · Ventas por día de la semana × hora (hora de apertura de la cuenta)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_ventas_dia_hora AS
SELECT fecha, anio_mes, dia_semana, dia_semana_num,
       EXTRACT(HOUR FROM fecha_hora_creacion)::INT AS hora,
       COUNT(*) AS tickets, SUM(total) AS ventas_brutas, SUM(COALESCE(personas, 0)) AS personas
FROM reportes_calc.ventas_validas
GROUP BY fecha, anio_mes, dia_semana, dia_semana_num, EXTRACT(HOUR FROM fecha_hora_creacion);

-- ----------------------------------------------------------------------------
-- KPI 5 · Variación de precios de ingredientes (costo unitario real por mes,
--         en la unidad del ingrediente; facturas neto, boletas con IVA)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_precios_ingredientes AS
WITH lineas AS (
    SELECT c.fecha_emision, d.cod_ingrediente, d.subtotal,
           public.convertir_a_unidad_ingrediente(d.cod_ingrediente, d.cantidad_facturada, d.cod_unidad) AS cantidad
    FROM public.compra_detalle d JOIN public.compras c ON c.id_compra = d.id_compra
),
mes AS (
    SELECT to_char(fecha_emision, 'YYYY-MM') AS anio_mes, cod_ingrediente,
           SUM(subtotal) / NULLIF(SUM(cantidad), 0) AS costo_unitario, SUM(cantidad) AS cantidad_comprada,
           SUM(subtotal) AS monto
    FROM lineas WHERE cantidad IS NOT NULL AND cantidad > 0
    GROUP BY 1, 2
),
serie AS (
    SELECT m.*, LAG(costo_unitario) OVER w AS costo_mes_anterior,
           FIRST_VALUE(costo_unitario) OVER w AS costo_primer_mes
    FROM mes m WINDOW w AS (PARTITION BY cod_ingrediente ORDER BY anio_mes)
)
SELECT s.anio_mes, s.cod_ingrediente, i.nombre AS ingrediente, i.categoria, i.cod_unidad AS unidad,
       ROUND(s.costo_unitario, 2) AS costo_unitario, ROUND(s.cantidad_comprada, 3) AS cantidad_comprada,
       ROUND(s.monto, 0) AS monto_comprado,
       ROUND(s.costo_mes_anterior, 2) AS costo_mes_anterior,
       ROUND(100 * (s.costo_unitario / NULLIF(s.costo_mes_anterior, 0) - 1), 1) AS variacion_mes_anterior_pct,
       ROUND(100 * (s.costo_unitario / NULLIF(s.costo_primer_mes, 0) - 1), 1) AS variacion_desde_inicio_pct
FROM serie s JOIN public.ingredientes i ON i.cod_ingrediente = s.cod_ingrediente;

-- ----------------------------------------------------------------------------
-- KPI 6 · Diferencias de inventario en $ (conteo/ajuste vs lo que decía el sistema)
--   valor_faltante > 0 = se perdió más de lo que explican las ventas (mermas,
--   porciones más grandes, robos, recetas que no reflejan la realidad).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_diferencias_inventario AS
SELECT d.fecha, to_char(d.fecha, 'YYYY-MM') AS anio_mes, d.cod_ingrediente, d.nombre AS ingrediente,
       i.categoria, d.cod_unidad AS unidad,
       ROUND(d.cantidad_teorica, 3) AS cantidad_teorica, ROUND(d.cantidad_contada, 3) AS cantidad_contada,
       ROUND(d.diferencia, 3) AS diferencia,
       ROUND(cc.costo_unitario_ultimo, 2) AS costo_unitario,
       ROUND(d.diferencia * cc.costo_unitario_ultimo, 0) AS valor_diferencia,
       ROUND(GREATEST(-d.diferencia, 0) * cc.costo_unitario_ultimo, 0) AS valor_faltante,
       CASE WHEN d.diferencia < 0 THEN 'Faltante' WHEN d.diferencia > 0 THEN 'Sobrante' ELSE 'Cuadra' END AS resultado
FROM public.v_diferencias_conteo d
JOIN public.ingredientes i ON i.cod_ingrediente = d.cod_ingrediente
LEFT JOIN public.v_costo_compra cc ON cc.cod_ingrediente = d.cod_ingrediente;

-- ----------------------------------------------------------------------------
-- KPI 7 · Compras por proveedor (costo real: facturas neto, boletas con IVA)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_compras_proveedor AS
SELECT c.fecha_emision AS fecha, to_char(c.fecha_emision, 'YYYY-MM') AS anio_mes,
       c.rut_proveedor, p.nombre AS proveedor, c.tipo_documento, c.folio,
       ROUND(SUM(d.subtotal), 0) AS costo_compra, c.monto_total, c.estado_pago
FROM public.compras c
JOIN public.proveedores p ON p.rut_proveedor = c.rut_proveedor
LEFT JOIN public.compra_detalle d ON d.id_compra = c.id_compra
GROUP BY c.id_compra, c.fecha_emision, c.rut_proveedor, p.nombre, c.tipo_documento, c.folio, c.monto_total, c.estado_pago;

-- ----------------------------------------------------------------------------
-- KPI 8 · Canal de venta → medio de pago (para el diagrama de flujo / Sankey)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW reportes_calc.kpi_canal_pago AS
SELECT v.fecha, v.anio_mes,
       COALESCE(v.tipo_venta, 'Sin tipo') || CASE WHEN v.origen IS NOT NULL THEN ' · ' || v.origen ELSE '' END AS canal,
       p.medio_pago, COUNT(*) AS pagos, SUM(p.monto) AS monto
FROM public.venta_pagos p
JOIN reportes_calc.ventas_validas v ON v.id_venta = p.id_venta
WHERE NOT p.cancelado
GROUP BY v.fecha, v.anio_mes, v.tipo_venta, v.origen, p.medio_pago;

-- ----------------------------------------------------------------------------
-- Lo que ve Data Studio: una vista por KPI en `reportes`. Cada una lee una función
-- SECURITY DEFINER (corre con permisos del dueño, como el SQL Editor) que solo
-- devuelve ese KPI. Así Data Studio no necesita (ni tiene) acceso a las tablas.
-- ----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ventas_diarias() RETURNS SETOF reportes_calc.kpi_ventas_diarias
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ventas_diarias $$;
CREATE VIEW reportes.kpi_ventas_diarias AS SELECT * FROM reportes_calc.leer_kpi_ventas_diarias();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_margen_cascada() RETURNS SETOF reportes_calc.kpi_margen_cascada
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_margen_cascada $$;
CREATE VIEW reportes.kpi_margen_cascada AS SELECT * FROM reportes_calc.leer_kpi_margen_cascada();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ingenieria_menu() RETURNS SETOF reportes_calc.kpi_ingenieria_menu
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ingenieria_menu $$;
CREATE VIEW reportes.kpi_ingenieria_menu AS SELECT * FROM reportes_calc.leer_kpi_ingenieria_menu();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_ventas_dia_hora() RETURNS SETOF reportes_calc.kpi_ventas_dia_hora
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_ventas_dia_hora $$;
CREATE VIEW reportes.kpi_ventas_dia_hora AS SELECT * FROM reportes_calc.leer_kpi_ventas_dia_hora();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_precios_ingredientes() RETURNS SETOF reportes_calc.kpi_precios_ingredientes
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_precios_ingredientes $$;
CREATE VIEW reportes.kpi_precios_ingredientes AS SELECT * FROM reportes_calc.leer_kpi_precios_ingredientes();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_diferencias_inventario() RETURNS SETOF reportes_calc.kpi_diferencias_inventario
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_diferencias_inventario $$;
CREATE VIEW reportes.kpi_diferencias_inventario AS SELECT * FROM reportes_calc.leer_kpi_diferencias_inventario();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_compras_proveedor() RETURNS SETOF reportes_calc.kpi_compras_proveedor
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_compras_proveedor $$;
CREATE VIEW reportes.kpi_compras_proveedor AS SELECT * FROM reportes_calc.leer_kpi_compras_proveedor();

CREATE OR REPLACE FUNCTION reportes_calc.leer_kpi_canal_pago() RETURNS SETOF reportes_calc.kpi_canal_pago
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT * FROM reportes_calc.kpi_canal_pago $$;
CREATE VIEW reportes.kpi_canal_pago AS SELECT * FROM reportes_calc.leer_kpi_canal_pago();

-- ----------------------------------------------------------------------------
-- Permisos: looker_lector solo puede leer las vistas kpi_* de `reportes`
-- ----------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA reportes_calc FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA reportes_calc FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA reportes FROM PUBLIC;
GRANT USAGE ON SCHEMA reportes TO looker_lector;
GRANT SELECT ON ALL TABLES IN SCHEMA reportes TO looker_lector;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA reportes_calc TO looker_lector;

COMMIT;

-- ============================================================================
-- 18. DESPUÉS DE INSTALAR (aparte, una sola vez): clave del usuario de Data Studio
--   El usuario looker_lector y sus permisos se crean en la sección 17f: solo
--   puede leer las vistas kpi_* del esquema `reportes`. Falta ponerle clave:
--     ALTER ROLE looker_lector PASSWORD 'escribe-aqui-una-clave-larga';
--   Conexión: ver "Documentos de proyecto/Guia Data Studio.md".
-- ============================================================================
-- FIN DEL SCRIPT
-- ============================================================================
