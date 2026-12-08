│
◇  Downloading snippet...
-- ============================================================
-- SCRIPT DE CREACIÓN DE BASE DE DATOS PARA SUPABASE (PostgreSQL)
-- PROYECTO: Con Sabor Peruano
-- ============================================================

-- 1. Dimensión Calendario
CREATE TABLE dim_calendario (
    dim_id INT PRIMARY KEY,
    fecha DATE NOT NULL,
    dia_semana VARCHAR(15) NOT NULL,
    semana INT NOT NULL,
    mes VARCHAR(15) NOT NULL,
    trimestre INT NOT NULL,
    anio INT NOT NULL,
    es_fin_de_semana BOOLEAN NOT NULL
);

-- 2. Maestro de Proveedores
CREATE TABLE proveedores (
    rut_proveedor VARCHAR(20) PRIMARY KEY,
    nombre VARCHAR(100) NOT NULL,
    telefono VARCHAR(20),
    direccion VARCHAR(150),
    email VARCHAR(100),
    activo SMALLINT DEFAULT 1 CHECK (activo IN (0, 1))
);

-- 3. Catálogo de Ingredientes y Bodega
CREATE TABLE ingredientes (
    cod_ingrediente VARCHAR(20) PRIMARY KEY,
    nombre_ingrediente VARCHAR(100) NOT NULL,
    stock_actual NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    unidad VARCHAR(20) NOT NULL,
    stock_minimo NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    activo SMALLINT DEFAULT 1 CHECK (activo IN (0, 1)),
    preparado SMALLINT NOT NULL DEFAULT 0 CHECK (preparado IN (0, 1))
);

-- 4. Escandallo / Recetas
CREATE TABLE receta (
    id_receta BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cod_receta VARCHAR(20) NOT NULL,
    nombre_receta VARCHAR(100) NOT NULL,
    cod_ingrediente VARCHAR(20) NOT NULL,
    cantidad NUMERIC(10, 2) NOT NULL,
    unidad VARCHAR(20) NOT NULL,
    CONSTRAINT fk_receta_ingrediente FOREIGN KEY (cod_ingrediente) 
        REFERENCES ingredientes (cod_ingrediente) ON DELETE RESTRICT
);

-- Indexar cod_receta para acelerar búsquedas en cascada al vender
CREATE INDEX idx_receta_cod_receta ON receta(cod_receta);

-- 5. Cabecera de Compras (Boleta)
CREATE TABLE boleta (
    num_boleta VARCHAR(50) PRIMARY KEY,
    rut_proveedor VARCHAR(20) NOT NULL,
    dim_id INT NOT NULL,
    fecha_emision DATE NOT NULL,
    fecha_pago DATE,
    estado_pago VARCHAR(20) NOT NULL CHECK (estado_pago IN ('PAGADO', 'NO_PAGADO', 'PENDIENTE')),
    estado_recepcion VARCHAR(25) NOT NULL CHECK (estado_recepcion IN ('RECIBIDO', 'PARCIALMENTE_RECIBIDO', 'NO_RECIBIDO')),
    total NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    medio_pago VARCHAR(30),
    CONSTRAINT fk_boleta_proveedor FOREIGN KEY (rut_proveedor) 
        REFERENCES proveedores (rut_proveedor) ON DELETE RESTRICT,
    CONSTRAINT fk_boleta_calendario FOREIGN KEY (dim_id) 
        REFERENCES dim_calendario (dim_id) ON DELETE RESTRICT
);

-- 6. Detalle de Compras
CREATE TABLE detalle_boleta (
    id_detalle BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    num_boleta VARCHAR(50) NOT NULL,
    cod_ingrediente VARCHAR(20) NOT NULL,
    cantidad_pedida NUMERIC(10, 2) NOT NULL,
    cantidad_recibida NUMERIC(10, 2) NOT NULL,
    precio_unitario NUMERIC(12, 2) NOT NULL,
    subtotal NUMERIC(12, 2) NOT NULL,
    observacion TEXT,
    CONSTRAINT fk_detalle_boleta FOREIGN KEY (num_boleta) 
        REFERENCES boleta (num_boleta) ON DELETE CASCADE,
    CONSTRAINT fk_detalle_ingrediente FOREIGN KEY (cod_ingrediente) 
        REFERENCES ingredientes (cod_ingrediente) ON DELETE RESTRICT
);

-- 7. Histórico Transaccional de Ventas
CREATE TABLE ventas (
    v_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dim_id INT NOT NULL,
    tipo_venta VARCHAR(10) NOT NULL CHECK (tipo_venta IN ('PLATO', 'PRODUCTO')),
    cod_receta VARCHAR(20),
    cod_ingrediente VARCHAR(20),
    cantidad INT NOT NULL,
    monto_venta NUMERIC(12, 2) NOT NULL,
    medio_pago VARCHAR(30),
    origen VARCHAR(30),
    CONSTRAINT fk_ventas_calendario FOREIGN KEY (dim_id) 
        REFERENCES dim_calendario (dim_id) ON DELETE RESTRICT,
    CONSTRAINT fk_ventas_ingrediente FOREIGN KEY (cod_ingrediente) 
        REFERENCES ingredientes (cod_ingrediente) ON DELETE RESTRICT
);
