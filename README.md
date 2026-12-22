# Gestor CSP · Con Sabor Peruano

Aplicación de gestión e inteligencia de negocios para el restaurante Con Sabor Peruano.
Complementa a FUDO (el sistema de caja): **no** emite boletas ni reemplaza la caja.

```
Planillas Excel + exportación de FUDO → Gestor CSP (Streamlit) → Supabase → Data Studio
```

- Los datos entran por **carga de archivos Excel** (no hay formularios para registrar ventas o compras
  una por una). Cada carga queda registrada y subir dos veces el mismo archivo no duplica datos.
- Al importar compras, la app **rechaza líneas sospechosas**: cantidades no enteras en unidades que no se dividen
  (latas, cajas, sacos), precios menores a $10 o muy distintos a la última compra, cantidades sobre 1.000 kg/L,
  5.000 unidades o 500 envases, y productos que ese proveedor nunca había vendido. Si la línea es correcta,
  se acepta escribiendo la palabra **confirmado** en la columna *Observación*.
- La app permite **revisar y corregir** registros puntuales (compras, ingredientes, proveedores, recetas).
- Los indicadores para el dueño (KPI) se ven en un informe de **Data Studio** insertado en el Dashboard.

## 1. Páginas y permisos

| Página | Para qué sirve | Gerente | Administrador | Funcionario |
|---|---|:-:|:-:|:-:|
| Dashboard | Resumen e informe de Data Studio | ✓ | ✓ | ✓ |
| Ventas | Ventas del período (importadas desde FUDO) | ✓ | ✓ | ✓ |
| Compras | Boletas de compra, recepción y corrección | ✓ | ✓ | ✓ |
| Recetas | Recetas de la carta y preparaciones, costo por porción | ✓ | ✓ | ✓ |
| Inventario | Stock calculado, stock bajo el mínimo, ingredientes | ✓ | ✓ | ✓ |
| Proveedores | Resumen y datos de proveedores | ✓ | ✓ | ✓ |
| Exportación | Descarga de reportes en Excel | ✓ | ✓ | |
| Importación de datos | Carga de planillas Excel y de exportaciones de FUDO | ✓ | ✓ | |
| Configuración | Categorías, equivalencias de unidades, parámetros, link de Data Studio | ✓ | ✓ | |
| Usuarios | Crear y administrar cuentas | ✓ | | |

Se ingresa con **RUT y contraseña**. No hay registro público: las cuentas las crea el Gerente.
El período de análisis se elige en la barra bajo el título de cada página.

## 2. Ejecutar localmente

Requiere Python 3.11 o 3.12.

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1   ·   Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

La app abre en http://localhost:8501. Antes hay que configurar la conexión (sección 3).

## 3. Conexión a Supabase

Copia `.streamlit/secrets.example.toml` como `.streamlit/secrets.toml` y completa los valores
(Supabase → Project Settings → API):

```toml
SUPABASE_URL = "https://TU-PROYECTO.supabase.co"
SUPABASE_ANON_KEY = "tu-anon-public-key"
SUPABASE_SERVICE_ROLE_KEY = "tu-service-role-key"
```

- `secrets.toml` está en `.gitignore`: **nunca** subas claves al repositorio ni las compartas.
- La `service_role` solo se usa en el servidor, para el inicio de sesión por RUT y la gestión de usuarios.
- En Streamlit Community Cloud, los mismos valores van en *Advanced settings → Secrets*.

## 4. Base de datos

Los scripts SQL (esquema y migraciones) están en `Evidencia Supabase/Scripts SQL/`, junto con los
modelos de datos y el diccionario en PDF:

- **Base nueva**: ejecutar `supabase_schema_v2.sql` completo en el SQL Editor de Supabase (ya incluye
  las revisiones hasta la 12) y después `migracion_rev13_limpieza.sql`. Luego, crear el primer usuario Gerente.
- **Base que ya tenía el esquema v2**: aplicar en orden las migraciones que falten, de
  `migracion_rev5_recepcion_por_linea.sql` a `migracion_rev13_limpieza.sql`.
- El detalle de cada tabla y columna está en `docs/Diccionario de datos.pdf`, y los modelos conceptual y
  lógico en `docs/Modelos de datos.pdf`.

Principios del modelo:
- Las ventas se guardan tal como las exporta FUDO; su Id evita duplicados.
- La carta (lo que se vende), las recetas (cómo se prepara) y los ingredientes (lo que se compra)
  están separados.
- El stock no se sobrescribe: se calcula con el último conteo + compras recibidas − consumo
  teórico de las ventas; las pérdidas (mermas) aparecen como diferencia al registrar un conteo físico.
- Seguridad por filas (RLS) según el rol; cambios registrados en `auditoria_cambios`.

### Si la app no inicia sesión o no carga datos

El plan gratuito de Supabase **pausa el proyecto tras 7 días sin actividad**. Entrar a https://supabase.com/dashboard, abrir el proyecto y presionar **Restore project**. Cuando diga "Active", la app vuelve a funcionar y los datos no se pierden. Con uso diario no se pausa.

## 5. Data Studio

Los KPI se leen desde vistas del esquema `reportes` con un usuario de solo lectura (`looker_lector`),
que no puede ver las tablas ni modificar nada. Los pasos para conectarlo, las fuentes de datos y los
gráficos están en `docs/Guia Data Studio.pdf`.

## 6. Organización del código

- `app.py`: punto de entrada, inicio de sesión, menú lateral y permisos por página.
- `Evidencia Supabase/`: scripts SQL de la base, modelos de datos, diccionario y modelo conceptual.
- `docs/` (PDF): manual de usuario, fichas de los KPI, diccionario y modelos de datos, guía de Data Studio.
- `views/`: una vista por página (dashboard, importar, fudo, recetas, editar, indicadores,
  catalogos, exportacion, usuarios, login, reportes).
- `src/`:
  - `db.py`, `config.py`: conexión a Supabase y configuración.
  - `auth.py`, `usuarios.py`: inicio de sesión por RUT, roles y cuentas.
  - `importador.py`, `plantillas.py`, `fudo.py`: lectura y validación de planillas y de FUDO.
  - `edicion.py`, `catalogos.py`, `inventario.py`, `recetas.py`: corrección de registros y catálogos.
  - `indicadores.py`, `exportacion.py`, `periodo.py`, `kpis.py`, `data.py`: resúmenes, descargas y período.
  - `ui.py`: componentes visuales.
- `assets/`: logo y estilos CSS.
- `.streamlit/`: tema de colores y ejemplo de configuración.

## 7. Despliegue

1. Subir el repositorio a GitHub (sin `.venv` ni `secrets.toml`).
2. En https://share.streamlit.io/ crear la app con el repositorio, la rama `main` y el archivo `app.py`.
   En *Advanced settings* elegir **Python 3.12** (las pruebas se hicieron con Streamlit 1.67).
3. Cargar las claves en *Advanced settings → Secrets* (sección 3).
4. Los datos reales del restaurante viven en Supabase: **no** se suben archivos de datos a GitHub.
