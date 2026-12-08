# Fichas técnicas de los indicadores (KPI)

**Gestor CSP · Con Sabor Peruano**

Los indicadores se calculan en Supabase, en las vistas del esquema `reportes`, y se muestran en el
informe de Data Studio **"Gestor CSP – Indicadores del restaurante"**. El informe tiene tres páginas:
Ventas, ¿Cuándo vendo más? y Costos y pérdidas. También se puede ver dentro de la app, en la página
**Dashboard**.

**Cómo leer estas fichas**

- **Cifras con IVA y sin IVA.** Las ventas se informan con IVA, salvo cuando la ficha dice "neto".
- **Costo teórico.** Es lo que debió gastarse en ingredientes según las recetas cargadas, valorizado
  al último precio de compra de cada ingrediente.
- **Metas.** Las marcadas con **(a validar con el socio)** son propuestas del equipo. La del food
  cost está guardada en la base, en el parámetro `META_FOOD_COST` (35 %).

---

## KPI 1 · Ventas del período

| Campo | Detalle |
|---|---|
| **Objetivo** | Saber cuánto vende el restaurante y si va mejor o peor que antes. |
| **Fórmula** | Ventas = Σ total de las boletas FUDO válidas del período (no canceladas ni anuladas). Variación = (Ventas del período ÷ Ventas del período anterior de igual duración − 1) × 100 |
| **Fuente** | Ventas importadas desde FUDO (`ventas`) → vista `reportes.kpi_ventas_diarias` (`ventas_brutas`) |
| **Unidad** | Pesos chilenos (CLP) con IVA; variación en % |
| **Periodicidad** | Se actualiza cada vez que se importa la exportación de FUDO (se recomienda una vez al día). Se revisa cada semana y al cierre de mes. |
| **Meta o umbral** | Variación ≥ 0 % respecto del período anterior **(a validar con el socio)**. Si la flecha es roja dos semanas seguidas, se revisan la carta y los horarios. |
| **Interpretación** | Si la cifra sube, el restaurante vende más. Una caída sostenida indica que hay que revisar los días y horas de menor venta (página ¿Cuándo vendo más?) y los productos menos vendidos. |
| **Dónde se ve** | Data Studio, página Ventas, cuadro "Ventas" y gráfico "Ventas de cada día". |
| **Responsable** | Gerente |

## KPI 2 · Ticket promedio

| Campo | Detalle |
|---|---|
| **Objetivo** | Saber cuánto gasta en promedio cada cuenta, para evaluar promociones y la venta de acompañamientos. |
| **Fórmula** | Ticket promedio = Σ ventas del período ÷ n.º de boletas válidas del período |
| **Fuente** | `reportes.kpi_ventas_diarias` (`ventas_brutas` y `tickets`) |
| **Unidad** | CLP por boleta, con IVA |
| **Periodicidad** | Diaria (con cada importación FUDO). Se revisa cada semana. |
| **Meta o umbral** | Mantener o superar el ticket del período anterior **(a validar con el socio)**. |
| **Interpretación** | Si sube, cada cliente gasta más (por ejemplo, porque se venden más bebidas o postres). Si baja mientras las ventas se mantienen, hay más clientes que gastan menos. |
| **Dónde se ve** | Data Studio, página Ventas, cuadro "Ticket promedio", con su comparación con el período anterior. |
| **Responsable** | Gerente |

## KPI 3 · Food cost (costo de ingredientes sobre ventas)

| Campo | Detalle |
|---|---|
| **Objetivo** | Controlar qué parte de lo vendido se va en ingredientes. Es el principal indicador de rentabilidad de la cocina. |
| **Fórmula** | Food cost % = Σ costo teórico de los productos vendidos ÷ Σ ventas netas de esos mismos productos × 100. Solo se consideran los productos con costo conocido: tienen receta y todos sus ingredientes tienen al menos una compra registrada. |
| **Fuente** | Ventas FUDO + recetas + compras → `reportes.kpi_ventas_diarias` (`costo_teorico`, `ventas_netas_costeadas`) |
| **Unidad** | % sobre ventas netas (sin IVA) |
| **Periodicidad** | Diaria. Se revisa cada semana y al cierre de mes. |
| **Meta o umbral** | **≤ 35 %**. El indicador se ve en verde hasta 35 % y en rojo sobre 35 %. La meta se cambia en el parámetro `META_FOOD_COST`. |
| **Interpretación** | Sobre 35 %, los ingredientes están caros para el precio de venta: hay que revisar precios de compra (KPI 4), tamaño de las porciones o precios de la carta. **Control de calidad del dato:** el cuadro "Productos con receta y costo conocido" indica qué % de las ventas netas está costeado. Si es bajo, por ejemplo menos de 80 %, el food cost todavía no es representativo y primero hay que completar recetas y compras. |
| **Dónde se ve** | Data Studio, página Costos y pérdidas: indicador, serie diaria con la línea de meta y cuadro de cobertura. En la app, página Recetas: food cost por plato. |
| **Responsable** | Gerente y jefe de cocina |

## KPI 4 · Variación del precio de los ingredientes

| Campo | Detalle |
|---|---|
| **Objetivo** | Detectar a tiempo los ingredientes que subieron de precio, para negociar con el proveedor, cambiar de proveedor o ajustar la carta. |
| **Fórmula** | Costo unitario del mes = Σ monto comprado ÷ Σ cantidad comprada, convertida a la unidad del ingrediente (kg, litro, unidad). Variación % = (costo unitario del mes ÷ costo unitario del mes anterior − 1) × 100 |
| **Fuente** | Compras registradas (`compras`, `compra_detalle`) → `reportes.kpi_precios_ingredientes` (`costo_unitario`, `variacion_mes_anterior_pct`) |
| **Unidad** | CLP por unidad del ingrediente; variación en %. Facturas en neto, boletas con IVA. |
| **Periodicidad** | Mensual. Se calcula al cargar las compras del mes. |
| **Meta o umbral** | Alerta si un ingrediente sube **más de 10 %** respecto del mes anterior **(a validar con el socio)**. En la tabla, las subidas se pintan en rojo y las bajas en verde. |
| **Interpretación** | Un alza fuerte en un ingrediente de mucho uso hace subir el food cost (KPI 3). Si el alza se mantiene, conviene cotizar con otros proveedores o revisar el precio de los platos que lo usan. |
| **Dónde se ve** | Data Studio, página Costos y pérdidas, tabla "Ingredientes que subieron de precio", con el filtro Mes. |
| **Responsable** | Encargado de compras y Gerente |

## KPI 5 · Pérdida de mercadería por diferencias de inventario

| Campo | Detalle |
|---|---|
| **Objetivo** | Medir en pesos cuánta mercadería se pierde: mermas, porciones más grandes que la receta, errores o robos. |
| **Fórmula** | Para cada ingrediente contado: faltante = máx(0, stock teórico − stock contado). Pérdida $ = Σ faltante × último costo unitario de compra. El stock teórico es el último conteo + compras recibidas − consumo según recetas de lo vendido ± ajustes. |
| **Fuente** | Conteos e inventario (`v_diferencias_conteo`) + costo de compra (`v_costo_compra`) → `reportes.kpi_diferencias_inventario` (`valor_faltante`) |
| **Unidad** | CLP |
| **Periodicidad** | Cada vez que se registra un conteo físico de bodega. Se recomienda semanal, como mínimo mensual. |
| **Meta o umbral** | Pérdida ≤ **2 % del monto comprado** en el período **(a validar con el socio)**. |
| **Interpretación** | Los ingredientes con más pérdida son el foco de control. Si se repiten, conviene revisar cómo se almacenan, el tamaño de las porciones o si la receta cargada refleja la realidad. Sin conteos físicos el indicador queda vacío. |
| **Dónde se ve** | Data Studio, página Costos y pérdidas: barras "Ingredientes con más pérdida (en $)" y cuadro "Pérdida total". En la app, página Inventario. |
| **Responsable** | Jefe de cocina o bodega, y Gerente |

---

## Métricas de apoyo (sin ficha individual)

Estas métricas ayudan a interpretar los KPI y a orientar decisiones, pero no tienen meta propia.

| Métrica | Para qué sirve | Fuente | Dónde se ve |
|---|---|---|---|
| **Boletas y clientes atendidos** | Explican las variaciones de ventas: más clientes o más gasto por cliente. | `kpi_ventas_diarias` (`tickets`, `personas`) | Data Studio, página Ventas |
| **Los 10 productos más vendidos** | Muestra qué platos sostienen la venta, para cuidar su stock y su costo. | `kpi_ingenieria_menu` (`unidades`) | Data Studio, página Ventas |
| **Ventas por día de la semana y por hora** | Sirve para decidir cuánto personal poner y cuándo preparar más. | `kpi_ventas_dia_hora` | Data Studio, página ¿Cuándo vendo más? |
| **Productos con receta y costo conocido (%)** | Indica qué tan confiable es el food cost (KPI 3). | `kpi_ventas_diarias` (`ventas_netas_costeadas` ÷ `ventas_netas`) | Data Studio, página Costos y pérdidas |

## Relación con las decisiones del socio

| Decisión del dueño | Indicadores que la apoyan |
|---|---|
| ¿El negocio va mejor o peor? | KPI 1, KPI 2 |
| ¿Estoy ganando lo suficiente con cada plato? | KPI 3, más el food cost por plato en la página Recetas |
| ¿Debo cambiar de proveedor o subir precios? | KPI 4 → KPI 3 |
| ¿Dónde se pierde mercadería? | KPI 5 |
| ¿Cuánto personal y cuánta preparación necesito cada día? | Ventas por día y hora (métrica de apoyo) |
