-- Elaborado: salsa huancaína (rinde 1000 g) usada en un plato
INSERT INTO ingredientes (cod_ingrediente,nombre,nombre_normalizado,cod_unidad) VALUES
 ('ING-150','Queso fresco','queso fresco','G'),('ING-151','Ají amarillo','aji amarillo','G');
INSERT INTO recetas (cod_receta,nombre,rendimiento_porciones) VALUES ('REC-100','Salsa huancaína (base)',1000),('REC-020','Fetuccini huancaína y lomo',1);
INSERT INTO ingredientes (cod_ingrediente,nombre,nombre_normalizado,cod_unidad,es_elaborado,cod_receta) VALUES
 ('ING-300','Salsa huancaína','salsa huancaina','G',TRUE,'REC-100');
INSERT INTO detalle_receta (cod_receta,cod_ingrediente,cantidad,cod_unidad) VALUES
 ('REC-100','ING-150',600,'G'),('REC-100','ING-151',0.4,'KG'),
 ('REC-020','ING-300',150,'G'),('REC-020','ING-102',150,'G');
INSERT INTO carta_productos (cod_producto,nombre,tipo,cod_receta,precio_venta) VALUES ('PRD-002','Fetuccini huancaína y lomo','PLATO','REC-020',15900);
INSERT INTO producto_alias (nombre_normalizado,nombre_fudo,cod_producto) VALUES ('fetuccini con huancaina y lomo','Fetuccini con Huancaína y Lomo','PRD-002');
INSERT INTO compras (rut_proveedor,tipo_documento,folio,fecha_emision,monto_total) VALUES ('98765432-1','FACTURA','77','2026-11-28',16000);
INSERT INTO compra_detalle (id_compra,cod_ingrediente,cod_unidad,cantidad_pedida,cantidad_recibida,precio_unitario) VALUES
 (3,'ING-150','KG',2,2,6000),(3,'ING-151','KG',1,1,4000);
-- Recepción tardía: factura emitida el 25 (antes del conteo del 27), recibida el 29
INSERT INTO compras (rut_proveedor,tipo_documento,folio,fecha_emision,monto_total) VALUES ('76123456-8','FACTURA','2002','2026-11-25',60000);
INSERT INTO compra_detalle (id_compra,cod_ingrediente,cod_unidad,cantidad_pedida,precio_unitario) VALUES (4,'ING-102','KG',5,12000);
UPDATE compra_detalle SET cantidad_recibida=5, fecha_recepcion='2026-11-29' WHERE id_compra=4;
-- Recepción informada después sin fecha → hoy()
UPDATE compra_detalle SET cantidad_recibida=4 WHERE id_compra=2 AND cod_ingrediente='ING-120';
