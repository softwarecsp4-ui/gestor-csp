INSERT INTO auth.users (id,email) VALUES
 ('00000000-0000-0000-0000-00000000000a','gerente@test.cl'),
 ('00000000-0000-0000-0000-00000000000b','admin@test.cl'),
 ('00000000-0000-0000-0000-00000000000c','func@test.cl');
INSERT INTO usuarios (id,rut,nombre,correo,rol) VALUES
 ('00000000-0000-0000-0000-00000000000a','12345678-5','Gerente','gerente@test.cl','Gerente'),
 ('00000000-0000-0000-0000-00000000000b','11111111-1','Admin','admin@test.cl','Administrador'),
 ('00000000-0000-0000-0000-00000000000c','22222222-2','Func','func@test.cl','Funcionario');
INSERT INTO proveedores (rut_proveedor,nombre) VALUES ('76123456-8','Carnes del Sur'),('98765432-1','Frutas Lo Valledor');
INSERT INTO ingredientes (cod_ingrediente,nombre,nombre_normalizado,cod_unidad,stock_minimo) VALUES
 ('ING-102','Lomo Liso','lomo liso','G',5000),
 ('ING-110','Cebolla morada','cebolla morada','G',2000),
 ('ING-120','Maracuyá pulpa','maracuya pulpa','ML',1000),
 ('ING-130','Huevo','huevo','UN',30),
 ('ING-200','Coca Cola 591ml','coca cola 591ml','UN',24),
 ('ING-140','Sal','sal','G',500);
INSERT INTO conversiones_ingrediente VALUES ('ING-130','BAND',30), ('ING-140','CDA',18);
INSERT INTO recetas (cod_receta,nombre,rendimiento_porciones) VALUES ('REC-002','Lomo saltado',1),('REC-010','Jugo maracuyá',4);
INSERT INTO detalle_receta (cod_receta,cod_ingrediente,cantidad,cod_unidad) VALUES
 ('REC-002','ING-102',200,'G'),('REC-002','ING-110',0.1,'KG'),('REC-002','ING-140',1,'CDA'),
 ('REC-010','ING-120',1,'L');
INSERT INTO carta_productos (cod_producto,nombre,categoria,tipo,cod_receta,cod_ingrediente,precio_venta) VALUES
 ('PRD-001','Lomo Saltado','Carnes','PLATO','REC-002',NULL,14900),
 ('PRD-050','Jugo Maracuyá','Bebidas','PLATO','REC-010',NULL,0),
 ('PRD-051','Jugos (base)','Bebidas','SIN_COSTEO',NULL,NULL,3500),
 ('PRD-060','Coca Cola 591ml','Bebidas','REVENTA',NULL,'ING-200',3000);
INSERT INTO producto_alias (nombre_normalizado,nombre_fudo,cod_producto) VALUES
 ('lomo saltado','Lomo Saltado','PRD-001'),('jugos','Jugos','PRD-051'),
 ('jugo maracuya','Jugo Maracuyá','PRD-050'),('coca cola 591ml','Coca Cola 591ml','PRD-060');
-- compra: lomo en KG, cebolla en KG, huevo por bandeja, sal en KG, maracuyá en L, coca por UN
INSERT INTO compras (rut_proveedor,tipo_documento,folio,fecha_emision,fecha_vencimiento,monto_total) VALUES
 ('76123456-8','FACTURA','1001','2026-11-28','2026-12-03',200000),
 ('98765432-1','BOLETA','55','2026-11-28','2026-12-20',50000);
INSERT INTO compra_detalle (id_compra,cod_ingrediente,cod_unidad,cantidad_pedida,cantidad_recibida,precio_unitario) VALUES
 (1,'ING-102','KG',10,10,12000),(1,'ING-140','KG',1,1,800),(1,'ING-130','BAND',2,1,6000),
 (2,'ING-110','KG',5,5,1200),(2,'ING-120','L',4,NULL,5000),(2,'ING-200','UN',24,24,900);
INSERT INTO conteos_inventario (fecha) VALUES ('2026-11-27');
INSERT INTO conteo_detalle VALUES (1,'ING-102',2000),(1,'ING-110',1000),(1,'ING-130',10),(1,'ING-200',6),(1,'ING-140',300),(1,'ING-120',0);
INSERT INTO mermas (fecha,cod_ingrediente,cantidad,cod_unidad,motivo) VALUES ('2026-11-30','ING-110',0.5,'KG','DETERIORO');
INSERT INTO gastos_operacionales (cod_categoria,periodo,fecha_documento,monto_total,fecha_vencimiento) VALUES ('ARRIENDO','2026-11-01','2026-11-01',900000,'2026-11-05');
