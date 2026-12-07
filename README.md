# Gestor CSP · Grupo 12

Aplicación de inteligencia de negocios para Con Sabor Peruano. Complementa FUDO: **no** es una caja POS ni emite boletas. Diseño basado en `Figma grupo12.pdf` (página 14); logo extraído del PDF original y paleta #B62F46, #FAF9FA, #282326, #E9E2E5.

## 1. Ejecutar localmente

Python 3.11 o 3.12 recomendado. Desde la carpeta donde está `app.py`:

```bash
python -m venv .venv
```

Windows PowerShell: `.\.venv\Scripts\Activate.ps1` (o usa directamente `.\.venv\Scripts\python.exe`). Linux/macOS: `source .venv/bin/activate`.

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

La aplicación abre en http://localhost:8501. Comienza en Demostración con los registros académicos de la planilla de entrada; no necesita credenciales.

## 2. Subir a GitHub y desplegar

1. Crear un repositorio `gestor-csp` (preferentemente privado). Descomprimir el ZIP y subir **el contenido** de la carpeta `gestor-csp`, incluyendo `.streamlit/` y `.gitignore`, sin subir `.venv`.
2. Si se usa Git desde la carpeta, ejecutar `git init`, `git add .`, `git commit -m "Versión inicial Gestor CSP"`, `git branch -M main`, `git remote add origin https://github.com/TU-USUARIO/gestor-csp.git`, `git push -u origin main` (repositorio remoto vacío).
3. En https://share.streamlit.io/ conectar GitHub, crear app y seleccionar repositorio, rama `main` y archivo `app.py`. Elegir Python 3.12 si está disponible.
4. Para la demo no se requieren Secrets. Para conectar Supabase, ver sección 4. El enlace generado termina en `.streamlit.app`; usar el mismo desde PC y móvil. Verificar visibilidad privada y compartir únicamente con usuarios autorizados para datos reales.
5. Para actualizar, editar archivos en GitHub o hacer commit/push. Los datos reales NO se suben a GitHub.

Documentación: https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy

## 3. Organización

- `app.py`: punto de entrada, navegación, filtros, sesión y fuentes.
- `views/reports.py`: seis módulos de consulta y reportes.
- `src/data.py`: validación de archivos, conexión de solo lectura a Supabase y adaptación del esquema.
- `src/kpis.py`: fórmulas, agregaciones, costos estimados y consumo teórico.
- `src/ui.py`: tarjetas, gráficos, tablas y descarga Excel.
- `assets/`: logo original y CSS responsivo (tarjetas en 2 columnas en móvil, una en pantallas muy estrechas; gráficos apilados; sidebar plegable).
- `.streamlit/`: tema y ejemplo de configuración de conexión. `secrets.toml` real se ignora con Git.
- `tests/`: pruebas de cálculos y datos vacíos.

## 4. Datos e integración

### A. Demostración
Usa datos de muestra del grupo. Las recetas y compras de muestra no permiten costear todos los productos. N/D es intencional. Las cifras no representan el funcionamiento actual del restaurante.

### B. Exportaciones de FUDO
En Importación, cargar la planilla del grupo con las hojas `Entrada_Ventas`, `Entrada_Compras_Gastos`, `Catálogo_Ingredientes`, `Recetas_Cocina` (encabezados en fila 4); se aceptan hojas parciales. También se acepta `Proveedores` con los campos de `COLS` en src/data.py.

La sección de ventas acepta un CSV/XLSX normalizado con: `fecha,nombre_producto,cantidad,monto_venta,medio_pago,origen`. El monto debe ser el total de la línea, no el precio unitario. Solo ventas completadas válidas; excluir anuladas/devoluciones o adaptar la lógica antes de uso real. Usar fechas ISO AAAA-MM-DD, valores numéricos sin separadores de miles, nombres de productos iguales al catálogo. No generar otra planilla de captura manual: se adapta el archivo exportado o se transforma automáticamente una vez confirmado su formato.

La carga es una **fotografía de sesión**: reemplaza los datos de cada categoría, no inserta en FUDO ni en Supabase. No publicar archivos reales en GitHub. Falta una muestra de exportación/API de FUDO para adaptar nombres, impuestos, identificadores, anulaciones, permisos y automatizar sincronización persistente. No hay integración API activa aún. No se puede deduplicar a nivel de línea sin ID de FUDO.

### C. Supabase (lectura)
Usa el esquema compartido: `ventas`, `dim_calendario`, `receta`, `ingredientes`, `boleta`, `detalle_boleta`, `proveedores`. No modifica sus tablas ni descarga `usuarios` o `password_hash`. Para guardar información en producción se necesitará un proceso de sincronización aparte con IDs únicos, upsert e historial.

En Streamlit Advanced settings > Secrets, colocar:

```toml
[supabase]
url = "https://TU-PROYECTO.supabase.co"
anon_key = "TU_CLAVE_PUBLICA_ANON_O_PUBLISHABLE"
```

Localmente copiar `.streamlit/secrets.example.toml` a `.streamlit/secrets.toml` y completar. No usar `service_role`, ni almacenar contraseñas en Git. Crear usuarios autorizados en Supabase Auth y activar políticas RLS de lectura para gerentes/administradores en las siete tablas. No abrir lectura pública a `anon` ni a cualquier usuario registrado. El acceso por correo de Supabase Auth reemplaza provisionalmente el login por RUT de Figma: su tabla `usuarios` no tiene RUT ni relación con `auth.users`; la asociación de roles debe ser implementada por el grupo. Sin políticas y permisos correctos la app no debe acceder a los datos. El modo Supabase exige autenticación, utiliza el token del usuario y no comparte caché entre sesiones. Si la sesión expira, cerrar sesión y volver a entrar. Para uso real comprobar RLS, autorización, visibilidad privada y protección de datos antes de habilitar.

## 5. KPI y criterios

- Ventas = suma del monto de líneas en el período; unidades = suma de cantidades.
- Compras = total de boletas (una vez cada número); cuando no existe total, suma de cantidad pedida × precio unitario. Compras emitidas no equivalen a gastos pagados.
- Stock bajo = ingredientes activos cuyo stock actual < stock mínimo. Stock es una fotografía actual; no se resta consumo histórico otra vez.
- Costo de receta estimado = suma de cantidades por porción × último precio unitario de compra recibida hasta el fin del período. Se convierte g/kg, ml/L y unidades. La hoja no trae unidad de compra: sin confirmar se bloquea el costeo; con confirmación se asume kg/L/unidad si falta `unidad_compra`. Verificar receta completa, rendimiento, unidades y base tributaria. Se permite agregar la columna opcional `unidad_compra` a la hoja de compras, con g/kg/ml/L/unidad. No sustituye costeo histórico.
- Food Cost = costo estimado de ingredientes / ingresos de productos costeados × 100. Meta inicial configurable 35%. Se muestra cobertura de ingresos costeados. Sin denominador o costo completo: N/D. Margen estimado = ingresos − costo estimado, no utilidad neta.
- Consumo teórico = cantidad de ingrediente de la receta × unidades vendidas; incluye productos directos no preparados por unidad. Solo productos vinculados y unidades compatibles. Cobertura en días = stock / consumo teórico diario parcial; no es predicción garantizada.
- Proveedores: boletas con estado RECIBIDO / total de boletas × 100, no puntualidad.
- Pendientes: boletas no marcadas PAGADO; no mide mora sin fecha de vencimiento.
- Descargas Excel incluidas. PDF y registro de cuenta por RUT quedan pendientes.

## 6. Validación antes de entrega

`python -m unittest discover -s tests -v` verifica sumas, stock, boletas y costeo faltante. También comprobar visualmente a 390 px y 1440 px (Chrome DevTools Ctrl+Shift+M), menú plegable, filtros, importación de una copia de prueba, descarga de informes y ausencia de acceso no autorizado. CSS depende del DOM de Streamlit, por lo que conviene revisar después de actualizaciones. Las consultas reales y el navegador deben probarse en su entorno: esta entrega no incluye credenciales ni despliegue activo.
