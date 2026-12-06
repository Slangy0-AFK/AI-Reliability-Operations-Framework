# Contributing

Contributions should preserve the local-first, provider-independent design and must not imply security or performance guarantees unsupported by tests and measurements.

## Development

1. Use Python 3.10 or later.
2. Install an editable checkout: `python -m pip install -e .`.
3. Run `python -m unittest discover -s tests -v`.
4. Add focused tests for new behavior and failure paths.
5. Update documentation and limitations when behavior changes.

The runtime package currently has no mandatory third-party dependencies. Keep optional integrations optional and keep secrets/test data out of commits.

## Pull requests

Describe the behavior changed, compatibility impact, test commands and results, security implications, and any unverified capability. Never mark an evaluation as passed unless it ran successfully.
