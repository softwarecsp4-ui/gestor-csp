# Crea desde cero el contenedor de Postgres de prueba y le aplica los .sql dados, en orden.
# uso: fresh.sh <archivo.sql>...      (PG=nombre_contenedor, NOREST=1 para no levantar PostgREST)
export MSYS_NO_PATHCONV=1
NAME=${PG:-csp_pg_test}
docker rm -f csp_rest "$NAME" >/dev/null 2>&1; docker network create csp_net >/dev/null 2>&1
docker run -d --rm --name "$NAME" --network csp_net -e POSTGRES_PASSWORD=test postgres:15-alpine >/dev/null
for i in $(seq 1 30); do docker exec "$NAME" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done; sleep 2
for f in "$@"; do
  b=$(basename "$f" | tr ' ' '_')
  docker cp "$f" "$NAME:/tmp/$b"
  docker exec "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q -f "/tmp/$b" >/dev/null 2>"${TMPDIR:-/tmp}/csp_err.txt" \
    || { echo "FALLO $b"; head -5 "${TMPDIR:-/tmp}/csp_err.txt"; }
done
if [ -z "$NOREST" ]; then
  docker run -d --rm --name csp_rest --network csp_net -p 53000:3000 \
    -e PGRST_DB_URI="postgres://authenticator:authpw@$NAME:5432/postgres" -e PGRST_DB_SCHEMAS=public \
    -e PGRST_DB_ANON_ROLE=anon -e PGRST_DB_CHANNEL_ENABLED=true \
    -e PGRST_JWT_SECRET="secreto-de-prueba-local-de-32-caracteres-min" postgrest/postgrest:v12.2.3 >/dev/null
  sleep 4
fi
