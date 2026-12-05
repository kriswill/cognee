# What the tests need beyond `uv sync`, for a checkout on macOS or Linux.
#
#   devenv up -d      start a throwaway PostgreSQL 19 with pgvector
#   devenv shell      a shell whose variables point the tests at it
#   devenv processes down; rm -rf .devenv/state/postgres   stop it and forget its data
#
# The server listens on 127.0.0.1:15432, not 5432, so it never meets a machine's
# own PostgreSQL. Its `cognee` login is a superuser: the tests create and drop
# databases and the vector extension.
{ pkgs, lib, ... }:

let
  port = 15432;
  url = database: "postgresql+asyncpg://cognee:cognee@127.0.0.1:${toString port}/${database}";
in
{
  # psycopg2 (the postgres extra) builds from source and needs pg_config.
  packages = [ pkgs.libpq.pg_config ];

  env = {
    # cognee/tests/utils/environment.py (TEST_POSTGRES) and the integration tests.
    TEST_POSTGRES_HOST = "127.0.0.1";
    TEST_POSTGRES_PORT = toString port;
    # The live pgvector integration tests (cognee/tests/integration/test_pgvector_*_live.py).
    TEST_PGVECTOR_URL = url "cognee_db";
  }
  // lib.optionalAttrs pkgs.stdenv.isDarwin {
    # ladybug's macOS wheel loads OpenSSL 3 from Homebrew's /opt/homebrew/opt/openssl@3;
    # psycopg2's build links it too.
    DYLD_FALLBACK_LIBRARY_PATH = "${pkgs.openssl.out}/lib";
    LDFLAGS = "-L${pkgs.openssl.out}/lib";
  };

  services.postgres = {
    enable = true;
    package = pkgs.postgresql_19;
    extensions = extensions: [ extensions.pgvector ];
    listen_addresses = "127.0.0.1";
    inherit port;
    initialScript = ''
      CREATE ROLE cognee WITH LOGIN SUPERUSER PASSWORD 'cognee';
      CREATE DATABASE cognee_db OWNER cognee;
      \c cognee_db
      CREATE EXTENSION IF NOT EXISTS vector;
    '';
  };
}
