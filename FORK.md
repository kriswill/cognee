# kriswill/cognee

A fork of [topoteretes/cognee](https://github.com/topoteretes/cognee) that
carries fixes and features a self-hosted server needs before upstream ships
them. It is what mini runs (the dotfiles repository pins it in
`flakes/cognee/pyproject.toml`). This file is the fork's own; upstream has no
copy of it, so it never conflicts when `custom` moves to a new upstream release.

## Branches

| Branch | What it is | How it changes |
| --- | --- | --- |
| `main` | An exact mirror of upstream `main`. | Only by syncing with upstream (`gh repo sync kriswill/cognee -b main`). No commits of our own. |
| `custom` | The default branch: upstream's latest release tag plus our commits, in a straight line. | Our commits land here, each with its tests. When upstream releases, `custom` is rebuilt on the new tag (below) and force-pushed; every earlier release stays reachable through its tag. |
| topic branches (`fix/…`, `feat/…`) | Work in progress, when it needs a branch at all. | Rebased onto `custom` and fast-forwarded in, then deleted. |

## Releases

- **Tag:** `v<upstream version>+custom.<n>`, annotated, on `custom`: the first
  is `v1.6.11+custom.1`. `n` counts up from 1 for each upstream version and
  starts again at 1 on the next.
- **GitHub release:** one per tag, titled `cognee <upstream version>+custom.<n>`,
  marked Latest, with the changes since the previous release (or since the
  upstream tag, for `+custom.1`) as its notes. The same notes go under
  Changelog below.
- **Package version:** stays upstream's (`1.6.18`). `/health` reports it, and
  the self-hosted dashboard looks up upstream's release notes by it, which a
  local version label would break. The tag and the deployment's pin say which
  fork release is running.
- **Consumers pin the tag:** `cognee = { git = "https://github.com/kriswill/cognee.git", tag = "v1.6.18+custom.1" }`;
  `uv.lock` records the commit, so a moved tag cannot change a build.

## Tests

`pytest cognee/tests/unit` needs no LLM key, no service, no network and no
state from an earlier run:

- A test whose extra or service is missing skips with the reason (see
  `cognee/tests/README.md`).
- A test that stores text but is not about vectors embeds it with the
  `stand_in_embeddings` fixture (`cognee/tests/utils/stand_in_embeddings.py`):
  deterministic vectors, no model.
- Each run gets its own system, data and cache roots in a temporary
  directory (`cognee/tests/utils/run_roots.py`), unless the environment sets
  them. A test that needs roots of its own takes them from `scratch_path()`,
  never a fixed directory in the repository, and the unit conftest puts the
  run's roots back after any test or module that moved them. The package-local
  defaults and the fixed `cognee/tests/.cognee_system/test_*` directories
  carried one run's leftovers into the next.
- The variables a developer's `.env` sets (cognee loads `COGNEE_ENV_FILE` or a
  project `.env` when it is imported) are removed again before the tests run.

Tests that need PostgreSQL take it from `TEST_POSTGRES_HOST`, `_PORT`, `_USER`
and `_PASSWORD` (`cognee/tests/utils/environment.py`; CI's service by
default), and the live pgvector tests from `TEST_PGVECTOR_URL`. `devenv up -d`
starts a throwaway PostgreSQL 19 with pgvector on 127.0.0.1:15432, and `devenv
shell` sets those variables, plus the OpenSSL and `pg_config` a macOS checkout
needs to load ladybug and build psycopg2 (`devenv.nix`). Its data lives in
`.devenv/state/postgres`; delete it for a fresh server.

The shell also points tiktoken (`TIKTOKEN_CACHE_DIR`) and Hugging Face
(`HF_HUB_CACHE`) at the encodings and tokenizers the unit tests count tokens
with, fetched once by Nix and pinned by sha256 (a Hugging Face file also by
its commit). A tokenizer a new test loads goes into `hfTokenizers` there. The
offline check runs the suite in `devenv shell` with `HF_HUB_OFFLINE=1`, an
empty `HOME`, and outbound :443 and :80 denied (on macOS, `sandbox-exec`
with `(allow default)(deny network-outbound (remote ip "*:443"))(deny
network-outbound (remote ip "*:80"))`); anything that still downloads fails.

Ladybug 0.22.3's macOS wheel loads its JSON extension at run time, and in
a fresh home the first graph query downloaded it. The fork commits the
official macOS arm64 binary at
`cognee_db_workers/ladybug_extensions/v0.22.0/osx_arm64/`, where the loader
looks before it would download (upstream fills that directory only at
release time). The file also ships in the package built from a tag, so
mini's server loads it from disk too.
`test_vendored_json_extension.py` checks the bytes against the official
artifact's sha256, and checks that the installed ladybug still asks for that
directory. When a ladybug bump changes the directory, replace the file
(`https://extension.ladybugdb.com/<version>/osx_arm64/json/libjson.lbug_extension`),
its `.gitignore` exception and the test's constants together.

## Cutting a release

1. Run the unit suite on `custom`'s head: `pytest cognee/tests/unit`, the
   fast lane above. Anything that fails must fail the same way on the
   previous release.
2. Add the release's section to Changelog below and commit it.
3. Tag and publish:
   `git tag -a v1.6.18+custom.<n> -m "cognee 1.6.18+custom.<n>"`, push `custom`
   and the tag, then
   `gh release create v1.6.18+custom.<n> --latest --title "cognee 1.6.18+custom.<n>" --notes-file <section>`.

## Moving to a new upstream release

1. `gh repo sync kriswill/cognee -b main`, then fetch upstream's tags.
2. Start a branch at the new tag and cherry-pick `custom`'s commits onto it,
   dropping any that upstream has taken. Resolve conflicts commit by commit.
   A clean pick can still leave the Alembic chain with two heads, when a new
   upstream revision follows the same revision as one of ours. Add a merge
   revision then; never re-parent ours, or a database already past it skips
   upstream's.
3. Run the unit suite as for a release, force-push the result to `custom`,
   and release it as `v<new version>+custom.1`.

## Changelog

### 1.6.18+custom.1

Based on upstream `v1.6.18`. It carries every change of `1.6.12+custom.1`
(below), rebuilt on the new tag. Upstream had taken none of them whole.

Moving to 1.6.18.
- Upstream's `a9c1e3f5b7d2` and `5c66d4335e22` (the memory revision store and
  its withdrawals, 1.6.17) follow `dc20c253a525`, as the fork's merge
  `225e8c8eb410` does. Merge revision `8f2b6d1c94ae` joins the two heads, so
  a database on `1.6.12+custom.1` gets the new tables.
- Upstream now has a per-item `importance_weight` in ingestion, and adding an
  item again sets its weight again (#5341). The fork keeps only the HTTP side,
  the `importance_weight` key of a part's `external_metadata`, and follows
  that rule: it used to keep the weight an item was first added with.
- Upstream moved the memory-only forget into `delete_data_memory`, which
  checks `delete` itself. The fork's exception, a key replacing a document it
  added, passes through it; every other caller is still checked.
- Upstream records a remember's add and cognify runs as started before the
  work begins. A background remember cancelled before its first step left them
  open, so the dataset read as processing until a restart; the fork closes
  them where it writes that remember's record.
- Upstream's early return for a close whose event loop is gone counts as
  "owner gone" in the fork's one-writer wait. It never applies to Ladybug
  workers, which close on threads of their own.

Build.
- `devenv.nix` uses `stdenv.hostPlatform.isDarwin` for the deprecated
  `stdenv.isDarwin`.

### 1.6.12+custom.1

Based on upstream `v1.6.12`. It carries every change of `1.6.11+custom.2`
(below), rebuilt on the new tag; upstream had taken none of them.

Moving to 1.6.12.
- Upstream's `dc20c253a525` (the refresh-token table) and the fork's
  `7a3c9e2f4b61` (a dataset's ontology) both follow `3cb1c5e71f26`, which
  left the chain with two heads. Merge revision `225e8c8eb410` joins them,
  so `upgrade head` applies whichever a database lacks: one on
  `1.6.11+custom.2` gets the refresh-token table, one on `1.6.12` the
  ontology columns (`bb85c3c20`).
- The token check's `load_token_user` now sits beside upstream's
  `password_fingerprint`, which access and refresh tokens share. Refresh
  tokens read their user in sessions of their own, so a request still holds
  at most one pooled connection.

Tests.
- The PostgreSQL the tests use is configurable (`TEST_POSTGRES_HOST`,
  `_PORT`, `_USER`, `_PASSWORD`); the two unit pgvector tests and the dlt
  integration test no longer hardcode localhost:5432 (`ee37ee5f9`).
  `devenv.nix` starts a throwaway PostgreSQL 19 with pgvector for them and
  for the live pgvector integration tests (`d63a82502`).
- The unit suite runs offline on a machine that never downloaded a
  tokenizer. 436 tests had fetched tiktoken's cl100k_base or a Hugging Face
  tokenizer; mini's earlier offline runs passed only because its temp
  directory held the tiktoken file. `devenv shell` now supplies them, fetched
  once by Nix and pinned by sha256 (`be0de0629`), and the Slack answer tests,
  which embed only incidentally, use the stand-in embedding engine
  (`ec75173d8`).

### 1.6.11+custom.2

Based on upstream `v1.6.11`, on top of `1.6.11+custom.1`.

Per-part settings over HTTP. Two keys of a part's `external_metadata` entry
on `POST /api/v1/remember` and `POST /api/v1/add` are the part's own
settings: they are lifted out of the metadata, so one request can carry
notes that differ in both.
- `importance_weight`, a number from 0 to 1 (422 otherwise), is stored on
  the item in place of the call's 0.5, so its chunks carry it into ranking
  exactly as the Python `add(importance_weight=...)` does. Like the Python
  argument, it applies when an item is first added: a re-add keeps the
  stored weight, which the item's chunks were built with. `GET
  /api/v1/datasets/{id}/data` lists each item's `importanceWeight`
  (`4f620623e`).
- `node_set`, a list of names (400 otherwise), is the part's own node sets,
  stored after the request's `node_set` without repeats. It was refused as
  reserved before (`bf2c40eb6`).

Recall.
- A pinned `CHUNKS` or `CHUNKS_LEXICAL` search returns raw chunks only: the
  skill gate adds no SKILLS lane to it, and the warm-up guard no longer
  replaces it with a readiness marker when the graph was never built or its
  last build failed, which returned no chunks from a store that had them.
  The partial-state marker during indexing stays (`89be98d35`).

Ladybug's JSON extension ships with the package. The official macOS arm64
binary the pinned ladybug asks for is committed where the loader looks
before it downloads, so a fresh home (mini's server, a test run) loads it
from disk instead of from extension.ladybugdb.com (`ecfcacd37`).

Tests. The unit suite no longer depends on the machine or on earlier runs:
per-run roots, no developer `.env`, roots put back after tests that move
them, a stand-in embedding engine where a test embeds only on the way, and
no files left in the repository (`239b64c70`); two tests stopped assuming
the machine's LLM key or pypdf release (`6fd651bbb`). With the network
blocked and an empty home, the suite went from 98 failures and 9 errors to
none.

### 1.6.11+custom.1

Based on upstream `v1.6.11`. Everything below is on top of it.

Database connections. A request now holds at most one pooled connection at
a time, and no connection is held idle across slow work.
- A cookie or Bearer request's token check reads the user in a session that
  closes at once (`93cfa42cd`). It used the request's session, held until the
  response was sent, while `get_authenticated_user` took a second
  connection. As many requests at once as the pool had connections
  deadlocked it until the pool timeout.
- `/health` answers from an in-memory record of recent statements and pool use
  instead of `SELECT 1` on a pooled connection; each component check has a
  5 s limit; `GET /health/live` touches nothing (`7f1fbc161`).
- Adding items with pinned data ids resolves them on the session `ingest_data`
  holds (`12656023b`); `create_dataset` checks for a legacy id on its own
  session (`3cf21ba21`); a ledger walk reads each page in its own session
  (`c94ed5cd2`); a write proposal holds no session across the external
  statement (`9be305177`); a dataset delete and the legacy-ledger check
  hold none across store and graph work (`a1836e9fb`, `23d74e389`).

Ontologies.
- A dataset can name the ontology its extraction uses: `PUT
  /api/v1/datasets/{id}/schema` takes `ontologyKey` (an ontology the caller
  uploaded); every write to the dataset that names no ontology uses it,
  whoever writes, improve's own cognify runs included. Revision
  `7a3c9e2f4b61` adds the two columns (`7eff443b1`).

Graph, improve and datasets.
- Ladybug writer ownership is serialized, so a graph-cache eviction cannot
  open a second writer (`fba781b04`).
- The global context index rewrites index nodes whose vector was never
  stored, which used to fail every later improve on the dataset
  (`294342d92`).
- A key may replace a document it added itself without `delete` on the
  dataset, and `update()` keeps the owner routing on its own permission
  lookup (`438ad5512`, `57ab7378a`).
- Every improve answers with its run's `operation_id`, and
  `GET /api/v1/improve/{operation_id}` reads the run's state (`652803cdd`).
- A dataset renamed away from a name no longer blocks creating a new dataset
  under it (`2994c83d9`).
- A background remember writes its activity record when its work ends, with
  its outcome and tokens (`941ca4079`).

Tests.
- The unit suite no longer depends on the machine's LLM key
  (`e90de5701`), and a test whose extra or service is missing skips with
  the reason instead of failing or stopping collection (`3e61b198a`).
