# Publishing version 0.2.0

The package build, metadata checks, unit tests, evaluation command, and demo are
run by GitHub Actions. The publishing workflow is
`.github/workflows/publish.yml`.

## One-time PyPI trusted publisher setup

In the PyPI account that owns the project, open **Publishing** and add a trusted
publisher with these exact values:

- PyPI project: `ai-reliability-operations-framework`
- Owner: `Slangy0-AFK`
- Repository: `AI-Reliability-Operations-Framework`
- Workflow filename: `publish.yml`
- GitHub environment: `pypi`

For a project that has not been created on PyPI yet, use PyPI's pending
publisher option with the same values. This reserves the publishing identity
for the first trusted upload.

## Release

1. Confirm the trusted publisher entry is saved on PyPI.
2. Create a GitHub release from tag `v0.2.0`.
3. GitHub Actions runs the Python 3.10 and 3.12 tests.
4. The workflow builds the wheel and source distribution and checks both with
   Twine.
5. After successful checks, the publish job uploads the distributions through
   PyPI Trusted Publishing (OIDC).

The workflow can also be started manually from **Actions → Publish Python
package → Run workflow** after the PyPI publisher and `pypi` environment are
configured.

## Verify the release

After the publish job succeeds, verify the release at:

https://pypi.org/project/ai-reliability-operations-framework/0.2.0/

Then install it in a clean environment:

```sh
python -m pip install --upgrade ai-reliability-operations-framework==0.2.0
python -c "import ai_reliability; print(ai_reliability.__version__)"
```
