# Pruebas automáticas de Gestor CSP

Unas 460 verificaciones que abren la app como un usuario (Gerente, Administrador y Funcionario),
hacen clic, cargan planillas y revisan los resultados en la base.

**Nunca usan el Supabase real.** Corren contra una base PostgreSQL local en Docker, con
PostgREST y un inicio de sesión simulado. Las claves de esta carpeta (`authpw`, `clave123`,
`secreto-de-prueba-local…`) son ficticias y solo existen en esa base local. Las pruebas trabajan
sobre una copia de la app **sin** `secrets.toml`, y se niegan a correr si lo encuentran.

## Requisitos
- **Docker Desktop** abierto. La primera vez descarga `postgres:15-alpine` y `postgrest/postgrest:v12.2.3`.
- El entorno virtual del proyecto (`.venv`) con los paquetes de `requirements.txt`.
- **Git Bash** para correr los scripts.

## Cómo correrlas
Desde la carpeta del proyecto, en Git Bash:

```bash
bash tests/correr.sh                       # todas (~5 min)
bash tests/correr.sh test_app_recetas      # solo una o algunas
bash tests/correr.sh --build               # rearma la base de prueba (después de una migración nueva)
```

Al final muestra `TOTAL: n/n verificaciones OK`. Si algo falla, muestra qué verificación falló.

## Qué prueba cada archivo
| Archivo | Qué revisa |
|---|---|
| `test_app_2a.py` | Inicio de sesión, menú por rol, recorrido de todas las páginas |
| `test_app_2b.py` | Gestión de usuarios (crear, desactivar, roles) |
| `test_app_2c1.py` | Importación con plantilla Excel: validaciones y vista previa |
| `test_app_2c2.py` | Carga a la base, cargas anteriores y revertir |
| `test_app_2c3.py` | IVA, recepción por línea y totales de compras |
| `test_app_2e.py` | Dashboard (link de Data Studio), indicadores, ajustar stock |
| `test_app_barra.py` | Barra de período y botón actualizar |
| `test_exportacion.py` | Exportación a Excel |
| `test_plantillas.py` | Generador de planillas |
| `test_app_fudo.py` | Importar carta y ventas de FUDO, vincular productos |
| `test_app_recetas.py` | Plantilla de recetas, preparaciones, porciones, food cost |

## Contenido de `base/`
- `reset.sh`: deja la base como recién creada (~2 s) o la arma desde cero (`build`).
- `fresh.sh`: crea el contenedor y aplica los `.sql`.
- `00c_stub_sin_default.sql`: imita lo mínimo de Supabase (roles, `auth.users`).
- `esquema_base_rev4.sql`: el esquema v2 antes de las migraciones rev5 a rev12. Las migraciones
  se leen desde `Evidencia Supabase/Scripts SQL/`.
- `05_maestros.sql`, `06_extra.sql`, `10_fudo.sql`: datos de prueba (usuarios, ingredientes, compras, ventas).

`test_app_fudo.py` y `test_app_recetas.py` leen los Excel de FUDO de `Archivos no correspondientes/Documentos de proyecto`
(`FUDO/ventas.xlsx` y `Supabase - SQL files/productos.xlsx`), pero no los modifican.

> **Nota:** `base/10_fudo.sql` (ventas reales exportadas de FUDO) y los Excel de
> `Archivos no correspondientes` no se publican en GitHub para proteger la información del
> restaurante. Sin ellos, las pruebas que los usan no pueden correr fuera del equipo del proyecto.
