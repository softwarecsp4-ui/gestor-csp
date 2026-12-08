# Corre las pruebas automáticas de Gestor CSP contra una base local en Docker (nunca contra Supabase).
# uso (desde Git Bash, en la carpeta del proyecto):
#   bash tests/correr.sh                    → todas las pruebas
#   bash tests/correr.sh test_app_recetas   → solo las indicadas
#   bash tests/correr.sh --build            → rearma la base de prueba (tras una migración nueva) y corre todas
export MSYS_NO_PATHCONV=1
T="$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })"; P="$(cd "$T/.." && { pwd -W 2>/dev/null || pwd; })"
PY="$P/.venv/Scripts/python.exe"; [ -x "$PY" ] || PY=python

# 1. Base de prueba: si no existe la plantilla (o se pide --build), se arma desde cero (~1 min)
BUILD=; [ "$1" = --build ] && { BUILD=1; shift; }
if [ -n "$BUILD" ] || ! docker exec csp_pg_test psql -U postgres -tAc "select 1 from pg_database where datname='csp_tpl'" 2>/dev/null | grep -q 1; then
  echo "Armando la base de prueba…"; bash "$T/base/reset.sh" build || exit 1
fi

# 2. Copia de la app SIN secrets (las pruebas se niegan a correr si encuentran secrets.toml)
C="$(cd "${TMPDIR:-/tmp}" && { pwd -W 2>/dev/null || pwd; })/gestor_csp_copia_pruebas"; rm -rf "$C"; mkdir -p "$C/.streamlit"
cp -r "$P/app.py" "$P/src" "$P/views" "$P/assets" "$C/"; cp "$P/.streamlit/config.toml" "$C/.streamlit/"
find "$C" -name __pycache__ -prune -exec rm -rf {} +

# 3. Pruebas
LISTA="$*"; [ -z "$LISTA" ] && LISTA="test_app_2a test_app_2b test_app_2c1 test_app_2c2 test_app_2c3 test_app_2e test_app_barra test_exportacion test_plantillas test_app_fudo test_app_recetas"
s0=$(date +%s); ok=0; total=0; malas=
for t in $LISTA; do
  t=${t%.py}; bash "$T/base/reset.sh"
  r=$("$PY" -u -X utf8 "$T/$t.py" "$C" < /dev/null 2>&1 | grep -E "FALLA|RESULTADO:|Traceback|Error:" | grep -v "RESULTADO FINAL")
  echo "$t: $r"
  n=$(echo "$r" | sed -n 's/.*RESULTADO: \([0-9]*\)\/\([0-9]*\).*/\1 \2/p')
  if [ -n "$n" ]; then set -- $n; ok=$((ok+$1)); total=$((total+$2)); [ "$1" = "$2" ] || malas="$malas $t"; else malas="$malas $t"; fi
done
echo "────────"; echo "TOTAL: $ok/$total verificaciones OK en $(( $(date +%s)-s0 )) s${malas:+ — revisar:$malas}"
[ -z "$malas" ]
