# Contributing

Thanks for your interest. The project is pre-alpha: the architecture in
[`docs/architecture/`](docs/architecture/) is the plan of record, and
changes to it are discussed in an issue first.

- Development setup and tests: [`docs/development.md`](docs/development.md).
- Keep business rules in services and model validation. Restrict querysets by user and action.
- Use supported NetBox extension points and test changes on `dev`. Run `just lint` before committing.
- Security issues: see [`SECURITY.md`](SECURITY.md); do not open public issues.

Pull requests need green CI (lint, package, NetBox compatibility,
security), tests for new behaviour, and a CHANGELOG entry. By contributing
you agree that your contribution is licensed under the Apache License 2.0.
