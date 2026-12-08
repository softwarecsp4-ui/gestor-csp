# HANDOFF — Gestor CSP (Con Sabor Peruano)

## Estado actual del proyecto
App Streamlit + Supabase de control gerencial (NO es POS ni toma de pedidos; eso lo hace FUDO). Objetivo: KPIs, inventario, compras, reportes estratégicos para gerencia.

## Archivos clave en la carpeta
- app.py (código actual, hecho por IA, no se parece al mockup de Figma)
- views/reportes.py (consolidado - exportación Excel + vista detallada)
- src/{data.py, kpis.py, ui.py, export.py, importer.py, ids.py, auth.py}
- assets/style.css, logo.png
- data/demo/
- Documentos de proyecto/ (SQL, Excel, PDFs, Mockup Figma)

## Modelo de BD propuesto (Supabase / PostgreSQL)
usuarios(rut PK, nombre, correo, password_hash, rol, activo, tema, orden_paginas)
roles_permisos(rol, modulo, puede_ver, puede_editar, puede_eliminar)
dim_calendario(dim_id, fecha, dia_semana, semana, mes, trimestre, anio, es_fin_de_semana)
unidades_medida(cod_unidad PK, nombre, tipo)
proveedores(rut_proveedor PK, nombre, telefono, direccion, email, disponible)
ingredientes(cod_ingrediente PK, nombre_ingrediente, stock_actual, cod_unidad FK, stock_minimo, disponible, preparable)
recetas(cod_receta PK, nombre_receta, rendimiento_porciones, cod_unidad_rendimiento)
detalle_receta(id_detalle, cod_receta FK, cod_ingrediente FK, cantidad, cod_unidad FK)
boletas(num_boleta PK, rut_proveedor FK, dim_id FK, fecha_emision, fecha_pago, estado_pago, estado_recepcion, total, medio_pago, observacion_general)
detalle_boleta(id_detalle, num_boleta FK, cod_ingrediente FK, cantidad_pedida, cantidad_recibida, precio_unitario, subtotal, observacion_detalle)
ventas(cod_venta PK auto VEN-001, dim_id FK, rut_usuario FK, fecha, tipo_venta, medio_pago, origen, total, estado)
detalle_venta(id_detalle, cod_venta FK, tipo_item, cod_receta FK o cod_ingrediente FK, cantidad, monto_linea)

## Reglas de negocio
- ROLES: Gerente (todo), Administrador (casi todo), Funcionario (solo lo que el Gerente le asigne; por defecto no ve dashboard).
- AUTH: RUT + contraseña. Registro con RUT, correo, contraseña, rol.
- IDS auto-generados: VEN-001, VEN-002... para ventas; COM-001 para compras.
- DESCUENTO STOCK: si venta es PLATO/preparable (ej. jugo, lomo saltado) → busca receta y descuenta cada ingrediente de detalle_receta. Si venta es PRODUCTO/no preparable (ej. Coca-Cola botella) → descuenta directo del stock_actual del ingrediente.
- JUGOS son preparables (tienen receta: fruta, azúcar, agua).

## Pantallas (según mockup)
Login, Registrarse, Dashboard, Ventas, Compras, Detalle Boleta, Inventario, Reportes, Usuarios, Configuración.

## KPIS INNOVADORES IMPLEMENTADOS

### KPIs en tarjetas (dashboard principal)
- Food Cost: % costo/ingresos ≤ 35% (verde/amarillo/rojo)
- Cobertura de stock: días de cobertura ≥ 7 días
- Ventas del período: monto CLP
- Compras pendientes: monto no pagado
- Ingredientes con stock bajo: cantidad

### Gráficos innovadores
1. **Embudo (Funnel)**: Ingreso → Costo → Margen
2. **Pareto (Barra)**: 20% ingredientes = 80% consumo teórico
3. **Waterfall**: Estado actual de stock (crítico/margo/bajo/adequado)
4. **Treemap**: Rubros de ingresos (BEBIDAS, ENTRANTE, PLATO PRINCIPAL, POSTRE, PLATO)
5. **Heatmap**: Ventas por hora del día
6. **Anillo (Donut)**: Compras por proveedor
7. **Barras divergentes**: Pedido vs recibido
8. **Barras horizontales**: Top 10 por margen

## Plan de ejecución por partes
Parte 1: Estructura de carpetas y app.py base (navegación por sidebar).
Parte 2: SQL unificado y corregido para Supabase.
Parte 3: Autenticación (login, registro, roles, permisos por módulo).
Parte 4: Importación de Excel de entrada (una hoja por módulo, validaciones).
Parte 5: Dashboard y KPIs (PRIORITARIO — entrega próxima semana).
Parte 6: Módulos operativos (ventas, compras, inventario, detalle boleta). ✅ COMPLETADO
Parte 7: Reportes y exportación Excel (Planilla_Salida). ✅ COMPLETADO
Parte 8: Usuarios y configuración (tema claro/oscuro, orden de páginas). 🔄 EN PROCESO

## Protocolo cuando se acaben los tokens
1. Haz `/new` en el chat.
2. Pega este contenido de HANDOFF.md al nuevo agente.
3. Dile: "¿En qué parte estamos? Continúa desde ahí."
4. El agente retoma sin perder contexto.

## Pendientes de decisión
- ¿Se conecta Data Studio/Looker Studio a Supabase? (por ahora NO, solo Streamlit).
- ¿Se ajustan las columnas de Planilla_Entrada.xlsx a una hoja por módulo?

## Contacto
Usuario disponible para aclarar dudas sobre el mockup de Figma o el modelo de BD.

## Historico de cambios recientes
- Parte 7 COMPLETADA: views/reportes.py con vista de 7 tabs (Resumen, Ventas, Recetas, Inventario, Compras, Proveedores, Exportar Excel)
- KPIs INNOVADORES agregados en src/kpis.py y views/dashboard.py
- data/demo/proveedores.csv creado
- views/reports.py ELIMINADO (duplicado)

## Parte 8 COMPLETADA: Usuarios y Configuración

### Cambios implementados

#### src/auth.py
- `get_current_user()` ahora retorna valores por defecto para 'tema' y 'orden_paginas'
- Modo demo: incluye tema='claro' y orden_paginas=None en sesión
- Modo Supabase: consulta y guarda tema y orden_paginas de la base de datos

#### views/usuarios.py (REESCRITO)
- Vista de lista de usuarios con filtro por rol
- Modal de edición inline para cambiar nombre, correo, rol, tema
- Solo accesible para Gerentes
- Actualización en tiempo real (Supabase o modo demo)

#### views/configuracion.py (REESCRITO)
- Toggle de tema claro/oscuro con vista previa CSS
- Personalización de orden de páginas con multi-select
- Botón "Restaurar orden por defecto"
- Estado de la cuenta (RUT, nombre, correo, rol)
- Función `aplicar_tema()` para uso global

#### app.py
- Aplicado tema oscuro dinámicamente según usuario
- Orden personalizado de páginas en sidebar
- CSS oscuro integrado directamente

### Nuevas funciones en src/kpis.py
- `df_pareto_ingredientes()` - Top ingredientes que consumen 80% del stock
- `df_waterfall_stock()` - Estado de stock por niveles (crítico/margo/bajo/adequado)
- `df_ingresos_por_origen()` - Distribución por origen (Sala, Terraza, Delivery)
- `df_rubros_ingresos()` - Ingresos por categoría (BEBIDAS, ENTRANTE, etc.)