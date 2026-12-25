"""Validated per-run budgets for coding and managed research."""

# key: (default, minimum, maximum)
FIELDS = {
    'rounds': (48, 1, 128),
    'requests': (50, 1, 256),
    'calls': (96, 1, 256),
    'turn_seconds': (86_400, 1, 63_072_000),
    'shell_seconds': (1800, 1, 63_072_000),
    'model_seconds': (300, 10, 7200),
    'context_bytes': (16000000, 4096, 64000000),
}
UNLIMITED_FIELDS = frozenset({'rounds', 'requests', 'calls', 'turn_seconds', 'shell_seconds'})

FULL_TEXT_BYTES=128_000
PATCH_FILE_BYTES=10_000_000
RANGE_TEXT_BYTES=64_000
PATCH_TEXT_BYTES=64_000

# Zero means unlimited. Goal time is active running time, excluding pauses.
GOAL_FIELDS={'steps':(0,0,2000000),'seconds':(0,0,63072000)}


def goal_limits(value=None):
    if value is None:return {key:item[0] for key,item in GOAL_FIELDS.items()}
    if not isinstance(value,dict) or set(value)!=set(GOAL_FIELDS):raise ValueError('Invalid goal limits')
    for key,(_,low,high) in GOAL_FIELDS.items():
        if type(value[key]) is not int or not low<=value[key]<=high:raise ValueError('Invalid goal limit: '+key)
    return dict(value)


def coding_limits(value=None):
    if value is None:
        return {key: limits[0] for key, limits in FIELDS.items()}
    if not isinstance(value, dict):
        raise ValueError('Invalid coding limits')
    value=dict(value)
    for key in ('model_seconds', 'shell_seconds'):
        value.setdefault(key, FIELDS[key][0])
    if set(value) != set(FIELDS):
        raise ValueError('Invalid coding limits')
    for key, (_, minimum, maximum) in FIELDS.items():
        if key in UNLIMITED_FIELDS and type(value[key]) is int and value[key] == 0:
            continue
        if type(value[key]) is not int or not minimum <= value[key] <= maximum:
            raise ValueError('Invalid coding limit: '+key)
    return dict(value)


def single_request_timeout(value=None):
    """Bound a standalone Code request without treating an unlimited turn as zero seconds."""
    limits = coding_limits(value)
    model_seconds = limits['model_seconds']
    return min(model_seconds, limits['turn_seconds'] or model_seconds)
