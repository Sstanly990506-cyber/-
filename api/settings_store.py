"""Atomic, per-settings optimistic concurrency for administrative edits."""
import hashlib
import hmac
import json
import time
from copy import deepcopy
from api import storage


def settings_version(settings):
    encoded = json.dumps(settings, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _field_key(path):
    return path[0] if len(path) == 1 else '/' + '/'.join(part.replace('~', '~0').replace('/', '~1') for part in path)


def settings_field_versions(settings):
    versions = {}

    def visit(value, path):
        versions[_field_key(path)] = settings_version(value)
        if isinstance(value, dict):
            for child, nested in value.items():
                visit(nested, (*path, child))

    for key, value in (settings or {}).items():
        visit(value, (key,))
    return versions


def _merge_settings_patch(previous, patch, expected_versions):
    actual = settings_field_versions(previous)
    paths = {}
    for key, value in patch.items():
        segments = key[1:].split('/') if key.startswith('/') else [key]
        path = tuple(segment.replace('~1', '/').replace('~0', '~') for segment in segments)
        if (not 1 <= len(path) <= 12 or any(not part or len(part) > 128 for part in path)
                or _field_key(path) != key or path in paths):
            raise ValueError('設定欄位格式無效。')
        if expected_versions[key] != actual.get(key):
            return None
        paths[path] = value
    if any(path[:i] in paths for path in paths for i in range(1, len(path))):
        raise ValueError('設定包含重疊欄位。')

    merged = deepcopy(previous)
    for path, value in paths.items():
        owner = merged
        for segment in path[:-1]:
            owner = owner.setdefault(segment, {})
            if not isinstance(owner, dict):
                return None
        owner[path[-1]] = value
    return merged


def update_settings_if_version(settings, expected, field_versions=None):
    storage.ensure_storage()

    def updated_state(current, current_tick):
        previous = current.get('settings') or {}
        if field_versions is not None:
            merged = _merge_settings_patch(previous, settings, field_versions)
            if merged is None:
                return None, None
        elif (not isinstance(expected, str) or len(expected) != 64
                or any(char not in '0123456789abcdef' for char in expected)
                or not hmac.compare_digest(expected, settings_version(current.get('settings')))):
            return None, None
        else:
            merged = settings
        tick = max(int(time.time() * 1000), current_tick + 1)
        updated = {**current, 'settings': merged, 'syncTick': tick, 'serverUpdatedAt': tick}
        updated.pop('users', None)
        return updated, tick

    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('SELECT state_json, updated_at FROM app_state WHERE id = 1 FOR UPDATE')
                    row = cur.fetchone()
                    if not row:
                        raise RuntimeError('設定資料不存在')
                    current = row['state_json'] if isinstance(row['state_json'], dict) else json.loads(row['state_json'])
                    updated, tick = updated_state(current, int(row['updated_at'] or 0))
                    if updated is None:
                        return None
                    cur.execute('UPDATE app_state SET state_json = %s, updated_at = %s WHERE id = 1', (storage.Jsonb(updated), tick))
        return (tick, updated['settings']) if field_versions is not None else tick

    with storage.LOCAL_FILE_LOCK:
        current = storage.load_local_state_file()
        updated, tick = updated_state(current, int(current.get('serverUpdatedAt') or current.get('syncTick') or 0))
        if updated is None:
            return None
        storage.write_local_state_file(updated)
    return (tick, updated['settings']) if field_versions is not None else tick


# Keep this projection aligned with the UI defaults in js/shared.js.
_UI_FIELDS = frozenset("""
    appTitle loginTitle companyName companyAddress companyPhone companyIndustry companyEmail
    companyWebsite companyTaxId loginMessage dashboardHeroTitle dashboardHeroSubtitle
    dashboardAnnouncement welcomePrefix defaultLandingView themePrimary themeAccent themePanel
    openAccess enableKeyboardShortcut orderWarningDays receivableOverdueDays payableWarningDays
    inventoryLowStockDefault
""".split())
_MODULE_FIELDS = ('moduleLabels','moduleDescriptions','moduleIcons','modulePageNotes','moduleEnabled')
_MODULE_OPTIONS = {
    'orders': ('statuses','quickActions','showFilters','showExport','showAiTools','pricingRules'),
    'customers': ('roles',),
    'trips': ('stopTypes','showManualRoute','showManualStopForm','showOrderPool'),
}


def visible_settings(settings, account, can_view):
    if settings is None or account.get('role') == 'admin':
        return settings
    if not isinstance(settings, dict):
        return {}
    result = {k:v for k,v in settings.items() if k in _UI_FIELDS and not isinstance(v,(dict,list))}
    for key in _MODULE_FIELDS:
        values = settings.get(key)
        if isinstance(values,dict):
            result[key] = {k:v for k,v in values.items() if can_view(account,k) and isinstance(v,(str,bool))}
    options = settings.get('moduleInternals')
    if isinstance(options,dict):
        result['moduleInternals'] = {
            kind:{key:options[kind][key] for key in keys if key in options[kind]}
            for kind,keys in _MODULE_OPTIONS.items()
            if can_view(account,kind+'View') and isinstance(options.get(kind),dict)
        }
    return result
