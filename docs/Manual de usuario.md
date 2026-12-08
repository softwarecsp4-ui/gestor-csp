# Manual de usuario · Gestor CSP

**Con Sabor Peruano · Sistema de gestión del restaurante**

> **Cómo usar este manual:** cada capítulo explica **una tarea**, paso a paso. Si algo no resulta,
> revise el capítulo **12. Problemas frecuentes**. Las palabras en **negrita** corresponden a botones,
> páginas o pestañas tal como aparecen en pantalla.

---

## 1. ¿Qué es Gestor CSP?

Gestor CSP reúne en un solo lugar la información del restaurante: compras, proveedores, inventario,
recetas y ventas. Con esos datos calcula cuánto cuesta cada plato, cuánto stock queda y qué
indicadores tiene el negocio.

- **No reemplaza a FUDO.** Las ventas se siguen registrando en la caja de FUDO; Gestor CSP las
  importa desde el Excel que exporta FUDO.
- **Los datos entran por planillas Excel.** Compras, ingredientes y proveedores se cargan con una
  planilla, que puede llenarse en Excel o dentro de la misma app. Después se pueden **revisar y
  corregir** uno por uno.
- **Subir dos veces el mismo archivo no duplica datos**, y cada carga queda registrada.

### Flujo de trabajo recomendado

```
1. Compramos      → Importación de datos (planilla de compras)
2. Recibimos      → Compras → Boletas (confirmar recepción)
3. Cocinamos      → Recetas (cada plato con sus ingredientes)
4. Vendemos       → Importación de datos → Desde FUDO (ventas del día)
5. Controlamos    → Inventario (stock y conteos) · Dashboard (indicadores)
```

---

## 2. Ingresar y salir

1. Abra la dirección de la aplicación en el navegador (Chrome recomendado).
2. Escriba su **RUT** (con o sin puntos y guion, por ejemplo 12.345.678-5) y su **contraseña**.
3. Presione **Iniciar sesión**.

Para salir, presione **Cerrar sesión →** en la parte inferior del menú izquierdo.

- No existe registro público. **Las cuentas las crea el Gerente** (capítulo 10).
- Si la sesión queda abierta mucho tiempo sin uso, la app pedirá ingresar de nuevo.

### Qué ve cada perfil

| Página | Para qué sirve | Gerente | Administrador | Funcionario |
|---|---|:-:|:-:|:-:|
| Dashboard | Indicadores del restaurante (Data Studio) | ✓ | ✓ | ✓ |
| Ventas | Ventas del período importadas desde FUDO | ✓ | ✓ | ✓ |
| Compras | Boletas de compra, pagos y recepción | ✓ | ✓ | ✓ |
| Recetas | Costo y food cost de cada plato | ✓ | ✓ | ✓ |
| Inventario | Stock, ingredientes, ajustes de conteo | ✓ | ✓ | ✓ |
| Proveedores | Resumen y datos de proveedores | ✓ | ✓ | ✓ |
| Exportación | Descargar reportes en Excel | ✓ | ✓ | |
| Importación de datos | Cargar planillas y archivos de FUDO | ✓ | ✓ | |
| Configuración | Medios de pago, envases, link del Dashboard | ✓ | ✓ | |
| Usuarios | Crear y administrar cuentas | ✓ | | |

El Funcionario puede consultar, pero no puede cargar ni corregir datos maestros.

---

## 3. Elementos comunes de la pantalla

- **Menú izquierdo:** lleva a cada página. Arriba se muestran el nombre y el perfil del usuario.
- **Título y descripción:** indican qué muestra la página. A la derecha pueden aparecer los botones
  **Importar** o **Descargar informe**.
- **Barra de período:** se elige el período en **Período** (Este mes, Mes anterior, Últimos 30 días,
  Este año o Personalizado). Al lado se ve el rango de fechas exacto. Con **Personalizado** aparecen
  **Desde** y **Hasta**. El período elegido se mantiene al cambiar de página.
- **Botón ⟳ (Actualizar):** vuelve a leer los datos desde la base. Úselo si otra persona acaba de
  cargar información.
- **Tipos de mensajes:**
  - Recuadro **ámbar con 💡**: un consejo.
  - Recuadro **gris punteado**: todavía no hay datos.
  - Mensaje **rojo**: un error que hay que corregir.
  - Mensaje **verde**: la acción se guardó.
- Todos los montos están en **pesos chilenos (CLP)**.

---

## 4. Cargar datos con planillas (Importación de datos)

*Perfiles: Gerente y Administrador.*

Desde aquí se cargan **Compras, Ingredientes y Proveedores**. Si los datos son nuevos, cárguelos
en este orden: **Proveedores → Ingredientes → Compras**, porque una compra necesita que el proveedor
y el ingrediente ya existan.

### 4.1 Opción A: llenar la planilla dentro de la app

1. Vaya a **Importación de datos → Nueva carga**.
2. Elija uno o varios módulos (por ejemplo, **Compras**).
3. En **2 · Llenar en la app**, complete la tabla. Las columnas con **\*** son obligatorias. Pase el
   cursor sobre el título de cada columna para ver una ayuda.
   - Para compras, puede usar **Agregar boleta a la planilla**, que pide los datos de la boleta y
     sus productos.
4. Revise **3 · Vista previa**. Si hay problemas, la app indica la fila y qué corregir.
5. Presione **Importar**.

### 4.2 Opción B: llenar la planilla en Excel

1. En **1 · Plantilla**, presione **Descargar plantilla vacía**.
2. Llénela en Excel. La hoja **Instrucciones** explica cada columna. No cambie los nombres de
   las columnas.
3. Súbala en **¿Ya tienes la planilla llena en Excel? Súbela aquí**.
4. Revise la vista previa y presione **Importar**.

### 4.3 Reglas para registrar compras (importante)

**Regla de oro: se registra lo que COBRA el proveedor, tal como dice la boleta o factura.**

| Caso | Cómo se registra |
|---|---|
| **Ají amarillo:** pidió 10 kg, llegaron 10 bolsas de 1 kg y la boleta cobra por kilo | Unidad **KG**, cantidad **10**. Las bolsas no importan. |
| **Papas:** el proveedor cobra por saco (unos 20 kg) | Unidad **SACO**, cantidad **2**. Antes debe existir la equivalencia "1 SACO de Papa = 20 KG" (capítulo 9.2). El stock suma 40 kg. |
| **Papas con peso exacto:** la boleta dice 41,5 kg | Unidad **KG**, cantidad **41,5**. Puede convivir con compras por saco. |
| **El saco no pesa siempre lo mismo** | Use el peso promedio real en la equivalencia. El conteo físico (capítulo 7.3) corrige la diferencia. |

**Precios e IVA:** escriba los precios **tal como vienen en el papel**.

| Documento | Precio que se escribe |
|---|---|
| Factura o guía | Precio **neto** (sin IVA). Si la factura trae precios con IVA, marque **¿Precios incluyen IVA? = Sí** y la app los convierte. |
| Boleta | Precio **con IVA** (la app lo sabe por el tipo de documento) |
| Sin documento | Precio sin IVA |

La app muestra Neto, IVA y Total. Si escribe el **Total del documento** (es opcional), le avisará
cuando no coincida con la suma.

**Fechas de una compra:**
- **Fecha de vencimiento:** plazo para pagar la boleta.
- **Fecha de pago:** cuándo se pagó. Solo se llena si el estado es **Pagado**.

**Ingredientes, campo ¿Se prepara en cocina?:**
- **Sí:** solo para preparaciones propias, como salsa huancaína, masas o caldos.
- **No:** lo que se compra listo, incluidas las **bebidas**.

**Proveedores:** **Giro** es la actividad del proveedor según el SII. **Persona de contacto** es con
quién se coordinan los pedidos.

### 4.4 Revisar o deshacer una carga

En **Importación de datos → Cargas anteriores** se ven todas las cargas, con fecha y usuario.
**Revertir** borra todo lo que creó esa carga. No se puede revertir si sus datos ya se usaron
después, por ejemplo una compra que ya tiene pagos o recepción.

---

## 5. Importar la carta y las ventas desde FUDO

*Perfiles: Gerente y Administrador.* Página **Importación de datos → Desde FUDO**. También se llega
con el botón **Importar** de la página Ventas.

> Suba los archivos **tal como los exporta FUDO, sin abrirlos ni modificarlos en Excel**.

### 5.1 Cargar la carta (una vez, y cuando cambien los productos)

1. En FUDO, exporte la lista de **productos**.
2. Súbala en **Archivo de FUDO**. La app reconoce que es la carta.
3. Revise la clasificación de cada producto:
   - **Plato:** descuenta stock según su receta.
   - **Reventa:** se vende tal como se compra, por ejemplo una bebida.
   - Los demás tipos no descuentan stock.
4. Presione **Cargar carta**.

### 5.2 Cargar las ventas (se recomienda cada día)

1. En FUDO, exporte las **ventas** del día o del período.
2. Súbalas en **Archivo de FUDO** y revise la vista previa.
3. Si esos días ya estaban cargados, la app avisa. Marque **Sí, reemplazar esos días con este
   archivo** solo si el archivo nuevo está completo, porque **se reemplazan los días completos**.
4. Presione **Cargar ventas**.

### 5.3 Vincular productos que la app no reconoce

Si en las ventas aparece un nombre que no está en la carta (por ejemplo, un plato renombrado en
FUDO), queda en **Productos sin vincular**.

1. Elija a qué producto de la carta corresponde cada nombre. La app sugiere por parecido:
   **revise la sugerencia**.
2. Presione **Guardar vínculos**. Las ventas de ese nombre, incluidas las ya cargadas, pasan a
   contar para ese producto.

---

## 6. Recetas y costo de cada plato

Página **Recetas**.

### 6.1 Consultar el costo y el food cost

En la pestaña **Platos**, la tabla **Productos de la carta** muestra para cada plato el precio, el
costo de la porción, el **food cost** (costo ÷ precio neto), el margen y **cuántas porciones
alcanzan** con el stock actual, junto al ingrediente que las limita.

- La **meta de food cost es 35 % o menos**.
- **Falta costo:** algún ingrediente de la receta aún no tiene compras registradas, o le falta una
  equivalencia.
- Un **"-"** significa que no hay dato. Por ejemplo, el plato todavía no tiene receta.

En **Detalle de una receta**, elija un plato para ver sus ingredientes y lo que cuesta cada uno.

### 6.2 Cargar o corregir recetas

*Perfiles: Gerente y Administrador.*

1. Vaya a **Recetas → Cargar recetas**, o presione **Importar** arriba a la derecha.
2. En **1 · Descargar la plantilla**, elija las **Categorías** de la carta. La plantilla trae
   una hoja por categoría, con los platos ya escritos.
   - Para corregir recetas existentes, marque **Incluir también los platos que ya tienen receta**.
3. En Excel, escriba para cada plato sus ingredientes y la cantidad **por porción**, en la unidad
   del ingrediente.
4. En **2 · Subir la plantilla completa**, súbala. La app revisa todo antes de guardar.
5. Presione **Cargar recetas**.

---

## 7. Inventario

Página **Inventario**.

### 7.1 Ver el stock

La pestaña **Stock** muestra el stock **calculado por el sistema**:

> **Stock = último conteo + compras recibidas − consumo según recetas de lo vendido ± ajustes**

Los cuadros superiores indican cuántos ingredientes están **para reponer** (bajo el mínimo) y
**sin stock**. Con **Mostrar** puede filtrar Todos, Para reponer o Sin stock.

### 7.2 Corregir datos de un ingrediente

En la pestaña **Ingredientes**, elija el ingrediente, corrija los datos y presione **Guardar cambios**.

- Un ingrediente que ya se usó **no se elimina**: se **Desactiva** y deja de aparecer en las listas.
- La unidad de stock solo se cambia si el ingrediente aún no tiene compras, recetas, conteos ni
  equivalencias.

### 7.3 Registrar un conteo físico (ajuste de stock)

Se recomienda contar la bodega **una vez por semana**. El conteo corrige el stock calculado y
alimenta el indicador de **pérdida de mercadería**.

1. En **Inventario → Stock**, baje hasta la sección **Ajustar stock**.
2. Elija la fecha del conteo.
3. En **Ingredientes que contaste**, escriba parte del nombre (por ejemplo "palta") y elija el
   ingrediente: se agrega a la tabla. Repita con cada ingrediente contado. Para un conteo completo
   de la bodega, presione **Agregar todos**.
4. En la columna **Stock real**, escriba la cantidad que había **al cerrar ese día**, después de
   las ventas y compras del día. Lo escrito no se pierde si después agrega o quita ingredientes.
5. Presione **Guardar ajuste**. La app muestra la diferencia:
   - Una diferencia **negativa** significa que faltaba mercadería: mermas, consumo no registrado o
     porciones más grandes que la receta.
6. Si se equivocó, use **Deshacer ajuste**.

---

## 8. Compras, pagos y proveedores

### 8.1 Ver qué se debe (Compras → Resumen)

Los cuadros muestran las compras del período, lo **pendiente de pago**, lo **vencido** y lo que
**vence en los próximos 7 días**. La tabla **Cuentas por pagar** lista primero lo más urgente.

### 8.2 Corregir una boleta o marcarla como pagada (Compras → Boletas)

1. Elija la boleta. Puede filtrar por proveedor, estado o fechas.
2. En **Datos del documento**, cambie el estado a **Pagado** y escriba la **fecha de pago**.
3. En **Productos**, corrija cantidades o precios, agregue filas o bórrelas con la papelera.
4. Guarde los cambios.

- El proveedor y el tipo de documento **no se cambian**. Si están mal, elimine la compra y vuelva a
  cargarla. La eliminación queda registrada en la auditoría.

### 8.3 Confirmar la recepción de mercadería

Cuando llegue menos (o más) de lo facturado:
1. En la boleta, sección **Productos** de recepción, corrija la **cantidad recibida** y deje una
   observación.
2. Presione **Confirmar recepción**. El stock cuenta lo **recibido**, y la diferencia aparece como
   "Recepciones con diferencias".

### 8.4 Proveedores

- **Proveedores → Resumen:** cuánto se le compró a cada proveedor en el período, cuánto se le debe y
  cuánto está vencido.
- **Proveedores → Administrar:** corrija teléfono, correo, contacto, etc., y presione **Guardar
  cambios**. El RUT no se cambia. Un proveedor con compras no se elimina: se **Desactiva**.

---

## 9. Configuración

*Perfiles: Gerente y Administrador.*

### 9.1 Medios de pago
Escriba el nombre y presione **Agregar**. Para cambiarlo, elíjalo y escriba el **Nuevo nombre**. Un
medio de pago que ya se usó no se elimina: se desactiva.

### 9.2 Envases y equivalencias
- **Envases:** saco, caja, bandeja, etc. Las medidas físicas (kilo, gramo, litro, unidad) son fijas.
- **Equivalencias** (en **Inventario → Equivalencias**): indican cuánto trae un envase de **cada
  ingrediente**. Por ejemplo, **1 SACO de Papa = 20 KG**. Elija el ingrediente, el envase y la
  cantidad, y presione **Guardar equivalencia**.
- Cambiar una equivalencia afecta el stock solo **desde el último conteo**.

### 9.3 Link del Dashboard
En **Configuración → Dashboard**, pegue el link de inserción del informe de Data Studio
(en Data Studio: **Archivo → Insertar informe**) y guárdelo.

---

## 10. Usuarios

*Solo el Gerente.* Página **Usuarios**.

### 10.1 Crear una cuenta
1. Vaya a **Usuarios → Crear usuario**.
2. Complete nombre, RUT, correo y perfil (**Gerente, Administrador o Funcionario**).
3. Escriba una **contraseña inicial** (tiene un largo mínimo), o déjela vacía para que la app genere una.
4. Presione **Crear usuario** y **entregue la contraseña a la persona en privado**.

### 10.2 Cambiar perfil, desactivar o restablecer la contraseña
En **Usuarios → Editar usuario**, elija la cuenta y:
- cambie el perfil o desmarque **Cuenta activa** para bloquear el acceso, y presione **Guardar cambios**;
- escriba un **Correo nuevo** y presione **Cambiar correo**;
- si la persona olvidó su contraseña, escriba una nueva (o déjela vacía para que se genere) y presione **Restablecer contraseña**.

Solo se eliminan cuentas **sin historial**. Las demás se desactivan para conservar el registro. No
puede eliminar su propia cuenta.

---

## 11. Exportación y Dashboard

### 11.1 Descargar reportes en Excel
*Perfiles: Gerente y Administrador.* En **Exportación**, elija las fechas **Desde** y **Hasta**,
presione **Generar planilla** y luego **Descargar planilla Excel**. La planilla incluye control de
inventario, ventas por canal y medio de pago, y compras con cuentas por pagar.

En Ventas también está **Descargar informe**, con el detalle del período.

### 11.2 Leer el Dashboard
La página **Dashboard** muestra el informe de Data Studio, con tres pestañas:

| Pestaña | Responde a |
|---|---|
| **Ventas** | ¿Cuánto vendo? Ventas, boletas, ticket promedio y clientes, comparados con el período anterior, y los 10 productos más vendidos. |
| **¿Cuándo vendo más?** | Ventas por día de la semana y por hora, para decidir personal y preparación. |
| **Costos y pérdidas** | Food cost frente a la meta de 35 %, ingredientes que subieron de precio y pérdida de mercadería. |

Arriba de cada pestaña se cambia el **Período**.
**"Productos con receta y costo conocido"** indica qué tan confiable es el food cost: si es bajo,
faltan recetas o compras por registrar.

---

## 12. Problemas frecuentes

| Problema | Causa probable | Qué hacer |
|---|---|---|
| "RUT o contraseña incorrectos" o "El RUT no es válido" | Error de tipeo en el RUT o la contraseña | Revise el RUT (con dígito verificador). Si sigue fallando, pida al Gerente que restablezca la contraseña. |
| Aviso de cuenta desactivada | El Gerente desactivó la cuenta | Pida al Gerente que la reactive (Usuarios → Editar usuario → Cuenta activa). |
| "Tu sesión expiró" | Pasó mucho tiempo sin usar la app | Ingrese de nuevo. |
| No aparece una página del menú | Su perfil no tiene acceso | Vea la tabla del capítulo 2. Pida al Gerente un cambio de perfil si corresponde. |
| "Hay N problema(s) en N fila(s)" al importar | Datos faltantes o con formato incorrecto en la planilla | Lea el detalle: indica fila y columna. Corrija en la planilla y vuelva a subirla. **No se guarda nada hasta que no haya errores.** |
| "El archivo tiene problemas" con un Excel de FUDO | El archivo se abrió y guardó en Excel, o no es la exportación correcta | Vuelva a exportar desde FUDO y súbalo sin abrirlo. |
| La compra no reconoce un ingrediente o proveedor | No existe todavía | Cárguelo antes (orden: Proveedores → Ingredientes → Compras). |
| El stock de papas no cuadra | Falta la equivalencia del saco, o el saco pesa distinto | Revise la equivalencia en Inventario → Equivalencias y haga un conteo físico (7.3). |
| Un plato dice **Falta costo** | Un ingrediente no tiene compras o equivalencia | Registre una compra de ese ingrediente o cree su equivalencia. |
| Un plato no descuenta stock | No tiene receta, o en la carta no es "Plato" | Cargue su receta (6.2) o revise su tipo al cargar la carta (5.1). |
| Ventas con nombres "sin vincular" | El producto cambió de nombre en FUDO | Vincúlelo en Desde FUDO → Productos sin vincular (5.3). |
| Las ventas de un día aparecen dobles o incompletas | Se cargó un archivo parcial | Vuelva a cargar el archivo completo de ese día y marque **reemplazar esos días**. |
| El Dashboard no carga | No hay sesión de Google con acceso al informe, o el link no está configurado | Ábralo con **Ver en pantalla completa** e ingrese con la cuenta Google autorizada. El Gerente revisa el link en Configuración → Dashboard. |
| El Dashboard muestra "No hay datos" | No hay datos en el período elegido, o no hay datos del período anterior para comparar | Cambie el período. Las comparaciones aparecen cuando haya dos períodos con datos. |
| Los datos no se ven actualizados | Otra persona cargó información recién | Presione **⟳** (Actualizar). El Dashboard de Data Studio puede tardar unos minutos. |
| Cargué un archivo equivocado | — | En **Cargas anteriores**, use **Revertir** sobre esa carga (4.4). |

**¿Sigue sin resolverse?** Anote qué estaba haciendo, el mensaje exacto y la hora, y contacte al
Gerente o al responsable técnico del sistema.

---

## 13. Rutina sugerida

| Frecuencia | Tarea | Quién |
|---|---|---|
| Cada día | Importar las ventas de FUDO (5.2) | Administrador |
| Cada vez que llega mercadería | Cargar la compra (4) y confirmar la recepción si hay diferencias (8.3) | Administrador |
| Cada semana | Conteo físico de bodega (7.3) y revisión de cuentas por pagar (8.1) | Jefe de cocina / Administrador |
| Cada semana | Revisar el Dashboard: ventas, food cost y pérdidas | Gerente |
| Cada mes | Revisar los ingredientes que subieron de precio y el food cost de cada plato | Gerente |
| Cuando cambie la carta | Importar la carta desde FUDO (5.1) y cargar las recetas nuevas (6.2) | Gerente / Administrador |
