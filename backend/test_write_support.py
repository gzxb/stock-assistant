"""Supply current write preconditions for unrelated fixture setup, never override explicit ones."""
from investment import key


def protect_body(path, body, current):
    body = dict(body)
    if path == 'funds-estimate':
        for name in ('cash', 'transaction', 'fund_execution'):
            body.setdefault('expected_' + name + '_version', current.get('current_' + name + '_version'))
    elif path == 'holding-strategies' and isinstance(body.get('plans'), list):
        versions = {key(row): row.get('revision') for row in current}
        body['plans'] = [dict(row, revision=row.get('revision', versions.get(key(row)))) for row in body['plans']]
    elif path == 'alerts/rules':
        body.setdefault('expected_version', current.get('rules_version'))
    return body


async def prepare_write(client, path, body):
    path = path.removeprefix('/api/').lstrip('/')
    endpoint = {'funds-estimate': 'funds-estimate', 'holding-strategies': 'holding-strategies', 'alerts/rules': 'alerts'}.get(path)
    if endpoint and isinstance(body, dict):
        body = protect_body(path, body, (await client.get('/api/' + endpoint)).json())
    return body
