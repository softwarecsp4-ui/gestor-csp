# Base de prueba (Docker, solo local; claves ficticias).
# uso: reset.sh          → deja la base como recién creada (clona la plantilla csp_tpl en ~2 s)
#      reset.sh build    → arma la plantilla desde cero: esquema base + datos de prueba + migraciones rev5…rev14
export MSYS_NO_PATHCONV=1
B="$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })"
M="$B/../../Evidencia Supabase/Scripts SQL"
NAME=csp_pg_test
if [ "$1" = build ]; then
  NOREST=1 bash "$B/fresh.sh" "$B/00c_stub_sin_default.sql" "$B/esquema_base_rev4.sql" "$B/05_maestros.sql" \
    "$B/06_extra.sql" "$B/10_fudo.sql" "$M/migracion_rev5_recepcion_por_linea.sql" "$M/migracion_rev6_catalogos.sql" \
    "$M/migracion_rev7_importador.sql" "$M/migracion_rev8_edicion.sql" "$M/migracion_rev9_dashboard_stock.sql" \
    "$M/migracion_rev10_fudo.sql" "$M/migracion_rev11_recetas.sql" "$M/migracion_rev12_datastudio.sql" "$M/migracion_rev13_limpieza.sql" \
    "$M/migracion_rev14_rendimiento_stock.sql"
  docker exec $NAME psql -U postgres -d template1 -qc "CREATE DATABASE csp_tpl TEMPLATE postgres" || exit 1
else
  docker rm -f csp_rest >/dev/null 2>&1
  docker exec $NAME psql -U postgres -d template1 -qc "DROP DATABASE postgres WITH (FORCE)" \
    -c "CREATE DATABASE postgres TEMPLATE csp_tpl" >/dev/null || exit 1
fi
docker run -d --rm --name csp_rest --network csp_net -p 53000:3000 \
  -e PGRST_DB_URI=postgres://authenticator:authpw@$NAME:5432/postgres -e PGRST_DB_SCHEMAS=public \
  -e PGRST_DB_ANON_ROLE=anon -e PGRST_DB_CHANNEL_ENABLED=true \
  -e PGRST_JWT_SECRET=secreto-de-prueba-local-de-32-caracteres-min postgrest/postgrest:v12.2.3 >/dev/null
for i in $(seq 1 40); do curl -s -o /dev/null http://127.0.0.1:53000/ && break; sleep 0.25; done
