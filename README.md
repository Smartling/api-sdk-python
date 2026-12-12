[Smartling File Translation API](https://api-reference.smartling.com/)
=================

This repository contains the Python SDK for accessing the Smartling Translation API.

Smartling is cloud-based software and translation services solution prioritizes process automation and intelligent collaboration.
The Smartling File Translation API allows developers to seamlessly internationalize their website 
or application by automating the translation and integration of content.
Developers can upload resource files and download the translated file(s) in a locale of their choosing.
There are options allowing to use professional translation, community translation or machine translation.

For a full description of the Smartling File Translation API, please read File API section of the docs at: https://api-reference.smartling.com/
This SDK covers several of Smartling APIs, one class per API in `smartlingApiSdk/api`:

| API                | Class                 |
|--------------------|-----------------------|
| Jobs               | `JobsApi`             |
| Job Batches V2     | `JobBatchesV2Api`     |
| Strings            | `StringsApi`          |
| Context            | `ContextApi`          |
| Estimates          | `EstimatesApi`        |
| Account & Projects | `AccountProjectsApi`  |
| Files              | `FilesApi`            |
| Tags               | `TagsApi`             |

Quick start
-----------

Install from PyPI:

```
pip install SmartlingApiSdk
```

or clone the repo: `git clone git@github.com:Smartling/api-sdk-python.git`.

Set your credentials as environment variables (or set them in `smartlingApiSdk/Credentials.py`):

```
export SL_USER_IDENTIFIER=******************************
export SL_USER_SECRET=*******************************************************
export SL_PROJECT_ID=*******

# optional
export SL_ACCOUNT_UID=*******   # required only for account-level calls such as listing projects
export SL_LOCALE=**-**
```

Every API call returns a `(response, status)` tuple:

```python
from smartlingApiSdk.api.JobsApi import JobsApi

jobs_api = JobsApi(userIdentifier, userSecret, projectId)  # add env='stg' for staging
response, status = jobs_api.getJobsByProject(limit=10)
print(status, response.code, response.data.totalCount)
```

There are quite extensive examples in `smartlingApiSdk/example`; each API has its own example covering almost every API call.

You can start with Strings API example:

```python
from smartlingApiSdk.example.StringsExample import example
example()
```

or try other examples:

```python
from smartlingApiSdk.example.FilesSimpleExample import example
from smartlingApiSdk.example.FilesExample import example
from smartlingApiSdk.example.AccountProjectsExample import example
from smartlingApiSdk.example.ContextExample import example
from smartlingApiSdk.example.EstimatesExample import example
from smartlingApiSdk.example.JobsExample import example
from smartlingApiSdk.example.JobBatchesV2Example import example
from smartlingApiSdk.example.TagsExample import example
from smartlingApiSdk.example.MultipleAccountsExample import example
from smartlingApiSdk.example.MultipleProjectsExample import example
```

Most examples run against staging (`env='stg'`) and read `SL_USER_IDENTIFIER_STG` / `SL_USER_SECRET_STG`
instead of the production variables. See `TROUBLESHOOTING.txt` for credential and connection errors.

Tests
-----

Tests use the nose runner. The original `nose` package does not work on Python 3.10+, so install
the drop-in fork `pynose`:

```
pip install pynose
cd test
nosetests -e Import test_*.py   # offline unit tests, no credentials needed
nosetests test_AuthClient.py:test_AuthClient.test_normal_refresh   # a single test
nosetests testStrings.py        # integration test against the live API
```

`test/test*.py` files without an underscore (`testJobs.py`, `testFiles.py`, ...) and `test_Import.py` are
integration tests: they call the real Smartling API, create and delete data, and need the credentials above.

Low-level HttpClient
--------------------

`smartlingApiSdk.HttpClient.HttpClient` connects only to Smartling hosts (`smartling.com`, `smartling.net` and their
subdomains) and never follows redirects: a 3xx response is returned to the caller. Never give it a host taken from
a request or other caller input. To call another host, pass `allowExternalHosts=True`: the host is then resolved once,
refused if any of its addresses is not public (private, loopback, link-local, cloud metadata, ...), and the connection
is pinned to the checked address. A failed check raises `HostNotAllowed` before any network traffic.

Regenerating the API
--------------------

The modules in `smartlingApiSdk/api`, the examples and the integration tests are generated from
the public OpenAPI spec (https://api-reference.smartling.com/swagger.json) by the code in `builder/`,
with test inputs and call order taken from `testdata/<Api>TestData.py`. Don't edit the generated files
by hand: change the builder or the test data and regenerate:

```
cd builder
python ApiBuilder.py
```

`test/testApiChanges.py` rebuilds every API from the live spec and fails if the result differs
from the committed files.

Versioning
----------

For transparency and insight into our release cycle, and for striving to maintain backward compatibility, the File Translation API SDK will be maintained under the Semantic Versioning guidelines as much as possible.

Releases will be numbered with the follow format:

`<major>.<minor>.<patch>`

And constructed with the following guidelines:

* Breaking backward compatibility bumps the major
* New additions without breaking backward compatibility bumps the minor
* Bug fixes and misc changes bump the patch

For more information on SemVer, please visit http://semver.org/.


Bug tracker
-----------

Have a bug? Please create an issue here on GitHub!

https://github.com/Smartling/api-sdk-python/issues


Authors
-------

Anatoly Artamonov
* https://github.com/anatolija
* aartamonov@smartling.com

Alex Koval
* https://github.com/junky
* akoval@smartling.com

Greg Jones
* http://github.com/jones-smartling
* gjones@smartling.com


Copyright and license
---------------------

Copyright 2012-2025 Smartling, Inc.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this work except in compliance with the License.
You may obtain a copy of the License in the LICENSE file, or at:

   http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
