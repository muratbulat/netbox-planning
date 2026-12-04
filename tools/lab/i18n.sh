#!/bin/bash
# Translation catalogues on NetBox-Lab:   tools/lab/i18n.sh make|compile|check
#   make     extract strings into every locale/<lang>/LC_MESSAGES/django.po (English source, plugin languages only)
#   compile  msgfmt --check-format every catalogue to django.mo
#   check    msgfmt --check plus statistics; exit 1 if a catalogue other than English has untranslated or fuzzy entries
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
cd "$LAB_REPO/netbox_planning"
case ${1:?make|compile|check} in
  make)
    langs=(); for d in locale/*/; do langs+=(-l "$(basename "$d")"); done
    DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=planning_test_configuration \
      NBP_TEST_DB=test_netbox_planning NBP_TEST_REDIS=4 PYTHONPATH="$LAB_DEV/conf:$LAB_REPO:$NB/netbox" \
      "$NB/venv/bin/python" -P -m django makemessages "${langs[@]}" --no-location --ignore "tests/*" --ignore "migrations/*"
    ;;
  compile)
    for po in locale/*/LC_MESSAGES/django.po; do msgfmt --check-format -o "${po%.po}.mo" "$po"; done
    echo "compiled"
    ;;
  check)
    rc=0
    for po in locale/*/LC_MESSAGES/django.po; do
      lang=$(basename "$(dirname "$(dirname "$po")")")
      msgfmt --check -o /dev/null "$po" || rc=1
      stats=$(LC_ALL=C msgfmt --statistics -o /dev/null "$po" 2>&1)
      echo "$lang: $stats"
      [[ $lang == en ]] || ! grep -qE "untranslated|fuzzy" <<< "$stats" || rc=1
    done
    exit $rc
    ;;
  *) echo "i18n: make|compile|check" >&2; exit 2 ;;
esac
