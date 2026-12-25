#!/usr/bin/env bash
# Smoke test for the cnpg-postgresql image: boots the server the way the
# memory-db Cluster will (pg_textsearch preloaded), creates both extensions,
# builds a bm25 and an hnsw index, and runs one query on each.
#
#   containers/cnpg-postgresql/test.sh <image-ref>
#
# ENGINE picks the container CLI (default docker). The container gets NO mount
# and NO network: everything it needs is in the image, and that is part of
# what is tested. It runs as the image's own USER (26), as CNPG runs it.
#
# The CNPG image has no docker-library entrypoint (no POSTGRES_PASSWORD, no
# auto-initdb), so the script does initdb and pg_ctl itself.
set -euo pipefail

image=${1:?usage: test.sh <image-ref>}
engine=${ENGINE:-docker}

"$engine" run --rm -i --network none --entrypoint /bin/bash "$image" -s <<'INNER'
set -euo pipefail
export PGDATA=/tmp/pgdata PGHOST=/tmp PGUSER=postgres PGDATABASE=postgres
export PGOPTIONS="-c client_min_messages=warning"

[ "$(id -u)" = 26 ] || { echo "FAIL: runs as uid $(id -u), want 26"; exit 1; }

initdb --auth=trust --username=postgres >/dev/null
pg_ctl -w -l /tmp/pg.log \
  -o "-c listen_addresses='' -c unix_socket_directories=/tmp -c shared_preload_libraries=pg_textsearch" \
  start >/dev/null || { cat /tmp/pg.log; exit 1; }

q() { psql -v ON_ERROR_STOP=1 -XAtq -c "$1"; }

q "CREATE EXTENSION vector"
q "CREATE EXTENSION pg_textsearch"
echo "extensions: $(q "SELECT string_agg(extname || ' ' || extversion, ', ' ORDER BY extname) FROM pg_extension WHERE extname IN ('vector','pg_textsearch')")"

q "CREATE TABLE docs (id int PRIMARY KEY, content text NOT NULL, embedding vector(3) NOT NULL)"
q "INSERT INTO docs VALUES
     (1, 'postgres stores memories with bm25 ranking', '[1,0,0]'),
     (2, 'valkey caches hot keys for the gateway',     '[0,1,0]'),
     (3, 'nats carries events between modules',        '[0,0,1]')"
q "CREATE INDEX docs_bm25 ON docs USING bm25 (content) WITH (text_config = 'english')"
q "CREATE INDEX docs_hnsw ON docs USING hnsw (embedding vector_l2_ops)"

top=$(q "SELECT id FROM docs ORDER BY content <@> to_bm25query('bm25 memories', 'docs_bm25') LIMIT 1")
[ "$top" = 1 ] || { echo "FAIL: bm25 top hit is '$top', want 1"; exit 1; }
echo "bm25 query: top hit id=$top"

near=$(q "SET enable_seqscan = off; SELECT id FROM docs ORDER BY embedding <-> '[0,0.9,0.1]' LIMIT 1")
[ "$near" = 2 ] || { echo "FAIL: vector nearest is '$near', want 2"; exit 1; }
echo "vector query: nearest id=$near"

pg_ctl -w stop -m fast >/dev/null
echo "PASS"
INNER
