# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Python SDK for the Smartling REST APIs, published to PyPI as `SmartlingApiSdk`. Zero runtime dependencies: HTTP is done with `urllib`, and the code still carries Python 2 compatibility branches (`isPython3`).

## Commands

There is no build or lint setup. Tests use nose-style test classes (`nose.tools.assert_equal`, `setUp`). The original `nose` package is broken on Python 3.10+ (`collections.Callable`), so use the drop-in fork `pynose`:

```
pip install pynose
cd test
nosetests -e Import test_*.py                                        # offline unit tests
nosetests test_AuthClient.py:test_AuthClient.test_normal_refresh     # single test
nosetests testStrings.py                                             # live integration test
```

- `test/test_*.py` (with underscore) are offline unit tests that mock `httpClient.getHttpResponseAndStatus` or `api.command`. They are safe to run any time. The exception is `test_Import.py`, which uploads to the live v1 API (hence `-e Import`).
- `test/test<Api>.py` (no underscore) are **integration tests against the real Smartling API**. They create and delete data and need credentials in env: `SL_USER_IDENTIFIER`, `SL_USER_SECRET`, `SL_PROJECT_ID`, optional `SL_ACCOUNT_UID`/`SL_LOCALE`. Suites whose `testdata` sets `testEnvironment = 'stg'` (all except Jobs and Estimates) read `SL_USER_IDENTIFIER_STG`/`SL_USER_SECRET_STG` and hit `api.stg.smartling.net`.
- `test/testApiChanges.py` downloads the live OpenAPI spec, regenerates every API and example in memory, and fails on any diff against the committed files. It must run from `test/`.
- `test/testFAPI.py` and `test/test_Import.py` exercise the obsolete v1 file API. `test/testFapiV2.py` is a hand-written live test of the generated `FilesApi`.
- `internal/longrun_auth_stg.py` is a manual, long-running staging check of token refresh under real traffic. It is not part of the suite.

Tests and examples use `sys.path` entries relative to the current directory (`'../'`), so run them from inside `test/` (unit tests also work from the repo root).

## Architecture

### Class layering

`FileApiBase` → `ApiV2` → generated `smartlingApiSdk/api/<Name>Api.py` classes (`JobsApi`, `FilesApi`, `StringsApi`, ...).

- `HttpClient`: `urllib`-based transport. Every request goes through `HostGuard`: Smartling hosts only unless `allowExternalHosts=True` (then resolved once, non-public addresses refused, connection pinned to the checked address), redirects never followed, a fresh opener per request. Encodes list query params as `key[]=v` (Files API requires the brackets). Multipart goes through `MultipartPostHandler`. Returns `(data, status, headers)`.
- `FileApiBase`: the three request styles every generated method calls: `command` (query/form), `commandJson` (JSON body), `uploadMultipart` (files). `filterOutDefaults` **drops falsy params** (except bools and `namespace`) before sending, which is why generated methods can default every optional arg to `''`/`0`/`[]`.
- `ApiV2`: picks host from `env` (`'prod'` → `api.smartling.com`, `'stg'` → `api.stg.smartling.net`), injects the Bearer token via `AuthClient`, and owns `UrlV2Helper`, which substitutes `{projectId}` from the instance and other `{placeholders}` from kwargs (joining lists with commas).
- `AuthClient`: authenticate/refresh token lifecycle. Identifiers containing `@smartling.com` use `/authenticate/user`. It re-authenticates instead of refreshing when the refresh fails or the refreshed token is session-capped (`refreshExpiresIn < sessionCapThreshold`).
- `ApiResponse`: parses the JSON envelope `{"response": {"code", "data", ...}}` into attributes (`response.code`, `response.data.items`, where `data` is a `Data` dict-to-attribute wrapper). Every API method returns `(response, status)`. Non-JSON responses (file downloads) come back as raw bytes.
- `Settings`: global class attributes (timeout, user agent, log path). With `Settings.printToLogfile` (default on), constructing any API object replaces `sys.stdout`/`sys.stderr` with a `Logger` that tees into `smartling-api-sdk-python.log` in the cwd.
- `FileApiV2`, `ProjectsApiV2`, `Smartling*ApiV2`, `Obsolete*`: legacy classes kept for backward compatibility. The V2 ones raise "outdated" in `__init__`. New work goes into the generated APIs.

### Code generation (most important)

`smartlingApiSdk/api/*.py`, `smartlingApiSdk/example/<Name>Example.py` and `test/test<Name>.py` are **generated files**. Do not hand-edit them; `testApiChanges` will flag the drift. To change them:

1. Change the generator in `builder/` (`ApiSource.py` for per-API patching, `Method.py`/`Parameters.py` for method and parameter rendering, `ExampleData.py` for the example/test templates) and/or the per-API test data in `testdata/<Name>TestData.py`.
2. Regenerate from `builder/` (output paths are relative): `cd builder && python ApiBuilder.py`. This fetches `https://api-reference.smartling.com/swagger.json`, writes `openapi3.json` (gitignored), and rebuilds all eight APIs (`ApiBuilder("<OpenAPI tag>").build().buildExample().buildTest()`).

Key generator details:
- Methods are selected by OpenAPI **tag** (`"Jobs"`, `"Job Batches V2"`, `"Account & Projects"`, ...). The class name is the tag without spaces and `&`.
- `projectId`/shared `$ref` `projectUid` path params are dropped from signatures and come from the instance. Request style is chosen per operation (multipart → `uploadMultipart`, JSON POST/PUT → `commandJson`, otherwise `command`).
- Spec quirks are handled in `ApiSource.py`: `patchMethods` (forces some Strings GETs to POST+JSON, default namespace), `SKIPPED_OPERATIONS` (spec duplicates), `LEGACY_ALIASES` (hand-written backward-compatible wrappers appended to a generated class, such as `FilesApi.downloadTranslatedFileSingleLocale`). Operations with unsupported schemas (`oneOf` bodies) raise `UnsupportedSchema` and are skipped with a stderr note.
- `testdata/<Name>TestData.py` drives example and test generation: `testsOrder` (call sequence; methods not listed are emitted as "not covered by tests"), `testDecorators` (`TestData(fields, pre, post, customTestCheck)` where `Code('...')` emits a raw expression and `post` lines capture values like `self.processUid` for later calls), `imports`, `extraInitializations`, `tearDown`, `testEnvironment`.
- Hand-written examples: `FilesSimpleExample`, `MultipleAccountsExample`, `MultipleProjectsExample`.

## Releases

Bump `smartlingApiSdk/version.py` (also used in the User-Agent and the `client_lib_id` directive) and add a dated entry at the top of `changes.txt`. Commits and PR titles are prefixed with the Jira key (`RPS-12345. ...`).
