# What the tests need beyond `uv sync`, for a checkout on macOS or Linux.
#
#   devenv up -d      start a throwaway PostgreSQL 19 with pgvector
#   devenv shell      a shell whose variables point the tests at it
#   devenv processes down; rm -rf .devenv/state/postgres   stop it and forget its data
#
# The server listens on 127.0.0.1:15432, not 5432, so it never meets a machine's
# own PostgreSQL. Its `cognee` login is a superuser: the tests create and drop
# databases and the vector extension.
{
  pkgs,
  lib,
  config,
  ...
}:

let
  port = 15432;
  url = database: "postgresql+asyncpg://cognee:cognee@127.0.0.1:${toString port}/${database}";

  # tiktoken's encodings, fetched once by Nix with the sha256 tiktoken checks
  # (tiktoken_ext/openai_public.py) and named as its cache names them (the sha1
  # of the URL), so counting tokens never downloads them. cl100k_base is
  # cognee's fallback and the embedding models'; o200k_base the newer models'.
  tiktokenEncodings = pkgs.linkFarm "tiktoken-encodings" (
    map
      (encoding: {
        name = builtins.hashString "sha1" encoding.url;
        path = pkgs.fetchurl encoding;
      })
      [
        {
          url = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken";
          sha256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7";
        }
        {
          url = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken";
          sha256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d";
        }
      ]
  );

  # Hugging Face tokenizers the unit tests load, each file fetched at a fixed
  # commit and checked by sha256. Cognee asks for `main`; the shell's cache
  # points `main` at these commits, so an offline run (HF_HUB_OFFLINE=1) counts
  # with them.
  hfTokenizers = [
    {
      # examples/guides/local_ollama_example.py (test_ollama_validation.py)
      repo = "nomic-ai/nomic-embed-text-v1.5";
      rev = "e9b6763023c676ca8431644204f50c2b100d9aab";
      files = {
        "tokenizer.json" = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66";
        "tokenizer_config.json" = "d7e0000bcc80134debd2222220427e6bf5fa20a669f40a0d0d1409cc18e0a9bc";
      };
    }
  ];

  # Links one repo's files into a Hugging Face hub cache, leaving the cache
  # writable so an online run can still download other models into it.
  seedTokenizer =
    tokenizer:
    let
      dir = "$HF_HUB_CACHE/models--${lib.replaceStrings [ "/" ] [ "--" ] tokenizer.repo}";
      snapshot = "${dir}/snapshots/${tokenizer.rev}";
    in
    ''
      mkdir -p "${dir}/refs" "${snapshot}"
      printf %s ${tokenizer.rev} > "${dir}/refs/main"
    ''
    + lib.concatStrings (
      lib.mapAttrsToList (file: sha256: ''
        ln -sfn ${
          pkgs.fetchurl {
            url = "https://huggingface.co/${tokenizer.repo}/resolve/${tokenizer.rev}/${file}";
            inherit sha256;
          }
        } "${snapshot}/${file}"
      '') tokenizer.files
    );
in
{
  # psycopg2 (the postgres extra) builds from source and needs pg_config.
  packages = [ pkgs.libpq.pg_config ];

  enterShell = lib.concatMapStrings seedTokenizer hfTokenizers;

  env = {
    # cognee/tests/utils/environment.py (TEST_POSTGRES) and the integration tests.
    TEST_POSTGRES_HOST = "127.0.0.1";
    TEST_POSTGRES_PORT = toString port;
    # The live pgvector integration tests (cognee/tests/integration/test_pgvector_*_live.py).
    TEST_PGVECTOR_URL = url "cognee_db";
    TIKTOKEN_CACHE_DIR = "${tiktokenEncodings}";
    # Seeded by enterShell with hfTokenizers.
    HF_HUB_CACHE = "${config.devenv.state}/huggingface/hub";
  }
  // lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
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
