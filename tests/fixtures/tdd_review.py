"""Keep the CLI fixtures independent of pytest and load the runner only on demand."""

import copy
import importlib.machinery
import importlib.util
import json
from pathlib import Path
from types import ModuleType


def load_review() -> ModuleType:
    root = Path(__file__).resolve().parents[2]
    loader = importlib.machinery.SourceFileLoader('tdd_review_check', str(root / 'bin/tdd-review-check'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    review = importlib.util.module_from_spec(spec)
    loader.exec_module(review)
    return review


def case(identifier, refs):
    return {'id': identifier, 'given': 'empty cart', 'when': 'add one item',
            'then': 'one item exists', 'failure': 'invalid quantity rejected', 'evidence': refs}


class Worker:
    def __init__(self):
        self.inputs = []

    def __call__(self, request):
        self.inputs.append(copy.deepcopy(request))
        result = {k: request[k] for k in ('schema_version', 'run_id', 'snapshot_digest', 'phase', 'view', 'input_digest')}
        prefix = request['phase'] + ':' + request['view']
        result['unknowns'] = []
        if request['phase'] in ('derive', 'expectations'):
            result['items'] = [case(prefix + ':1', ['requirements'])]
        elif request['phase'] == 'review':
            result['rationale'] = 'Checked quantity assertions against requirements, including invalid quantity.'
            result['reviewed'] = [x['id'] for x in request['candidates']]
            result['items'] = [{'id': prefix + ':1', 'kind': 'oracle', 'refs': [request['candidates'][0]['id']],
                                'detail': 'Check quantity independently', 'evidence': ['requirements']}]
        else:
            result['items'] = [case(prefix + ':1', ['requirements'])]
            result['dispositions'] = [{'ref': x['id'], 'status': 'accepted', 'reason': 'Covered by selected case',
                                       'test_ids': [prefix + ':1']} for x in request['all_items']]
        if request.get('task') == 'counterexample':
            result['items'][0]['failure'] = 'loses the event when both identifiers change'
        if request.get('task') == 'final' and 'DEFECT' not in request['snapshot']['sources'][0]['content']:
            result['items'] = []
        return result


def cli_response(request, executable):
    result = Worker()(request)
    override = Path(executable).with_name('response.json')
    if override.exists():
        result.update(json.loads(override.read_text()))
    return result
