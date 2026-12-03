# Third-party notices

netbox-planning bundles the frontend libraries below so it works without
internet access. Versions and SHA-256 digests are pinned in
[`tools/vendor.lock.json`](tools/vendor.lock.json); the files live under
`netbox_planning/static/netbox_planning/vendor/`.

| Library | Version | Licence | Status |
|---|---|---|---|
| FullCalendar (standard bundle, `fullcalendar`) | 6.1.22 | MIT | vendored (M4): `vendor/fullcalendar/index.global.min.js`, `LICENSE.md` |
| FullCalendar locales (`@fullcalendar/core`, `locales-all.global.min.js`) | 6.1.22 | MIT | vendored (M4): `vendor/fullcalendar/locales-all.global.min.js` |
| Preact (compiled into the FullCalendar standard bundle; `@fullcalendar/core` depends on `preact ~10.12.1`) | 10.12.x | MIT | included in `index.global.min.js` |
| SortableJS (`sortablejs`) | 1.15.7 | MIT | vendored (M3): `vendor/sortablejs/Sortable.min.js`, `LICENSE` |

FullCalendar premium plugins (e.g. resource timeline) are not used: they
are not MIT-licensed.

Danbyte (Apache-2.0) is credited in [`NOTICE`](NOTICE).

## FullCalendar

Copied verbatim from `package/LICENSE.md` of `fullcalendar-6.1.22.tgz`
(also shipped as `vendor/fullcalendar/LICENSE.md`).

```
MIT License

Copyright (c) 2021 Adam Shaw

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## Preact

Copied verbatim from `package/LICENSE` of `preact-10.12.1.tgz` (npm
registry; integrity verified against the registry's sha512).

```
The MIT License (MIT)

Copyright (c) 2015-present Jason Miller

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## SortableJS

Copied verbatim from `package/LICENSE` of `sortablejs-1.15.7.tgz`
(also shipped as `vendor/sortablejs/LICENSE`).

```
MIT License

Copyright (c) 2019 All contributors to Sortable

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
