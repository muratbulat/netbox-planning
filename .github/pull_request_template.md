## Change summary

Describe the user-visible and operational impact.

## Checklist

- [ ] Tests added or updated and run inside NetBox.
- [ ] Documentation and CHANGELOG updated.
- [ ] Migration reviewed, if applicable (`makemigrations --check` clean).
- [ ] Permissions: every new queryset uses `.restrict(user, action)`.
- [ ] Vendored assets: lock file and THIRD_PARTY_NOTICES updated, if applicable.
- [ ] Security and secret handling reviewed.
- [ ] Parity matrix / architecture docs updated if behaviour changed.
