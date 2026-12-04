# Calendar feeds

A calendar feed lets a calendar app (Outlook, Thunderbird, a phone)
subscribe to your planning calendar. The feed is read-only and always shows
what **you** can see in NetBox, with your current permissions.

## Create a feed

1. Open **Planning › Configuration › Calendar feeds**
   (`/plugins/planning/feed-tokens/`), or *Subscribe* on the calendar page.
2. **Add a feed** and fill in:
   - **Name**: where you use it, e.g. "Phone calendar" (required, at most
     100 characters).
   - **Boards**: *All boards I can see* (also boards you get access to
     later), or *Only these boards* with at least one chosen board (boards
     added later are not included). Superusers see a warning that an
     all-boards feed shows everything in NetBox.
   - **Include**: tasks, milestones, maintenance (at least one; default all).
   - **Days ahead**: 7–366, default 60. The feed covers the last 7 days and
     this many days ahead.
   - **Expires**: optional; the feed stops working at that time.
3. Saving redirects to a result page that shows the feed address **once**.
   Copy it now (the *Copy* button); it cannot be displayed again. The secret
   waits in your server-side session for that one page view, so reloading
   the page only says the address "was shown once and is no longer
   displayed" (and does not create another feed). Lost it? Revoke the feed
   and create a new one. The address starts with the plugin's `base_url`
   setting when one is set, else with the host of your request.

Add the address to your calendar app as a **subscription** (an internet or
network calendar), not as a one-time import. You can have at most 20 feeds.

## Revoke

*Revoke* on the feed list (with confirmation) deletes the feed; calendar
apps using it stop updating at once. Revoke feeds you no longer use and any
feed whose address may have leaked. The list shows each feed's name, key
prefix (the first 8 characters, to recognise it), boards, kinds, days,
expiry, last use and creation time. Nobody, administrators included, sees
or manages another user's feeds.

The REST API offers the same at `/api/plugins/planning/feed-tokens/`
([API specification §7.1](architecture/API_SPECIFICATION.md#71-feed-tokens-rest)).

## What a feed shows

- **Tasks** with a start or due date in the window, open and completed
  (dated only; times are kept, all-day otherwise), with board, status,
  priority, milestone and team in the description, each only if you may
  view it, and the task description.
- **Milestones** (all-day) with their board.
- **Maintenance windows and outages** overlapping the window, with kind,
  status and provider (if you may view it); cancelled and rescheduled
  windows are marked cancelled, tentative ones tentative.
- A link to each object in NetBox.

Board scope: an *all boards* feed covers every board you can view at the
time of each refresh. A feed limited to chosen boards shows only those you
can still view; if they are all deleted or hidden the feed is empty. It
never widens to other boards. Maintenance windows and outages are not tied
to boards, so a feed limited to boards **leaves them out**; use an
*all boards* feed to get them.

A feed **never** shows: objects you cannot view, names of related objects
you cannot view, people (assignees, creators), comments, undated tasks, or
[planned changes](planned-changes.md) (they appear on the calendar page and in
its JSON, not in iCalendar feeds).

## Freshness and limits

- **Always current on the server.** The feed is built fresh for every
  request; nothing is cached on the server. Revoking, disabling or expiring
  a feed, deactivating its owner and permission changes take effect on the
  next request.
- **Client cache.** Calendar apps are told they may keep a copy for 5
  minutes (`Cache-Control: private, max-age=300`), and most refresh far
  less often (the feed suggests one hour). What you see in the app can
  therefore lag behind NetBox by the app's refresh interval.
- **1000 events** at most per feed: tasks first, then milestones, then
  maintenance. Narrow the boards, kinds or days if you hit the cap.
- The window is also capped by the `calendar_max_days` setting, and the
  server work per request does not grow with the amount of data.

## The address is the key

The secret token is part of the feed address (`…/calendar.ics?token=…`):
anyone who has the address can read the feed. Only a hash of the token is
stored; it is shown once and never logged by the plugin, NetBox or Django.
It does not grant API or web access, only this read-only feed.

The address can still end up in:

- **Calendar services** that subscribe on your behalf (they keep the URL).
- **Browser history**, if you open the address in a browser.
- **Web server and reverse-proxy access logs.** The token travels in the
  query string (`?token=`), so administrators should scrub `token=` from
  access logs: log without `$args`/`$request_uri`, or mask the value, for
  example:
  - nginx: a `map` that masks the token and a `log_format` that uses it:
    ```nginx
    map $request_uri $nbp_masked_uri {
        ~^(?<p>[^?]*\?(?:.*&)?token=)[^&]* "${p}***";
        default $request_uri;
    }
    log_format masked '$remote_addr - $remote_user [$time_local] "$request_method $nbp_masked_uri" $status $body_bytes_sent';
    access_log /var/log/nginx/netbox.access.log masked;
    ```
    or turn logging off for the feed only:
    `location = /plugins/planning/calendar.ics { access_log off; proxy_pass …; }`.
  - gunicorn: an `access_log_format` without `%(r)s`, `%(U)s` or `%(q)s`
    query parts, e.g. `'%(h)s %(t)s "%(m)s %(U)s" %(s)s %(b)s'` (path only),
    or no gunicorn access log when nginx logs requests.

The feed and the page that shows the address send `Referrer-Policy:
no-referrer`, and that page is not stored in the browser cache, so the
address does not leak through links or the cache.

## Administrators: absolute URLs

The feed address, the event links and the event UIDs need the server's
host name. By default it is taken from the request, which Django checks
against `ALLOWED_HOSTS`. With `ALLOWED_HOSTS = ['*']` the Host header is
not checked, so set the plugin setting `base_url`:

```python
PLUGINS_CONFIG = {
    "netbox_planning": {
        "base_url": "https://netbox.example.com",
    },
}
```

Details: [API specification §7](architecture/API_SPECIFICATION.md#7-icalendar-feed),
[security 2c, T7, T10, T12](architecture/SECURITY_AND_PERMISSIONS.md),
[extension points A25](architecture/NETBOX_EXTENSION_POINTS.md).
