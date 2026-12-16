# NetBox extension points

Status: design reference. Every NetBox API that netbox-planning relies on,
checked against the source of **NetBox v4.7.6** (tag, Django 6.1.3, Python
≥ 3.12) in a local read-only checkout. Part A maps each plugin feature to
the extension point it uses; Part B lists the design consequences; the
appendix holds the verification notes with `path:line` citations at the
tag. The test suite also passes on v4.7.7; the citations were not re-checked
against it.

## Part A. Feature → extension point

| Plugin feature | NetBox extension point | Appendix § |
|---|---|---|
| Plugin registration, settings, version bounds | `PluginConfig` (`name`, `base_url="planning"`, `min_version="4.7.0"`, `max_version="4.7.99"`, `default_settings`, `required_settings`) | 1, 23 |
| Change log, journal, tags, custom fields, bookmarks, subscriptions, event rules on plugin models | `NetBoxModel` / `PrimaryModel` (`OwnerMixin` adds `owner`) and feature mixins, registered by `register_models()` | 2 |
| Links, impacts, planned-change targets | FK `contenttypes.ContentType` + `PositiveBigIntegerField` + `GenericForeignKey`; forms `GenericObjectChoiceField` + `GenericObjectFormMixin`; serializers `ContentTypeField` (with an `ObjectType` queryset), `GFKSerializerField`, `GenericObjectSerializer` | 3, 22 |
| Restricting selectable types to public models | `ObjectType.objects.public()` / `.with_feature()` | 22 |
| Attributed apply of planned changes | Inside requests: middleware `event_tracking` already active; `obj.snapshot()`, `_changelog_message`, `full_clean()`, `save()`. In jobs: `event_tracking(NetBoxFakeRequest(...))` | 4 |
| Journal notes on target and task | `extras.JournalEntry` (`assigned_object`, `kind`, `comments`, `created_by`) | 5 |
| Permission checks, constraints | `RestrictedQuerySet.restrict()`, `ObjectPermissionBackend.has_perm(user, perm, obj)` (evaluates the DB row), `ObjectPermissionRequiredMixin` | 6 |
| `approve` action on planned changes | `Meta.permissions` on the model → auto-registered action (≤ 30 chars), shown in the ObjectPermission form | 6 |
| Daily reminders, housekeeping | `@system_job(interval=JobIntervalChoices.INTERVAL_DAILY)` on a `JobRunner`, module imported in `ready()` | 7 |
| Deferred notification delivery, bulk apply | `JobRunner.enqueue()` on core queues (`default`/`low`) | 7 |
| Bell notifications | `extras.Notification` (`update_or_create` per object+user) | 8 |
| Planning event types for event rules | `EventType("netbox_planning.task_assigned", "Task assigned").register()`; events pushed into the pipeline by the plugin | 8, 17 |
| E-mail | Django `send_mail()` with the default connection (NetBox 4.7 configures `MAILERS`) | 8 |
| Object-page alerts, buttons, maintenance panel | `PluginTemplateExtension` (`models=[...]`, `alerts()`, `buttons()`, `right_page()`) | 9 |
| *Tasks* / *Planned changes* tabs on core models | `register_model_view(Model, name, path=...)` + `ViewTab(label, badge, permission, weight)` + `ObjectChildrenView` | 9 |
| My tasks widget | `DashboardWidget` + `@register_widget`, module imported in `ready()` | 10 |
| Global search | `SearchIndex` + `search_indexes` resource | 11 |
| Menu | `PluginMenu`, `PluginMenuItem(permissions=...)`, `PluginMenuButton` | 12 |
| REST | `NetBoxModelViewSet`, `NetBoxModelSerializer` (`brief_fields`), `NetBoxRouter`, `@action` | 13 |
| GraphQL | `graphql_schema` resource, `NetBoxObjectType`, strawberry-django filters | 14 |
| Lists, forms, filters, tables, detail pages | `NetBoxModelFilterSet`, `NetBoxModelForm`, `NetBoxModelFilterSetForm`, `NetBoxModelImportForm`, `NetBoxModelBulkEditForm`, `NetBoxTable` + columns, generic views, declarative layouts in `netbox/ui/` | 15 |
| Custom validators on targets during apply | `full_clean()` runs `CUSTOM_VALIDATORS` | 16 |
| Webhooks on plugin model changes | Automatic for `EventRulesMixin` models | 17 |
| netbox-branching coexistence | Core exposes no branching hooks; only `request_processors` and `DATABASE_ROUTERS` | 18 |
| Vendored JS/CSS, HTMX partials | Plugin `static/`; template blocks `head` and `javascript`; bundled htmx 2.0.11, TomSelect 2.7.0, Bootstrap 5.3.9, Tabler 1.4.0, flatpickr; no CSP/nonce; `request.htmx` | 19 |
| Per-user timezone, notification opt-outs | `user_preferences` resource → `plugins.netbox_planning.<name>`; read with `request.user.config.get()` | 20 |
| iCal authentication | Plugin feed-token model (core `TokenAuthentication` reads only the `Authorization` header; v1 tokens deprecated) | 21 |

## Part B. Design consequences

These findings changed or confirmed the architecture:

1. **Jobs are not change-logged by default.** `core/signals.py` records
   `ObjectChange` only while a request context is active, and
   `JobRunner.handle()` creates none. Any job that writes (bulk apply,
   reminders that touch rows) wraps its work in
   `event_tracking(NetBoxFakeRequest({...}))` with every attribute that
   `copy_safe_request()` reads (`id`, `user`, `META`, `COOKIES`, `GET`,
   `POST`, `FILES`, `method`, `path`, `path_info`). Implemented once in
   `netbox_planning.utils.context.system_request(user)`.
2. **Apply uses the full NetBox write path.** `snapshot()` → set fields via
   the target's REST serializer → `full_clean()` (so `CUSTOM_VALIDATORS`
   run) → `save()`; `_changelog_message` names the task.
3. **Post-write permission check works inside the transaction.**
   `has_perm(user, perm, obj)` evaluates constraints against the database
   row, so the check after `save()` and before commit sees the new values
   (the same technique NetBox's generic edit views use).
4. **REST custom actions need their own permission mapping.** NetBox
   restricts a `POST @action` as `add` by default. `approve`, `apply`,
   `cancel` and `move` declare explicit permission classes (pattern:
   core's `TokenSyncPermission`).
5. **Generic FKs point to `ContentType`.** Data model updated accordingly;
   type choices are limited with `ObjectType.objects.public()`.
6. **No per-user timezone in core.** The plugin registers a `timezone`
   user preference (choices from `zoneinfo`), defaulting to `TIME_ZONE`;
   stored datetimes stay UTC.
7. **Notifications are one row per (object, user).** A newer planning event
   on the same task replaces the earlier bell entry (`update_or_create`,
   `read=None`). E-mail is the plugin's job; it uses `send_mail()` only,
   because NetBox 4.7 configures Django `MAILERS` and an explicit backend
   raises `RuntimeError`.
8. **Custom event types do not fire by themselves.** Registering
   `EventType`s makes them selectable in event rules; the plugin must push
   matching events into the events pipeline when they happen.
9. **Use plain strings for `EventType.text` and widget titles at 4.7.6.**
   Lazy translations break there (fixed after the tag in 3e130246c).
10. **`ready()` must import `jobs` and `widgets`.** PluginConfig has no
    resource for them.
11. **Tabs on core models are supported** with `register_model_view` from
    the plugin (plugin URLs are imported before core URL resolution).
12. **`head()` template extensions fire only for global extensions.**
    Page-specific JS/CSS is therefore loaded from the plugin's own
    templates (`{% block javascript %}`), not injected into core pages.
13. **Minimum system-job granularity is one minute; daily jobs run 1440
    minutes after the previous run**, not at a fixed clock time. The
    reminder job checks a "last sent per user per day" marker so each user
    gets at most one reminder per local day.
14. **Version bounds `4.7.0`–`4.7.99`.** GraphQL type extension points,
    pluggable event-rule actions and ltree models are 4.7-only; the
    related plugins (branching, change-control, maintenance-device) use
    the same bounds.

---

## Appendix. Verification notes at v4.7.6

The notes below were produced by reading the tag with `git show` and
`git grep` only; nothing in the NetBox checkout was modified. Citations
are `path:line` at `v4.7.6`; `netbox/` is the Django project directory.


Relevant HEAD-only changes (v4.7.6..HEAD) found:
- `netbox/netbox/events.py`: `EventType.text` may be a lazy `Promise`; `__str__`/`get_event_text()` now `str()` it (commit 3e130246c, #23790).
- `netbox/extras/dashboard/widgets.py`: widget title `force_str()`-ed so lazy `default_title` can be stored in JSON (same commit).
- `netbox/utilities/request.py` + `netbox/netbox/jobs.py`: `apply_request_processors(request, propagate_abort=False)`; request processors may raise `AbortRequest` (1f632698e, #23754).
- `netbox/core/signals.py`: `handle_deleted_object` now honours `using=` and uses `force_update=True` when nulling FKs (#23766).
- `netbox/netbox/plugins/{urls,utils,views}.py`: new `get_plugin_app_config()`; API root fixed for dotted plugin paths (#23738).
- `requirements.txt`: `rq==2.12.0` -> `rq==3.0.1` (#23658).

---

### A1. PluginConfig attributes
**Status: VERIFIED at v4.7.6** — `netbox/netbox/plugins/__init__.py`

Class `PluginConfig(AppConfig)` at `__init__.py:54`. Attributes (lines 58-101):

| attr | default | line |
|---|---|---|
| `author`, `author_email`, `description`, `version`, `release_track` | `''` | 59-63 |
| `base_url` | `None` (falls back to `app.label`) | 66 |
| `min_version`, `max_version` | `None` | 69-70 |
| `default_settings` | `{}` | 73 |
| `required_settings` | `[]` | 76 |
| `middleware` | `[]` | 79 |
| `queues` | `[]` | 82 |
| `django_apps` | `[]` | 85 |
| `search_indexes`, `data_backends`, `event_rule_actions`, `graphql_schema`, `jinja_filters` | `None` | 88-92 |
| `graphql_type_extensions`, `graphql_filter_extensions` | `None` | 94-95 |
| `menu`, `menu_items` | `None` | 96-97 |
| `serializer_resolver` | `None` | 98 |
| `template_extensions`, `user_preferences` | `None` | 99-100 |
| `events_pipeline` | `[]` | 101 |

Method `get_jinja_context()` (103) — extra vars for ConfigTemplates.

`DEFAULT_RESOURCE_PATHS` (`__init__.py:35-47`), relative to plugin package:
```
search_indexes            -> search.indexes
data_backends             -> data_backends.backends
event_rule_actions        -> event_rules.event_rule_actions
graphql_schema            -> graphql.schema
graphql_type_extensions   -> graphql_extensions.type_extensions
graphql_filter_extensions -> graphql_extensions.filter_extensions
jinja_filters             -> jinja_env.filters
menu                      -> navigation.menu
menu_items                -> navigation.menu_items
template_extensions       -> template_content.template_extensions
user_preferences          -> preferences.preferences
```
`_load_resource()` (116-130): explicit attr = dotted path relative to `self.__module__`; default path returns None only if the
module itself is missing (nested ImportErrors propagate).

`ready()` (132-188): `register_models(*self.get_models())` (136), then search, data backends, event rule actions, jinja filters,
template extensions, menu, menu_items (registered under `self.verbose_name`, 167), GraphQL type/filter extensions, user
preferences (keyed by `plugin_name = self.name.rsplit('.',1)[-1]`, 138/177), serializer resolver.
GraphQL schemas are NOT loaded in `ready()`; `_load_plugin_graphql_schemas()` (224-239) runs at schema assembly
(`netbox/netbox/graphql/schema.py:30`).

`validate()` (190-221): min/max via `packaging.version` (max is inclusive, compared with `>`); required settings; applies defaults.
Incompatible plugin -> `warnings.warn` and skipped (`settings.py:990-993`), not a hard failure.

Settings-side handling (`netbox/netbox/settings.py`):
- plugin loop `965`; `django_apps` appended `1001-1021`; `middleware` extended `1028-1030` (appended AFTER core middleware).
- `queues`: must be a list (`1035`); registered as `"{plugin_name}.{queue}"` (`1037-1039`).
- `events_pipeline`: list/tuple appended to `EVENTS_PIPELINE` (`1041-1046`).
- URLs: `plugins/urls.py:18-37` — `<plugin>.urls.urlpatterns` mounted at `/plugins/<base_url>/` (namespace `plugins:<label>`),
  `<plugin>.api.urls.urlpatterns` at `/api/plugins/<base_url>/` (namespace `plugins-api:<label>-api`).
- Helpers: `get_plugin_config(plugin_name, parameter, default=None)` (`plugins/utils.py:29`), `get_installed_plugins()` (13).

Gotchas
- No `dashboard_widgets`, `system_jobs`, `event_types` resources: import such modules yourself in `ready()` (see 7, 8, 10).
- `ready()` override must call `super().ready()`.
- Do not import core GraphQL modules from `graphql_extensions` modules (see 14).

---

### A2. NetBoxModel and mixins; feature registration
**Status: VERIFIED at v4.7.6** — `netbox/netbox/models/__init__.py`, `netbox/netbox/models/features.py`, `netbox/netbox/models/mixins.py`

Base classes (`models/__init__.py`):
- `NetBoxFeatureSet` (28-54) = Bookmarks, ChangeLogging, Cloning, CustomFields, CustomLinks, CustomValidation, ExportTemplates,
  Journaling, Notifications, Tags, EventRules. Provides `docs_url` and `get_absolute_url()` (48-50):
  `reverse(get_viewname(self), args=[self.pk])`.
- `BaseModel` (57-121): `objects = RestrictedQuerySet.as_manager()` (67); `clean()` validates every GenericForeignKey (86-117:
  both-or-neither ct/fk, target exists, sets GFK attr); coerces '' -> None on nullable unique CharFields.
- `ChangeLoggedModel` (124) = ChangeLogging + CustomValidation + EventRules + BaseModel (ancillary models).
- `NetBoxModel(NetBoxFeatureSet, BaseModel)` (134) — "Suitable for use by plugins".
- `PrimaryModel(OwnerMixin, NetBoxModel)` (147): + `description`, `comments`, `owner`.
- `NestedGroupModelMixin` (165), `NestedGroupModel` (195, MPTT, **deprecated**, docstring 196-201), `NestedLtreeGroupModel` (231, ltree, preferred).
- `OrganizationalModel(OwnerMixin, NetBoxModel)` (265): name/slug/description/comments, ordering name.
- `AdminModel` (302): no change logging/journal/tags/custom fields.

`OwnerMixin` exists: `netbox/netbox/models/mixins.py:15` — FK `users.Owner`, `on_delete=PROTECT`, nullable (19-25). `users.Owner` at
`netbox/users/models/owners.py:36`.

Feature mixins (`features.py`, `__all__` 31-52):
| mixin | line | what it adds |
|---|---|---|
| `ChangeLoggingMixin(DeleteMixin)` | 61 | `created`, `last_updated`; `changelog_message` ctor kwarg -> `_changelog_message` (81-84); `serialize_object()` 86; `snapshot()` 96; `snapshot_from_db()` 108; `to_objectchange(action)` 123 |
| `CloningMixin` | 151 | `clone()` using `Meta`/`clone_fields` |
| `CustomFieldsMixin` | 211 | `custom_field_data`, `cf`, `get_custom_fields()` |
| `CustomLinksMixin` | 375 | marker |
| `CustomValidationMixin` | 383 | `clean()` sends `post_clean` (390-398) -> CUSTOM_VALIDATORS |
| `ExportTemplatesMixin` | 401 | marker |
| `ImageAttachmentsMixin` | 409 | GenericRelation `images` (object_type/object_id) — NOT in NetBoxModel |
| `ContactsMixin` | 423 | GenericRelation `contacts`, `get_contacts()` — NOT in NetBoxModel |
| `BookmarksMixin` | 459 | GenericRelation `bookmarks` |
| `NotificationsMixin` | 473 | GenericRelation `subscriptions` |
| `JobsMixin` | 512 | GenericRelation `jobs`; must precede DeleteMixin in MRO (doc 514-519) — NOT in NetBoxModel |
| `JournalingMixin` | 548 | GenericRelation `journal_entries` (assigned_object_type/_id) |
| `TagsMixin` | 563 | `tags` (NetBoxTaggableManagerField, related_name `%(app_label)s_%(class)s_tagged+`) |
| `EventRulesMixin` | 581 | marker |
| `SyncedDataMixin` | 589 | data_source/data_file sync |

Feature registration: `register_model_feature(name, func)` (`netbox/netbox/utils.py:32`); core features registered at
`features.py:748-762` (bookmarks, change_logging, cloning, contacts, custom_fields, custom_links, custom_validation, event_rules,
export_templates, image_attachments, jobs, journaling, notifications, synced_data, tags). Stored in `registry['model_features']`.
`get_model_features(model)` 777, `has_feature(model_or_ct, feature)` 786 (reads `ObjectType.features` from DB unless a plain
ContentType is passed), `model_is_public(model)` 765 (core apps or PluginConfig apps, unless `_netbox_private = True`).

`register_models(*models)` (813-861) — called automatically by `PluginConfig.ready()`:
- auto-registers feature views: `contacts`, `journal`, `changelog`, `jobs`, `image-attachments`, `sync` (829-852), as
  `register_model_view(model, '<name>', kwargs={'model': model})('netbox.views.generic.Object...View')`.
- auto-registers custom permission actions from `Meta.permissions` (854-861) -> `registry['model_actions']`.

`get_absolute_url` expectation: `get_viewname()` (`utilities/views.py:298-324`) -> `plugins:<app_label>:<model_name>`; so the plugin
must expose a URL named `<model_name>` (e.g. `register_model_view(Task)` with default name `''` + `get_model_urls()`).

Gotchas
- `ObjectType.features`/`public` are persisted by the `post_migrate` handler (`core/signals.py:58-82`) or on first
  `get_for_model()` creation; adding/changing a mixin or a custom feature requires `manage.py migrate` to refresh the row.
- `NestedGroupModel` (MPTT) is deprecated in 4.7 — use `NestedLtreeGroupModel` if hierarchy is needed (e.g. nested boards).
- `JobsMixin`/`ContactsMixin`/`ImageAttachmentsMixin` must be added explicitly (list `JobsMixin` before `NetBoxModel`).

---

### A3. Generic foreign key conventions
**Status: VERIFIED at v4.7.6**

Model side (core convention: FK to `contenttypes.ContentType` + `PositiveBigIntegerField` + `GenericForeignKey`):
- `JournalEntry.assigned_object_type/assigned_object_id/assigned_object` — `netbox/extras/models/models.py:975-983`.
- `Notification.object_type/object_id/object` — `netbox/extras/models/notifications.py:53-61`; same in `Subscription` (205-209).
- `ObjectChange.changed_object_type/_id`, `related_object_type/_id` — `netbox/core/models/change_logging.py:54-78`.
- Feature GenericRelations use `object_type`/`object_id` (e.g. `features.py:413-417`).
- `BaseModel.clean()` validates GFK pairs (`models/__init__.py:93-117`).

Forms:
- `GenericObjectChoiceField(content_type_queryset=..., query_params=None, selector=False, gfk_name=None, hx_method='get',
  hx_include_id='form_fields', hx_target_id=None, **kwargs)` — `netbox/utilities/forms/fields/generic.py:18,43-79`
  (MultiValueField: HTMXSelect content type + APISelect object). Cleaned value = model instance.
- `GenericObjectFormMixin` — `netbox/utilities/forms/mixins.py:175`: seeds initial from GFK, assigns cleaned object back. If
  `hx_target_id` is set, form must declare `FieldSet(..., html_id=<same>)` (warning at 207-215).
- Usage example: `CircuitTerminationForm(GenericObjectFormMixin, NetBoxModelForm)` with
  `termination = GenericObjectChoiceField(content_type_queryset=ContentType.objects.filter(...), selector=True,
  hx_target_id='circuit-termination')` — `netbox/circuits/forms/model_forms.py:202-224`.
- `ContentTypeChoiceField` / `ContentTypeMultipleChoiceField` — `netbox/utilities/forms/fields/content_types.py:25,32`.
- `CSVContentTypeField` — `netbox/utilities/forms/fields/csv.py:118`.

Serializers:
- `ContentTypeField(RelatedField)` — `netbox/netbox/api/fields.py:105`; `'<app_label>.<model>'` string; lookup scoped to the field's
  queryset (117-118).
- `GFKSerializerField(allow_missing_serializer=False)` — `netbox/netbox/api/gfk_fields.py:13`; nested (brief) serializer of target.
- `GenericObjectSerializer` — `netbox/netbox/api/serializers/generic.py:16` (`object_type`, `object_id`, read-only `object`;
  `to_internal_value` returns the instance).
- Pattern: `JournalEntrySerializer` — `assigned_object_type = ContentTypeField(queryset=ObjectType.objects.all())`,
  `assigned_object = GFKSerializerField(read_only=True, allow_missing_serializer=True)`, `validate()` checks existence —
  `netbox/extras/api/serializers_/journaling.py:17-62`.
- There is no `ObjectTypeField`; `ContentTypeField` is used with an `ObjectType` queryset.

GraphQL: `ContentTypeType` (`netbox/netbox/graphql/types.py:214`). (GFK unions are per-type in core; not a generic helper.)

Gotchas
- Plugin "impacted objects"/"planned change targets" should follow the same shape; restrict selectable types with
  `ObjectType.objects.public()` (see 22). Object selector `queryset` is permission-restricted via `restrict_form_fields()` (generic.py:89-99).

---

### A4. Change logging
**Status: VERIFIED at v4.7.6** (HEAD: delete handler tweaks only)

- Model: `ObjectChange` — `netbox/core/models/change_logging.py:20`; fields `time`, `user`, `user_name`, `request_id`, `action`,
  `changed_object_*`, `related_object_*`, `object_repr`, `message` (max 200), `prechange_data`, `postchange_data` (26-100);
  `has_changes` (149), `diff()` (204).
- Context vars: `current_request`, `events_queue`, `query_cache` — `netbox/netbox/context.py:10-12`.
- `event_tracking(request)` context manager — `netbox/netbox/context_managers.py:9-34`, registered via
  `@register_request_processor` (`netbox/netbox/utils.py:61-67`, `registry['request_processors']`). Sets the 3 context vars,
  flushes events only on success.
- Applied for every HTTP request by `CoreMiddleware` (`netbox/netbox/middleware.py:64-76`): sets `request.id = uuid4()` then
  `with apply_request_processors(request)` (`netbox/utilities/request.py:135-146`).
- Signal handlers (`netbox/core/signals.py`):
  - `snapshot_unsnapshotted_object` pre_save (93-103): if a request is active and no `_prechange_snapshot`, snapshot from DB.
  - `handle_changed_object` post_save/m2m_changed (106-187): bails if `current_request.get() is None` (117-119); builds
    `instance.to_objectchange(action)`, sets `user=request.user`, `request_id=request.id`, saves if `has_changes`; then
    `enqueue_event(...)`.
  - `handle_deleted_object` pre_delete (190+): PROTECTION_RULES, ObjectChange for delete, event.
- `ChangeLoggingMixin.snapshot()` (`features.py:96`), `to_objectchange(action)` (123-147), `_changelog_message` -> ObjectChange.message (139).

Applying a change to another (core) object with attribution, inside a request (plugin view / API view):
```python
obj = Device.objects.restrict(request.user, 'change').get(pk=pk)  # already inside event_tracking via middleware
obj.snapshot()
obj.status = 'planned'
obj._changelog_message = 'Applied planned change #42'
obj.full_clean()      # runs CustomValidationMixin -> CUSTOM_VALIDATORS
obj.save()
```
Outside a request (RQ job / system job): there is NO request context in `JobRunner.handle()` (`netbox/netbox/jobs.py:110-165`),
so nothing is change-logged unless you enter `event_tracking` yourself with a picklable fake request:
```python
from netbox.context_managers import event_tracking
from utilities.request import NetBoxFakeRequest   # utilities/request.py:29
req = NetBoxFakeRequest({'id': uuid.uuid4(), 'user': user, 'META': {}, 'COOKIES': {}, 'GET': QueryDict(),
                         'POST': QueryDict(), 'FILES': MultiValueDict(), 'method': 'POST', 'path': '', 'path_info': ''})
with transaction.atomic(), event_tracking(req):
    ...
```
Precedent: `ScriptJob` enters every request processor with the (copied) request (`netbox/extras/jobs.py:398-403`);
`AsyncViewJob` uses `apply_request_processors(request)` (`netbox/netbox/jobs.py:288-293`).

Gotchas
- `copy_safe_request()` (`utilities/request.py:46-79`) is called by webhook/script actions on `event_context['request']`
  (`extras/event_rules.py:50-53,86-87`) and reads `META, COOKIES, POST, GET, user, method, path, path_info, id` — the fake request
  needs all of them.
- If `snapshot()` is not called, pre_save reads a snapshot from DB and logs a warning (`features.py:108-121`).
- `CHANGELOG_SKIP_EMPTY_CHANGES` excludes `last_updated` from snapshots (`features.py:101-105,131-133`). For stale detection,
  store `obj.serialize_object()` at plan time and diff at apply time (same serializer used for changelog).
- HEAD only: request processors may raise `AbortRequest`; `apply_request_processors(..., propagate_abort=True)` in jobs.

---

### A5. Journal
**Status: VERIFIED at v4.7.6**

- `JournalEntry(CustomFieldsMixin, CustomLinksMixin, TagsMixin, ExportTemplatesMixin, ChangeLoggedModel)` —
  `netbox/extras/models/models.py:969`. Fields: `assigned_object_type` (FK ContentType, CASCADE) 975, `assigned_object_id` 979,
  `assigned_object` GFK 980, `created_by` (FK user, SET_NULL, nullable) 984, `kind` (max 30, default info) 990, `comments` 996.
  `clean()` requires `has_feature(assigned_object_type, 'journaling')` (1019-1026).
- `JournalEntryKindChoices` — `netbox/extras/choices.py:198`: `KIND_INFO='info'`, `KIND_SUCCESS='success'`, `KIND_WARNING='warning'`,
  `KIND_DANGER='danger'` (201-211).

Programmatic creation:
```python
JournalEntry(assigned_object=obj, created_by=user, kind=JournalEntryKindChoices.KIND_INFO,
             comments='Maintenance window MW-12 started').full_clean(); .save()
```
Gotcha: target model must be journaling-capable (all NetBoxModel subclasses are). JournalEntry is itself change-logged.

---

### A6. Permissions
**Status: VERIFIED at v4.7.6**

- `ObjectPermission` — `netbox/users/models/permissions.py:17`; `object_types` M2M ContentType (35), `actions`
  `ArrayField(CharField(max_length=30))` (39-42), `constraints` JSON (43-48); `get_registered_actions()` (91).
- Reserved actions `('view','add','change','delete')` — `netbox/users/constants.py:16`; `$user` token —
  `users/constants.py:11`.
- Custom actions: `ModelAction(name, help_text)` + `register_model_actions(model, actions)` —
  `netbox/utilities/permissions.py:21-61`; auto-registered from `Meta.permissions` in `register_models()` (`features.py:854-861`).
  ObjectPermission form renders registered actions as checkboxes and still has free-text "Additional actions"
  (`netbox/users/forms/model_forms.py:355-359,401-456`). So arbitrary action names are allowed (<=30 chars).
- `get_permission_for_model(model, action)` -> `'<app>.<action>_<model>'` (`utilities/permissions.py:64-74`);
  `resolve_permission()` uses `codename.rsplit('_', 1)` (77-92) so actions may contain underscores.
- `RestrictedQuerySet.restrict(user, action='view')` — `netbox/utilities/querysets.py:114-146` (superuser/exempt bypass; none()
  for anonymous/no perm; constraint filter as `pk__in` subquery).
- `ObjectPermissionBackend.has_perm(user, perm, obj=None)` — `netbox/netbox/authentication/__init__.py:115-163`; with `obj`, evaluates
  constraints against the **database** row (163).
- `ObjectPermissionRequiredMixin` (`netbox/utilities/views.py:106-153`; `additional_permissions`, restricts `self.queryset`);
  `ContentTypePermissionRequiredMixin` (70).
- API: `TokenPermissions(DjangoObjectPermissions)` — `netbox/netbox/api/authentication.py:129-173` (perms_map by HTTP method, token
  `write_enabled`); `TokenWritePermission` (176), `TokenSyncPermission` (190: maps POST to `sync_` perm — pattern for custom actions).

Usage: `user.has_perm('netbox_planning.apply_plannedchange', obj)`; `Task.objects.restrict(request.user, 'change')`.

Gotchas
- `has_perm(..., obj)` checks the DB state; check before mutating, or re-check post-save in a transaction (generic views do this).
- REST `BaseViewSet.initial()` restricts by HTTP method (`api/viewsets/__init__.py:31-39,94-107`): a POST `@action` is restricted with
  `add`. Override `permission_classes`/`initial` (see `TokenSyncPermission`) for custom actions like `apply`.
- When applying planned changes to arbitrary models, check `get_permission_for_model(target, 'change')` for the *target* object.

---

### A7. Background jobs
**Status: VERIFIED at v4.7.6** (HEAD: rq 3.0.1; AbortRequest handling in AsyncViewJob/AsyncAPIJob)

- `system_job(interval: int minutes)` decorator — `netbox/netbox/jobs.py:45-58` -> `registry['system_jobs'][cls] = {'interval': ...}`.
- `JobRunner(ABC)` — `jobs.py:74`; `class Meta: name`; `run(self, *args, **kwargs)` abstract (101); `handle()` (110-165,
  `JobFailed` -> failed status); `get_jobs(instance)` 217; `enqueue(*args, **kwargs)` 233 (passes through to `Job.enqueue`,
  don't pass `name`); `enqueue_once(instance=None, schedule_at=None, interval=None, ...)` 243-278 (advisory lock, idempotent).
- `Job.enqueue(func, instance=None, name='', user=None, schedule_at=None, interval=None, immediate=False, queue_name=None,
  notifications=None, **kwargs)` — `netbox/core/models/jobs.py:312-380`; RQ enqueue is deferred with `transaction.on_commit`.
- Queues: `RQ_QUEUE_HIGH/DEFAULT/LOW` (`netbox/netbox/constants.py:17-19`), `RQ_QUEUES` (`settings.py:904-912`), `QUEUE_MAPPINGS`
  (`settings.py:178`), `get_queue_for_model()` (`netbox/utilities/rqworker.py:64`).
- System jobs are scheduled when `manage.py rqworker` starts (`netbox/core/management/commands/rqworker.py:17-25`, `enqueue_once(**kwargs)`).
- `JobIntervalChoices` MINUTELY=1, HOURLY=60, DAILY=1440, WEEKLY=10080 (`netbox/core/choices.py:87-91`).

Plugin usage:
```python
@system_job(interval=JobIntervalChoices.INTERVAL_HOURLY)
class StaleCheckJob(JobRunner):
    class Meta: name = 'Planning stale check'
    def run(self, *args, **kwargs): ...
    # PluginConfig.ready(): from . import jobs  # noqa  (docs/plugins/development/background-jobs.md:119)
```
Gotchas
- No PluginConfig attribute for jobs — import the module in `ready()` or the worker never sees it.
- `rqworker` with no args listens only on `high, default, low` (`rqworker.py:7,31-36`); plugin queues (`"<plugin>.<q>"`) need an
  explicit worker argument — prefer core queues.
- JobRunner has no request context -> wrap changes in `event_tracking` (see 4). `self.job.user` is available.
- Minimum system-job granularity is 1 minute.

---

### A8. Notifications & event types
**Status: VERIFIED at v4.7.6** (HEAD: lazy `EventType.text` fixed)

Models (`netbox/extras/models/notifications.py`):
- `Notification(models.Model)` (35): `created`, `read` (nullable), `user` FK (related_name `notifications`), `object_type` FK
  ContentType, `object_id`, GFK `object`, `object_repr` (auto in save, 104-109), `event_type` CharField(max 50, choices from
  registry) (66-70). **UniqueConstraint (object_type, object_id, user)** (80-85). `clean()` requires `notifications` feature (95-102).
  `get_absolute_url()` -> `account:notifications`.
- `NotificationGroup(ChangeLoggedModel)` (123): users + groups; `members` (170); `notify(object_type, object_id, **kwargs)` uses
  `update_or_create` per member (178-189).
- `Subscription` (192): user subscriptions to objects.
- Automatic: `notify_object_changed` (`netbox/extras/signals.py:478-520`) — on update/delete of a NotificationsMixin object, replaces
  subscribers' notifications with `object_updated`/`object_deleted`. Not on create.
- EventRule action `NotificationAction` (`netbox/extras/event_rules.py:108-125`) — calls `NotificationGroup.notify(...)`.

Event types: `EventType(name, text, kind='info', destructive=False)` dataclass with `.register()` — `netbox/netbox/events.py:39-62`;
kinds `EVENT_TYPE_KIND_INFO/SUCCESS/WARNING/DANGER` (6-9); `get_event_type()`, `get_event_type_choices()` (23-36). Core types
registered in `netbox/core/apps.py:53-59` (`object_created`, `object_updated`, `object_deleted`, `job_started`, `job_completed`,
`job_failed`, `job_errored`; names in `netbox/core/events.py:12-20`). Plugins may register their own
(`docs/plugins/development/event-types.md`), e.g. `EventType('netbox_planning.task_assigned', 'Task assigned').register()` in `ready()`.

Programmatic notification:
```python
Notification.objects.update_or_create(
    object_type=ContentType.objects.get_for_model(task), object_id=task.pk, user=assignee,
    defaults={'event_type': 'task_assigned', 'read': None})   # save() fills object_repr
```
Email: **not part of core notifications.** Only `User.email_user()` -> `send_mail` (`netbox/users/models/users.py:199-201`);
`EMAIL` settings exist (`settings.py:142,482-483`). The plugin must send mail itself (e.g. from a job).
4.7 change (`docs/release-notes/version-4.7.md:284`): NetBox populates Django's `MAILERS` setting; `EMAIL_HOST`/`EMAIL_PORT`/... are
no longer defined and `get_connection()` with an explicit backend raises `RuntimeError` — use `send_mail()`/default connection only.
Plugin-registered event types appear in the EventRule add/edit/bulk-edit/import forms since #23652 (`version-4.7.md:35`).

Custom event-rule actions (new pluggable API): `EventRuleAction` base (`netbox/netbox/event_rules.py:30-139`; `slug` must match
`^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$` line 22), `register_event_rule_action()` (141); plugin resource `event_rules.event_rule_actions`.
Could be used for an "email" action.

Gotchas
- One notification per (object, user): a second event on the same task overwrites the first (use `update_or_create`, reset `read`).
- Custom event types only fire event rules if you push events into the pipeline yourself; core only enqueues object CRUD + job events.
  Event processing filters `EventRule.event_types__contains=[event_type]` (`extras/events.py:272-276`).
- `event_type` max 50 chars; registered names must be unique (`events.py:59-62` raises).
- v4.7.6: `EventType.__str__` returns `self.text` raw (56-57) — a `gettext_lazy` text breaks `str(event)`; at v4.7.6 pass a plain
  str (HEAD 3e130246c makes lazy safe; the 4.7.6 doc example uses `gettext_lazy`).

---

### A9. Template extensions & tabs on other models
**Status: VERIFIED at v4.7.6**

`PluginTemplateExtension` — `netbox/netbox/plugins/templates.py:9-114`:
- `models = None` (29) — list of `'<app_label>.<model_name>'`; None = all pages.
- `render(template_name, extra_context=None)` (34).
- Methods: `head()` 50, `navbar()` 57, `list_buttons()` 68, `buttons()` 80, `alerts()` 88, `left_page()` 95, `right_page()` 102,
  `full_width_page()` 109.
- Context passed: `object, request, settings, csrf_token, perms, config` (`netbox/utilities/templatetags/plugins.py:18-24,39`).
  Exceptions rendered as `ui/exception.html` (45-46).
- Registration keyed by label (`plugins/registration.py:49-75`); lookup uses `obj._meta.label_lower` (plugins.py:27-29).

Tabs on core models:
- `register_model_view(model, name='', path=None, detail=True, kwargs=None)` — `netbox/utilities/views.py:356-393`
  (`registry['views'][app_label][model_name]`); URL name `<app>:<model>_<name>`.
- `ViewTab(label, visible=None, badge=None, weight=1000, permission=None, hide_if_empty=False)` — `utilities/views.py:246-291`.
- `ObjectChildrenView` — `netbox/netbox/views/generic/object_views.py:91` (`child_model`, `table`, `filterset`, `filterset_form`,
  `get_children(request, parent)` 112, `prep_table_data()` 124; renders `generic/object_children.html` with
  `base_template = get_default_template(instance)` 171).

```python
@register_model_view(Device, name='planning', path='planning')
class DeviceTasksView(generic.ObjectChildrenView):
    queryset = Device.objects.all()
    child_model = Task; table = TaskTable; filterset = TaskFilterSet
    tab = ViewTab(label='Planning', badge=lambda obj: Task.objects.filter(...).count(),
                  permission='netbox_planning.view_task', hide_if_empty=True, weight=1500)
    def get_children(self, request, parent):
        return Task.objects.restrict(request.user, 'view').filter(...)
```
Yes, plugins can register views on core models: core URLconfs call `get_model_urls()` (`netbox/utilities/urls.py:12-50`) lazily, and
`netbox/netbox/urls.py:11` imports plugin URLs (and thus plugin views) before `include('dcim.urls')` (line 29) is evaluated.

Gotchas
- `head()` is only collected for global extensions: `plugin_head` passes `obj=None` (plugins.py:53-57), so a model-specific
  extension's `head()` never fires.
- The view module containing `@register_model_view` must be imported by `<plugin>/urls.py` (or `ready()`).
- `ViewTab.permission` gates display; the view itself still enforces `view_<parent model>` via `queryset`.

---

### A10. Dashboard widgets
**Status: VERIFIED at v4.7.6** (HEAD: lazy titles fixed)

- `DashboardWidget` — `netbox/extras/dashboard/widgets.py:103-167`: `description`, `default_title`, `default_config={}`, `width=4`,
  `height=3` (114-118); inner `ConfigForm(WidgetConfigForm)` (120); `__init__(id, title, color, config, width, height, x, y)` (126);
  `render(self, request)` must be overridden (146); `name` = `'<top_module>.<ClassName>'` (157-159).
- `WidgetConfigForm(forms.Form)` (99).
- `register_widget` decorator — `netbox/extras/dashboard/utils.py:19-27` (`registry['widgets']['<top_module>.<Class>']`);
  re-exported in widgets.py import (29).

```python
@register_widget
class MyTasksWidget(DashboardWidget):
    default_title = 'My tasks'; description = '...'; template_name = 'netbox_planning/widgets/my_tasks.html'
    class ConfigForm(WidgetConfigForm):
        max_items = forms.IntegerField(min_value=1, max_value=50, initial=10)
    def render(self, request):
        qs = Task.objects.restrict(request.user, 'view').filter(assignee=request.user)[:self.config.get('max_items', 10)]
        return render_to_string(self.template_name, {'tasks': qs})
```
Gotchas
- Import the widgets module in `ready()` (`docs/plugins/development/dashboard-widgets.md:52-56`); no PluginConfig resource.
- v4.7.6: `title` is stored in the user's dashboard JSON; a `gettext_lazy` `default_title` is not JSON-serializable at 4.7.6
  (fixed at HEAD by `force_str`). Use plain str at 4.7.6.
- Widget class name/module path is persisted in user configs — renaming breaks existing dashboards.
- `render()` must apply permissions itself.

---

### A11. Search
**Status: VERIFIED at v4.7.6** — `netbox/netbox/search/__init__.py`

- `SearchIndex` (30-131): `model`, `category`, `fields` (tuple of `(field_name, weight)`), `display_attrs` (41-44).
- `FieldTypes` (14), `LookupTypes` (22).
- `register_search(cls)` decorator (144-152) -> `registry['search']['<app>.<model>']`.
- Plugin: list `indexes = [TaskIndex, ...]` in `search.py` (`DEFAULT_RESOURCE_PATHS` -> `search.indexes`); `ready()` registers them.
  Example style: `netbox/extras/search.py:1-30` (weights 100 name, 500 description, 5000 comments).

---

### A12. Navigation
**Status: VERIFIED at v4.7.6** — `netbox/netbox/plugins/navigation.py`

- `PluginMenu(label, groups, icon_class=None)` (15-28); default icon `'mdi mdi-puzzle'`; `groups` = iterable of `(label, items)` tuples
  -> `MenuGroup` (`netbox/netbox/navigation/__init__.py:68`).
- `PluginMenuItem(link, link_text, auth_required=False, staff_only=False, permissions=None, buttons=None)` (31-70); `link` is a URL
  name reversed lazily; `url` settable.
- `PluginMenuButton(link, title, icon_class, color=None, permissions=None)` (73-104); color must be in `ButtonColorChoices`.
- Plugin `menu` -> own top-level menu (`netbox/netbox/navigation/menu.py:508-509`); `menu_items` -> grouped under shared
  "Plugins" menu with group label = `PluginConfig.verbose_name` (512-523; `plugins/__init__.py:167`).
- Icons: Material Design Icons (`@mdi/font` 7.4.47 in `netbox/project-static/package.json`), classes `mdi mdi-<name>`.

---

### A13. REST API
**Status: VERIFIED at v4.7.6**

- `NetBoxModelViewSet` — `netbox/netbox/api/viewsets/__init__.py:207-235`: ETag, `BackgroundOperationMixin`, `BulkCreate/BulkUpdate/
  BulkDestroyModelMixin`, `ObjectLockingMixin`, `ObjectValidationMixin`, CustomFields, ExportTemplates + DRF CRUD.
  `NetBoxReadOnlyModelViewSet` (196). `BaseViewSet` (86): permission restriction per HTTP method (94-107), `?brief=`, `?fields=`,
  `?omit=` (109-176), `field_prefetches` (92).
- `BulkUpdateModelMixin` `mixins.py:539`, `BulkDestroyModelMixin` 708; `BackgroundOperationMixin` 305 (`?background=true` -> 202 + Job).
- `NetBoxRouter(DefaultRouter)` — `netbox/netbox/api/routers.py:4-29` (list route maps PUT/PATCH/DELETE to bulk ops).
- Serializers: `NetBoxModelSerializer` (`api/serializers/features.py:174`, = ChangeLogMessage + Taggable + CustomField +
  Validated); `BaseModelSerializer(nested=False, fields=None, omit=None)` (`api/serializers/base.py:19-46`; `nested=True` uses
  `Meta.brief_fields`); `ValidatedModelSerializer.validate()` runs `full_clean()` on a copy (108-140+);
  `PrimaryModelSerializer`/`OrganizationalModelSerializer`/`NestedGroupModelSerializer` (`api/serializers/models.py:14-28`, add owner).
  `changelog_message` write field (`features.py:153-170`).
- `GenericObjectSerializer`, `ContentTypeField`, `GFKSerializerField` — see 3.
- Serializer discovery: `get_serializer_for_model()` imports `<app_label>.api.serializers.<Model>Serializer`
  (`netbox/utilities/api.py:53-88`) unless a `serializer_resolver` is registered. Used by events, GFK fields, nested reps.
- Pagination: `NetBoxPagination(LimitOffsetPagination)` offset or cursor (`start`) — `netbox/netbox/api/pagination.py:11-30`.
- Custom actions: standard DRF `@action`; core example `TokenSyncPermission` (`api/authentication.py:190-198`).

Gotchas
- Plugin package name must equal app label for the default serializer lookup (`f'{app_label}.api.serializers...'`).
- Missing serializer breaks event serialization (`extras/events.py:73-83`) and GFK nested rendering.
- POST custom actions get `add` restriction + `add_` TokenPermissions unless overridden.

---

### A14. GraphQL (strawberry)
**Status: VERIFIED at v4.7.6** (strawberry-graphql 0.341.2, strawberry-graphql-django 0.96.3 — `requirements.txt`)

- Plugin resource `graphql.schema` = list of `@strawberry.type` query classes; appended as bases of root `Query`
  (`netbox/netbox/graphql/schema.py:29-45`). Loaded at schema assembly, not in `ready()` (`plugins/__init__.py:224-239`;
  docs `graphql-api.md` note).
- Types: `register_type(model, **kwargs)` drop-in for `strawberry_django.type()` (`netbox/netbox/graphql/types.py:30-37`);
  bases `BaseObjectType` (67, restricts `view` in `get_queryset` 73-82), `ObjectType` (93), `PrimaryObjectType` (103),
  `OrganizationalObjectType` (117), `NestedLtreeGroupObjectType` (174), `NetBoxObjectType` (190).
- Filters: `register_filter(model, **kwargs)` drop-in for `strawberry_django.filter_type()` (`netbox/netbox/graphql/filters.py:26-33`);
  `BaseModelFilter` (37), `ChangeLoggedModelFilter` (41), `NetBoxModelFilter` (45), `NestedGroupModelFilter` (60),
  `OrganizationalModelFilter` (68), `PrimaryModelFilter` (76) — dataclass style with `strawberry_django.filter_field()` and lookups
  (`StrFilterLookup`, `ComparisonFilterLookup`).
- Core pattern (`netbox/circuits/graphql/types.py:35-41`, `schema.py`):
```python
@register_type(models.Task, fields='__all__', filters=TaskFilter, pagination=True)
class TaskType(PrimaryObjectType): ...
@strawberry.type(name="Query")
class PlanningQuery:
    task: TaskType = strawberry_django.field()
    task_list: list[TaskType] = strawberry_django.field()
schema = [PlanningQuery]
```
- New in 4.7: extend core types/filters via `graphql_extensions.type_extensions`/`filter_extensions` (mixins with `models = ['dcim.device']`),
  registered in `ready()`; must not import core GraphQL modules at import time; extensions strictly additive
  (`docs/plugins/development/graphql-api.md`; `plugins/registration.py:110-150`). Use `RestrictedPrefetch` for related resolvers.

Gotchas: query field names must be unique across all apps/plugins (prefix them). `get_graphql_type_for_model()` imports
`<app_label>.graphql.types.<Model>Type` (`utilities/api.py:91-100`).

---

### A15. Filtersets / forms / tables / views / UI layout
**Status: VERIFIED at v4.7.6**

Filtersets (`netbox/netbox/filtersets.py`): `BaseFilterSet` 59, `ChangeLoggedModelFilterSet` 307, `NetBoxModelFilterSet` 341
(custom fields, `search()`), `PrimaryModelFilterSet` 377, `OrganizationalModelFilterSet` 384, `NestedGroupModelFilterSet` 398.
(HEAD adds `__empty` lookup for every custom field filter — cosmetic.)

Forms (`netbox/netbox/forms/`): `NetBoxModelForm` (`model_forms.py:21`), `PrimaryModelForm` 119, `OrganizationalModelForm` 126;
`NetBoxModelFilterSetForm` (`filtersets.py:18`), `PrimaryModelFilterSetForm` 52; `NetBoxModelImportForm` (`bulk_import.py:23`),
`PrimaryModelImportForm` 109; `NetBoxModelBulkEditForm` (`bulk_edit.py:20`), `PrimaryModelBulkEditForm` 78.
Field helpers: `DynamicModelChoiceField`/`DynamicModelMultipleChoiceField` (`utilities/forms/fields/dynamic.py:206,220`).

Tables (`netbox/netbox/tables/`): `BaseTable` (`tables.py:40`), `NetBoxTable` 299, `PrimaryModelTable` 396,
`OrganizationalModelTable` 411. Columns (`columns.py`): `DateTimeColumn` 84, `ManyToManyColumn` 132, `TemplateColumn` 152,
`ToggleColumn` 189, `BooleanColumn` 221, `ActionsColumn` 256, `ChoiceFieldColumn` 372, `ContentTypeColumn` 402, `ColorColumn` 436,
`ColoredLabelColumn` 449, `TagColumn` 501, `MarkdownColumn` 797.

Generic views (`netbox/netbox/views/generic/`): `ObjectView` (`object_views.py:40`, attrs `layout`, `tab`, `actions` 51-53;
template defaults to `<app>/<model>.html` 58-66), `ObjectChildrenView` 91, `ObjectEditView` 183, `ObjectDeleteView` 377;
`ObjectListView` (`bulk_views.py:90`), `BulkCreateView` 269, `BulkImportView` 477, `BulkEditView` 802, `BulkRenameView` 1041,
`BulkDeleteView` 1189. Base: `BaseObjectView`/`BaseMultiObjectView` (`base.py:13,62`).

URL naming via `register_model_view` (see 9): list `register_model_view(Task, 'list', path='', detail=False)`, add
`(Task, 'add', detail=False)`, import/bulk_edit/bulk_delete `(detail=False)`, detail `(Task)`, edit/delete `(Task, 'edit')`;
`urls.py`: `path('tasks/', include(get_model_urls('netbox_planning', 'task', detail=False)))` and
`path('tasks/<int:pk>/', include(get_model_urls('netbox_planning', 'task')))` (`docs/plugins/development/views.md:89-107`).

Declarative UI (exists): `netbox/netbox/ui/` = `actions.py`, `attrs.py`, `breadcrumbs.py`, `layout.py`, `panels.py`, `utils.py`.
- `layout.Layout` (`layout.py:16`), `Row` 48, `Column` 68, `SimpleLayout(left_panels, right_panels, bottom_panels, breadcrumbs,
  root_breadcrumb=True)` 99-130 (auto-adds `PluginContentPanel('left_page'/'right_page'/...)`).
- `panels.py`: `Panel` 35, `ObjectPanel` 103, `ObjectAttributesPanel` 160, `OrganizationalObjectPanel` 218,
  `NestedGroupObjectPanel` 226, `CommentsPanel` 235, `JSONPanel` 257, `RelatedObjectsPanel` 287,
  `ObjectsTablePanel(model, filters=None, include_columns=None, exclude_columns=None)` 301-324 (HTMX-rendered), `TemplatePanel` 366,
  `TextCodePanel` 386, `PluginContentPanel(method)` 406, `ContextTablePanel` 423.
- Attributes (`ui/attrs.py`), e.g. `TextAttr`, `ChoiceAttr`, `DateTimeAttr`, `RelatedObjectAttr`, `GenericForeignKeyAttr`, `ColorAttr`
  (documented in `docs/plugins/development/ui-components.md`). Breadcrumbs new in 4.7.
- Layouts are only supported on `generic.ObjectView` subclasses (ui-components.md note).

---

### A16. Custom validation
**Status: VERIFIED at v4.7.6**

- `CustomValidationMixin.clean()` sends `post_clean` (`features.py:390-398`); receiver `run_save_validators`
  (`netbox/extras/signals.py:115-123`) loads `CUSTOM_VALIDATORS['<app>.<model>']` (case-insensitive) and calls `run_validators()`
  (`netbox/extras/utils.py:153+`, gets `current_request` for request-aware validators).
- `CustomValidator` — `netbox/extras/validators.py:63`; `validate(self, instance, request)` 167. Rules may be dicts, dotted paths or classes.
- `PROTECTION_RULES` evaluated on delete (`core/signals.py:198-205`).
- `ValidatedModelSerializer.validate()` calls model `full_clean()` (`api/serializers/base.py:108-140+`); generic edit views call
  `form.is_valid()` -> ModelForm `_post_clean` -> `full_clean`.

Gotchas: when the plugin applies planned changes programmatically, call `obj.full_clean()` before `save()` or CUSTOM_VALIDATORS
and model validation (incl. GFK checks) are skipped. Put plugin-model validation in `clean()` and call `super().clean()`.

---

### A17. Event rules / webhooks for plugin models
**Status: VERIFIED at v4.7.6**

- Plugin models inheriting `EventRulesMixin` (all NetBoxModel/ChangeLoggedModel) emit `object_created/updated/deleted` automatically
  via `handle_changed_object`/`handle_deleted_object` -> `enqueue_event()` (`core/signals.py:174-177`; `extras/events.py:109-163`;
  feature check 116-118). Only while a request context is active (see 4).
- Queue coalesces per object per request (`extras/events.py:130-142`), flushed by `event_tracking` on success
  (`context_managers.py:25-28`) via `flush_events()` -> each callable in `settings.EVENTS_PIPELINE` (`extras/events.py:286-296`).
- `EVENTS_PIPELINE` default `['extras.events.process_event_queue']` (`settings.py:144-146`, forced first at 960-962); plugins append
  with `PluginConfig.events_pipeline` (`settings.py:1041-1046`). Pipeline callable signature: `func(events: list[EventContext])`.
- `EventContext` keys: `object_type, object_id, object, event_type, snapshots, object_change_ids, request, user`, lazy `data`
  (`extras/events.py:20-70,144-153`).
- Webhook callbacks registry: `registry['webhook_callbacks']` (`netbox/extras/webhooks.py:30,72`).

Gotcha: a pipeline entry is a good hook for "notify on task change" without signals; but it only sees events of requests/jobs that
used `event_tracking`.

---

### A18. Branching hooks
**Status: VERIFIED at v4.7.6** (nothing branching-specific)

Core exposes no `supports_branching` flag or branching registry. What exists and is used by netbox-branching:
- `registry['request_processors']` + `register_request_processor` (`netbox/netbox/utils.py:61-67`; registry `netbox/netbox/registry.py:34`).
- `DATABASE_ROUTERS` config (`settings.py:114`).
- ObjectChange-based replay; comments reference branch replay (`core/signals.py:258-262`), search backend branch-schema awareness
  (`netbox/netbox/search/backends.py:125,389`).
- Legacy staged changes removed in 4.3 (`docs/release-notes/version-4.3.md:258`).
- Full registry keys (`registry.py:25-42`): counter_fields, data_backends, event_rule_actions, event_types, filtersets, model_actions,
  model_features, plugins, request_processors, search, serializer_resolvers, system_jobs, tables, views, webhook_callbacks, widgets.

Recommendation: keep plugin models plain NetBoxModel; netbox-branching will treat them like any change-logged model. Applying planned
changes under an active branch will write into the branch schema (router-based).

---

### A19. Static files, JS/CSS injection, frontend libs
**Status: VERIFIED at v4.7.6**

- Static: Django app-dir finder; `STATIC_URL=/<BASE_PATH>static/`, `STATIC_ROOT=<NETBOX_ROOT>/static` (`settings.py:623-634`).
  Plugin `netbox_planning/static/netbox_planning/...` served after `collectstatic`; use `{% static 'netbox_planning/x.js' %}`.
- Template blocks in `netbox/templates/base/base.html`: `title` (24), `head` (62, followed by `{% plugin_head %}` 63), `layout` (69),
  `javascript` (75). `base/layout.html`: `header` (101), `page` (123), `alerts` (128), `content` (132), `modals` (147), `footer` (154),
  `footer_links` (158). `generic/_base.html` extends `base/layout.html` and adds `page-header`, `title`, `subtitle`, `controls`,
  `control-buttons`, `tabs`. `generic/object.html`: `breadcrumbs` (34), `object_identifier`, `extra_controls` (82), `custom-links`.
  `generic/object_children.html` extends `{{ base_template }}`; blocks `table_controls`, `bulk_controls`, `bulk_extra_controls`.
- CSP/nonce: none configured — no CSP middleware or `nonce` in settings or base templates (`settings.py:532-546` middleware list).
  Inline `<script>` is used by core itself (`base.html:32-37`). (A deployment may add CSP at the web server.)
- Bundled libs (`netbox/project-static/package.json` dependencies): bootstrap 5.3.9, @tabler/core 1.4.0, htmx.org 2.0.11,
  tom-select 2.7.0, flatpickr 4.6.13, gridstack 14.1.1, @mdi/font 7.4.47, @popperjs/core 2.11.8, clipboard 2.0.11. Bundled into
  `netbox.js` (`src/index.ts` imports popper, bootstrap, htmx.org, tom-select). No calendar library.
- HTMX server side: `django_htmx.middleware.HtmxMiddleware` (`settings.py:542`) -> `request.htmx`; `{% django_htmx_script %}`
  (`base.html:59`); helpers `htmx_partial(request)`, `htmx_current_url()`, `htmx_maybe_redirect_current_page()`
  (`netbox/utilities/htmx.py:13-60`). Plugins can use `hx-get`/`hx-post` (CSRF token exposed as `window.CSRF_TOKEN`, base.html:36).

Gotchas: whether `window.htmx`/`window.bootstrap` globals exist depends on the ESM bundle — do not rely on them from plugin JS;
use `hx-*` attributes / data-bs attributes, or bundle your own libs (e.g. a calendar) under plugin static.

---

### A20. User preferences & timezone
**Status: VERIFIED at v4.7.6**

- `UserConfig` — `netbox/users/models/preferences.py:12`; `user` OneToOne related_name `config` (16-20); `data` JSON;
  `get(path, default=None)` dotted path, falls back to `DEFAULT_USER_PREFERENCES` (32-63); `set(path, value, commit=False)` (71);
  `clear()` (119). Created by signal on user creation (`netbox/users/signals.py:60-64`). Usage: `request.user.config.get('...')`.
- `UserPreference(label, choices, default=None, description='', coerce=..., warning='')` — `netbox/users/preferences.py:1-11`.
- Plugin preferences: `user_preferences` resource (dict name -> UserPreference) registered as
  `PREFERENCES['plugins.<plugin_name>.<name>']` (`netbox/netbox/preferences.py:107-115`; `plugins/registration.py:233-237`).
- Core preferences (`netbox/netbox/preferences.py:27-105`): `locale.language`, `ui.copilot_enabled`, `pagination.per_page`,
  `pagination.placement`, `ui.tables.striping`, `ui.measurement_system`, `data_format`, `csv_delimiter`. **No timezone.**
- Timezone: `TIME_ZONE` global (`settings.py:226`, default UTC), `USE_TZ=True` (612). No per-user timezone, no `timezone.activate`
  anywhere in core. `Site.time_zone` exists (`netbox/dcim/models/sites.py:225`, django-timezone-field).

- Kanban display options (UX review): stored under `plugins.netbox_planning.kanban` in `UserConfig.data` and
  written by the board's script with `PATCH` to `users-api:userconfig-list` (`/api/users/config/`), the endpoint
  NetBox's own table configuration uses (`utilities/templates/helpers/table_config_form.html:11`,
  `project-static/src/tableConfig.ts`). `UserConfigViewSet.patch` deep-merges the body into the caller's own
  config only (`netbox/users/api/views.py:114-142`, `IsAuthenticated`). Verified in the installed v4.7.7; the
  reference checkout at v4.7.6 was not available. Not a registered `UserPreference` (no form field needed).

Recommendation: register a `timezone` preference (`choices` from `zoneinfo.available_timezones()`) and activate it in plugin views /
iCal generation; store datetimes UTC.

---

### A21. API tokens; authenticating an iCal feed
**Status: VERIFIED at v4.7.6**

- `Token` — `netbox/users/models/tokens.py:28`; `version` (v1/v2), `user`, `description`, `created`, `expires`, `last_used`, `enabled`,
  `write_enabled`, `plaintext` (v1), `key` (v2), `pepper_id`, `hmac_digest`, `allowed_ips` (35-115). v2 requires `API_TOKEN_PEPPERS`
  (`clean()` 217-221; `settings.py:84,252-255`). `validate(token)` (283-302), `update_digest()` HMAC-SHA256 with pepper (272-281).
  `TOKEN_PREFIX = 'nbt_'` (`netbox/users/constants.py:19`). v1 deprecated since 4.6, removed in 5.0 (`docs/integrations/rest-api.md:865-866`).
- `TokenAuthentication` — `netbox/netbox/api/authentication.py:19-126`; reads only the `Authorization` header (`Token <t>` or
  `Bearer nbt_<key>.<token>`) (27-56); enforces allowed_ips, enabled, expiry; updates `last_used`.
- `TokenConditionalLoginRequiredMixin` (`utilities/views.py:55-67`) — authenticates by header only when `LOGIN_REQUIRED` and user anonymous.

For `?token=` in a plain Django view you would have to re-implement the lookup (parse key/plaintext, `Token.objects.get(version=2,
key=key)`, `token.validate(plaintext)`, check `enabled`, `is_expired`, `allowed_ips`).

Recommendation: do NOT put NetBox API tokens in iCal URLs (they grant full API rights of the user, end up in calendar clients/logs, and
cannot be scoped read-only per feed beyond `write_enabled`). Define a plugin `FeedToken` model: random secret (`secrets.token_urlsafe`),
store only a SHA-256/HMAC digest, per-user, optional scope (board/filters), revocable, `last_used`; feed view resolves the user and
applies `Task.objects.restrict(user, 'view')`. Mark the model `_netbox_private = True`.

---

### A22. Object types
**Status: VERIFIED at v4.7.6** — `netbox/core/models/object_types.py`

- `ObjectType(ContentType)` multi-table child (181-201; `contenttype_ptr` parent link 185-192, `public` 193, `features` ArrayField 196,
  GIN index 208).
- Manager `ObjectTypeManager` (37): `get_by_natural_key` 46, `get_for_id` 54, `get_for_model(model, for_concrete_model=True)` 67-109
  (request-cached via `query_cache`; creates row with public/features if missing), `get_for_models()` 111, `public()` 155-162,
  `with_feature(feature)` 164-178 (raises on unknown feature).
- `is_plugin_model` property (235).

Restricting a GFK selector to public models:
```python
GenericObjectChoiceField(content_type_queryset=ObjectType.objects.public(), selector=True, ...)
ContentTypeField(queryset=ObjectType.objects.public())          # REST
```
Combine with feature: `ObjectType.objects.public().with_feature('change_logging')` or a custom plugin feature registered with
`register_model_feature('planning', lambda m: ...)` (see 2 gotcha: needs `migrate` to persist).

Gotcha: ObjectType pk == ContentType pk, so an FK to `contenttypes.ContentType` (core convention) accepts ObjectType selections.

---

### A23. Version compatibility
**Status: VERIFIED at v4.7.6**

- `netbox/release.yaml`: `version: "4.7.6"`, `edition: "Community"`, `published: "2026-11-24"`.
- Python: `pyproject.toml:11` `requires-python = ">=3.12"`, classifiers 3.12/3.13/3.14 (22-24); runtime check `settings.py:53-55`.
- `requirements.txt`: `Django==6.1.3`, djangorestframework 3.18.3, django-filter 26.2, django-tables2 3.0.1, django-htmx 1.29.0,
  django-rq 4.2.0, rq 2.12.0 (HEAD: 3.0.1), strawberry-graphql 0.341.2, strawberry-graphql-django 0.96.3, django-mptt 0.18.0,
  django-timezone-field 7.2.2, drf-spectacular 0.30.0.
- Suggested plugin bounds: `min_version='4.7.0'` (graphql extensions, breadcrumbs, pluggable event rule actions, `NestedLtreeGroupModel`
  are 4.7 features), `max_version='4.7.99'`.

---

### A24. M3 additions (Kanban board, task drawer, native navigation)
**Status: VERIFIED at v4.7.6** (`git show v4.7.6:<path>`)

| API used by M3 | Where (v4.7.6) | Notes |
|---|---|---|
| `register_model_view(model, name, path=, detail=, kwargs=)` | `utilities/views.py:356` | The Kanban tab is `register_model_view(Board, "kanban", path="kanban")` -> URL name `plugins:netbox_planning:board_kanban`. |
| `ViewTab(label, visible, badge, weight, permission, hide_if_empty)` | `utilities/views.py:246` | `permission=` and `weight=` are real parameters; `permission` only hides the tab, the view enforces access itself. |
| `ContentTypePermissionRequiredMixin` | `utilities/views.py:70` | Model-level check only (no object constraints); a user without the permission gets 403 (not 404). Object-level visibility is applied by `.restrict()`. |
| `RestrictedQuerySet.restrict(user, action)` | `utilities/querysets.py:114` | Used for every visibility decision, including link targets. |
| ETag helpers | `netbox/api/viewsets/__init__.py:42-75` (`ETagMixin`) | Weak ETags `W/"<last_updated iso>"`, `If-Match` parsed as a comma-separated list, `*` ignored. `TaskViewSet` (a `NetBoxModelViewSet`) inherits it; the `move` action reuses `_get_if_match` and compares against the plugin's own task ETag (`services/tasks.etag`). |
| `PreconditionFailed(detail, code, etag)` | `utilities/exceptions.py:44` | HTTP 412; `etag` is copied into the response `ETag` header by `ETagMixin.handle_exception` (inherited by `TaskViewSet`), so a stale `move` answers 412 with the current ETag. |
| `ObjectAction`, `CloneObject/EditObject/DeleteObject` | `netbox/object_actions.py:25` | Native detail-page buttons: `ObjectView.actions` (`views/generic/object_views.py:40`), permission-filtered by `ActionsMixin.get_permitted_actions` (`views/generic/mixins.py:12`) and rendered by `{% action_buttons actions object %}` (`templates/generic/object.html:91`, `utilities/templatetags/buttons.py:32`; `render(context, obj, **kwargs)` returns HTML). M3 adds two link actions (`views.KanbanAction`, `views.OpenOnBoardAction`) with their own `render()` so they can apply checks beyond a model permission (view_task, or visibility of the task's board). In a class body that also uses the `netbox.ui.actions` module, assign `actions = (...)` last or the name is shadowed. |
| `fgcolor` filter | `utilities/templatetags/builtins/filters.py:76` | `{{ color\|fgcolor }}` returns a hex colour (no `#`) readable on the given background; builtin, no `{% load %}` needed. |
| `json_script` filter | Django built-in (`django.template.defaultfilters`) | Not a NetBox API; escapes `<`, `>`, `&` so config can embed user text safely. |
| `{% tag %}` tag | `utilities/templatetags/builtins/tags.py:35` | `inclusion_tag('builtins/tag.html')`, `{% tag obj viewname %}`; builtin. Renders the tag's name and colour: pass only tags the viewer may see. |

Navigation decision: no new menu item. Boards list -> board page (*Kanban* button and tab) -> Kanban; the calendar has a *Board*
button when exactly one visible board is selected, the task page an *Open on board* link. A menu entry would have to pick a
board for the viewer, which cannot be done without revealing or guessing board names.

---

### A25. M5 integration (overdue alert, menu, iCalendar feed, feed-token API)
**Status: VERIFIED at v4.7.6** (`git show v4.7.6:<path>`)

| API used by M5 | Where (v4.7.6) | Notes |
|---|---|---|
| `PluginTemplateExtension.alerts()` | `netbox/plugins/templates.py:88`; rendered by `{% plugin_alerts object %}` (`utilities/templatetags/plugins.py:85`) in `templates/generic/object.html:118` (`{% block alerts %}`, between the tabs and the content) | Returns an HTML string (marked safe by NetBox). Only object detail pages that extend `generic/object.html` show it. `template_content.OverdueAlert` is limited to `object_tab_models`, returns `""` without a query for viewers who lack `view_task` (the permission cache is already loaded by the page) and otherwise asks `services.my_work.overdue_for(user, obj)`. The *Dismiss* form posts with `{% csrf_token %}` (`csrf_token` is in the extension context). |
| `PluginMenuItem(..., auth_required=True, permissions=None)` | `netbox/plugins/navigation.py:31-70`; filtered in `utilities/templatetags/navigation.py` (`auth_required and not user.is_authenticated` → hidden; `user.has_perms([])` is True) | *My work* and *Calendar feeds* are personal pages: `auth_required=True`, no model permission. The *Add* button of *Calendar feeds* has no permissions either (owner-only tokens). |
| `GetReturnURLMixin.get_return_url()` / `safe_for_redirect()` | `utilities/views.py:160-185`, `utilities/request.py:128` | The dismiss view redirects to a safe `return_url` from the POST data, else to the task. |
| No global login middleware | `netbox/middleware.py` (`CoreMiddleware` only sets request ID, language cookie, `Vary: HX-Request`, API version header) | A plain Django `View` (the `.ics` feed) is reachable without a session even with `LOGIN_REQUIRED=True`; the feed authenticates by its own token. `CoreMiddleware` overwrites `Vary`. Django's 4xx request logging (`django.request`) records `request.path`, not the query string, so the `?token=` secret is not logged by NetBox or Django; reverse proxies and calendar services may still log full URLs (SECURITY T7: revocable, read-only, hashed tokens). |
| `TokenAuthentication` | `netbox/api/authentication.py:19-126` | Reads only the `Authorization` header and NetBox `Token` rows, so a feed token never authenticates the REST API (tested). |
| `TokenWritePermission` | `netbox/api/authentication.py:176-187` | Raises for session authentication, so the feed-token viewset uses its own permission: a NetBox API token needs `write_enabled` for unsafe methods; sessions rely on CSRF. |
| drf-spectacular on a non-NetBox `GenericViewSet` | `core.api.schema.NetBoxAutoSchema` (`DEFAULT_SCHEMA_CLASS`) | A plain `ModelSerializer` with a `HyperlinkedIdentityField` (`plugins-api:netbox_planning-api:feedtoken-detail`) and `extend_schema_view(create=...)` for the create response (`FeedTokenCreated`, with `secret` and `feed_url`) validates with `manage.py spectacular --validate --fail-on-warn`. |

Findings and decisions (after security review pass 1):
- **Board scope.** `CalendarFeedToken.all_boards` (migration 0005): set when a token is created or patched without
  boards. Only then does the feed cover every board the owner can view; a scoped token uses its boards ∩ the boards
  the owner can view *now*, and an empty intersection (boards deleted or hidden) gives an empty `VCALENDAR`. It never
  widens.
- **Visibility.** The ICS does not reuse `services.calendar`'s JSON records: `services.feeds` restricts tasks,
  milestones and windows by the owner's `view` permission and names a related board, status, milestone, team (Group)
  or provider only when the owner may view it. People (assignees, creators) are never named in a feed.
- **No server-side cache (deviation from SECURITY T12 "cached 5 min per token").** A permission change,
  revocation, disabling, expiry or owner deactivation must take effect on the next request; a cache of the rendered
  body would serve withdrawn data for up to five minutes. Clients get `Cache-Control: private, max-age=300`. The DoS
  bound comes from the event cap, the clamped range and the constant number of queries below.
- **Limits.** At most `feeds.MAX_EVENTS = 1000` events per feed (tasks first, then milestones, then windows); the range
  is today − 7 days … today + min(`days`, `calendar_max_days`). The number of queries does not grow with the number of
  records (tested).
- **`last_used`** is written by one conditional `UPDATE` (`last_used IS NULL OR last_used < now − 60 s`); the feed path
  never saves a token.
- **Absolute URLs** (ICS `URL`, UID host, the REST `feed_url`) come from the plugin setting `base_url` when it is set,
  else from `request.get_host()`, which Django validates against `ALLOWED_HOSTS`. With `ALLOWED_HOSTS = ['*']` the Host
  header is attacker-controlled: set `base_url` in that case.
- **Token hygiene in the feed view.** A plain Django `View` (no login mixin, so no `?next=` redirect carrying the
  secret; no session use). Every unusable token gets the same 401 body, which never echoes the token. Errors are caught
  in the view and answered with a generic 500; the log line carries only the token pk and prefix and a traceback
  without the request (Django's error mails and Sentry would otherwise record the query string). `SuspiciousOperation`
  raised in the view (e.g. `DisallowedHost`) is answered with a plain 400. Note: Django's `CommonMiddleware` already
  calls `get_host()`, so a disallowed host is usually rejected before the view, by Django, which logs it on
  `django.security.DisallowedHost` with the request; mask the query string there as below. Responses carry
  `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow` and `X-Content-Type-Options: nosniff`.
- **Access logs.** Django logs only `request.path` for 4xx/5xx responses, but web servers log full request lines.
  Mask the token in access logs, for example:
  - nginx: `map $request_uri $nbp_masked_uri { ~^(?<p>[^?]*\?(?:.*&)?token=)[^&]* "${p}***"; default $request_uri; }`
    and a `log_format` that uses `$nbp_masked_uri` instead of `$request` / `$request_uri` (or
    `location = /plugins/planning/calendar.ics { access_log off; proxy_pass ...; }`).
  - gunicorn: an `access_log_format` without `%(r)s`, `%(U)s`/`%(q)s` (e.g. `'%(h)s %(t)s "%(m)s %(U)s" %(s)s %(b)s'`
    logs the path only), or `--access-logfile` disabled when nginx logs requests.
  - Calendar services that subscribe to the URL keep it; tokens are read-only, revocable and can expire (T7).
- **Audit.** Creation, change (field names only), enabling/disabling and revocation are logged on
  `netbox_planning.security` with the user pk, token pk and prefix; unusable tokens are logged at DEBUG without the
  secret. SECURITY_AND_PERMISSIONS 3 asks for "a journal-style entry in the user's token list": the *Created* and *Last
  used* columns of the token list page (frontend) serve that purpose; no separate journal is kept.
- **Event rules on planning events.** The plugin's own bell notifications and e-mails check each recipient's view
  permission at send time. Event rules that act on the planning event types (notification groups, webhooks, scripts;
  `extras/events.py: process_event_rules`, `NotificationGroup.notify` in `extras/models/notifications.py:178-188`) are
  configured by administrators and do **not** apply those per-recipient checks: every member of a notification group
  is notified and a webhook receives the serialized object. Administrators must target them accordingly.
- **Notification text is stored.** NetBox stores `Notification.object_repr` (the task title, `str(task)`) when the
  notification is saved (`extras/models/notifications.py:62-65,105-107`); a later rename or a permission change does not
  alter existing notifications, and the title stays readable in the recipient's notification list even if the recipient
  loses view permission afterwards.

---

### A26. Workspaces, parent visibility and privacy (AD-18 to AD-20)
**Status: VERIFIED at v4.7.7** (`/opt/netbox/netbox`) **and v4.7.0** (`/root/.cache/netbox-upstream/v4.7.0/netbox`);
each line number below was read in both trees (the v4.7.0 number follows after a slash when it differs). These are the
CI bounds (4.7.0 and 4.7.7); the v4.7.6 tag was not re-read for this section.

| API used | Where (4.7.7 / 4.7.0) | How the plugin uses it |
|---|---|---|
| `ModelAction`, `register_model_actions(model, actions)` | `utilities/permissions.py:22` and `:48-61` (same in both). It stores actions in `registry['model_actions']["app.model"]`; `ObjectPermission.get_registered_actions()` (`users/models/permissions.py:91`) and the permission form (`users/forms/model_forms.py:403` / `:404`) list them as checkboxes | `services.workspaces.register_actions()` registers `create_personal`, `share` and `transfer` on `Board` (permission names `netbox_planning.<action>_board`, `get_permission_for_model`, `utilities/permissions.py:64`). Called from `PluginConfig.ready()`. |
| Constraint evaluation | `qs_filter_from_constraints` `utilities/permissions.py:133`; `RestrictedQuerySet.restrict` `utilities/querysets.py:116-146` (a list of constraint objects is an OR; `$user` replaced by the user; unconstrained grants return the queryset unchanged); `permission_is_exempt` `utilities/permissions.py:112` | `querysets.unrestricted()` repeats the same three outcomes from the per-user cache (`ObjectPermissionBackend.get_all_permissions`, `netbox/authentication/__init__.py:74-79`) to skip a parent subquery only when every link of the chain is unconstrained. Custom actions are checked with `Board.objects.restrict(user, action).filter(pk=...)` against the saved row. |
| `GenericRelation(related_query_name=...)` on `JournalEntry` and `ObjectChange` | NetBox's own relation: `JournalingMixin.journal_entries` `netbox/models/features.py:553-557` / `535-539` (no `related_query_name`). Fields: `JournalEntry.assigned_object_type/_id/assigned_object` `extras/models/models.py:975-980` / `970-975`; `ObjectChange.changed_object_type/_id/changed_object` `core/models/change_logging.py:54-62` (same). The tab views restrict with `JournalEntry.objects.restrict(user, 'view')` and `ObjectChange.objects.restrict(user, 'view')`, `netbox/views/generic/feature_views.py:63,141` (same) | `models/scoping.py`: a second `GenericRelation` per planning model with `related_query_name` (`netbox_planning_task`, ...) gives ObjectPermission constraints on those two models a relation to follow. Django's deletion collector deletes what `GenericRelation.bulk_related_objects` returns (`django/contrib/contenttypes/fields.py:574`, `django/db/models/deletion.py:400`, Django 6.1.4), so the change-record relation overrides it to return nothing: change records are never cascade-deleted. A `GenericRelation` creates no column and no migration. The journal relation keeps the default deletion (as NetBox's own). |
| `NotificationsMixin` class check instead of `has_feature()` | `netbox/models/features.py:473` / `455` (adds `subscriptions`); `has_feature()` `:786` / `:743` reads the `ObjectType` rows (`feature in ot.features`) when passed a model instance | `services.privacy.connect()` runs in the plugin's `ready()`, where no query is allowed, so it uses `issubclass(model, NotificationsMixin)` to choose the models whose notifications to prune. |
| `notify_object_changed` receiver and its order | `extras/signals.py:482-523` / `478-519`: `@receiver((post_save, pre_delete))`; returns when `created`; deletes then bulk-creates a `Notification` per subscriber without a view check. `extras/apps.py:11` imports `signals` in `ExtrasConfig.ready`; plugin apps are appended to `INSTALLED_APPS` after NetBox's (`netbox/settings.py:1010` / `1021`) | Django calls receivers in the order they were connected, so the plugin's `prune_notifications` (connected in the plugin's `ready()`, which runs after `extras`) runs after NetBox created the notifications of the same save or delete, and deletes the ones for subscribers who may not view the object. A different order would leave them in place. The receiver uses a unique `dispatch_uid` per model. |
| `Subscription` and `Bookmark` creation paths | `extras/views.py:753` (`SubscriptionCreateView`), `:558` (`BookmarkCreateView`) / `728`, `534`; REST `extras/api/views.py:175` / `174` | One `pre_save` receiver on each model refuses a planning object the row's user may not view, whichever path creates the row. |
| `AbortRequest` raised in a `post_save` receiver | Caught by the edit, bulk and import views and answered as an error message with the transaction rolled back (`netbox/views/generic/object_views.py:354`, `bulk_views.py:466,823,1056,1218,1473` / `354`, `462,771,1002,1164,1414`); by the REST dispatcher as HTTP 400 with `{"detail": message}` (`netbox/api/viewsets/__init__.py:272,316` / `219,249`) | `services.workspaces.enforce_owner_policy` and the privacy and assignment guards raise it, so the form, REST, bulk edit, CSV import and clone all stop with a message. Delete views catch it too (`object_views.py:503` / `505`). |
| `current_request` ContextVar | `netbox/context.py:10` (same); set by the `event_tracking` request processor, `netbox/context_managers.py:18` (same), applied by `CoreMiddleware`, `netbox/middleware.py:75` / `63` via `utilities/request.py:137` / `132`, and by jobs (`netbox/jobs.py:346`, 4.7.7) | Receivers act only when `current_request.get()` is not `None` (a web or API request or a job started with a request), so management commands, shell scripts and migrations are trusted as before. The request's user is `request.user`. |
| `TemplatedAttr` | `netbox/ui/attrs.py:581` / `578` (`template_name`, optional `context`); `ObjectAttribute.render` `:103` (same): an empty value (`None` or `''`) renders the placeholder and the template is not used | `BoardPanel.workspace` renders the badge from `workspace_kind`, a non-empty string (`unset` for no owner), through `netbox_planning/attrs/workspace.html`. The accessor must therefore never return an empty value. |
| `Owner`, `OwnerGroup` | `users/models/owners.py:14,36-58`: `Owner.group` (FK `OwnerGroup`, PROTECT), `user_groups` (M2M, `related_query_name='owner'`), `users` (M2M); `OwnerMixin.owner` `netbox/models/mixins.py:19`, inherited by `PrimaryModel` (`netbox/models/__init__.py:147`) | Board is a `PrimaryModel`, so it has `owner` with no new model or migration. Kinds are computed from the membership counts of one owner; constraint keys such as `owner__group__name`, `owner__users` and `owner__user_groups__user` follow these relations. |

Findings and decisions:
- A custom action name is at most 30 characters and may contain underscores (`resolve_permission` splits on the last
  underscore, A6); `create_personal` is 15.
- The owner is written by the form and serializer before the board is saved, so the policy has to run after the save
  (the saved row is what ObjectPermissions evaluate, as for NetBox's own post-save `add` and `change` check) and inside
  the request's transaction, which is why it is a `post_save` receiver and not form or serializer validation. A
  `pre_save` receiver records the stored owner for the "owner changed" decision.
- `EXEMPT_VIEW_PERMISSIONS` is read from settings (`permission_is_exempt`, `utilities/permissions.py:112`) by the
  system checks, so they need no database.
