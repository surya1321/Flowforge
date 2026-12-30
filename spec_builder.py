"""Offline OpenAPI contract inspection and local connector generation."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from connectors import FIELDS, METHODS, unique
from mapping_model import annotate
from payroll import Invalid, identifier, require
from spec_samples import example_document  # re-exported for the unattended fixture suite

LIMIT = 500_000
EXAMPLES = Path(__file__).parent / 'examples'
PATH = r'(/[a-zA-Z0-9_-]+)+'
ALIASES = {
    'entry': ('entryid', 'timeentryid'),
    'worker': ('clocknumber', 'badge', 'workerid'),
    'day': ('workdate',), 'period': ('periodend', 'weekending'),
    'code': ('paycode',), 'hours': ('workhours', 'decimalhours'),
    'approved': ('managerapproved',), 'signed_off': ('payrollsignedoff',),
    'employee': ('staffid', 'employeeid'), 'cost_center': ('dept', 'department'),
    'earning': ('earningcode',), 'site': ('location',), 'status': ('result',),
    'id': ('shiftid',), 'badge': ('badgenumber',),
    'minutes': ('workedminutes',), 'signed': ('signedoff',),
    'person': ('employeeid',), 'hundredths': ('hourhundredths',)
}


def read_file(path):
    with path.open('rb') as stream:
        raw = stream.read(LIMIT+1)
    require(len(raw) <= LIMIT, 'OpenAPI documents must be at most 500,000 bytes each.')
    return raw.decode('utf-8-sig')


def check_refs(value, depth=0):
    require(depth <= 40, 'Specification nesting exceeds 40 levels.')
    if isinstance(value, dict):
        if '$ref' in value:
            ref = value['$ref']
            require(len(value) == 1 and isinstance(ref, str)
                    and re.fullmatch(r'#/components/schemas/[A-Za-z0-9_.-]+', ref),
                    'Only direct local schema references are supported.')
        for child in value.values():
            check_refs(child, depth+1)
    elif isinstance(value, list):
        for child in value:
            check_refs(child, depth+1)


def parse(raw):
    require(isinstance(raw,str) and 0 < len(raw.encode('utf-8')) <= LIMIT,
            'Supply an OpenAPI JSON file of at most 500,000 bytes.')
    doc = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(doc, dict) and isinstance(doc.get('openapi'), str)
            and re.fullmatch(r'3\.[01]\.\d+', doc['openapi']), 'Expected OpenAPI 3.0 or 3.1 JSON.')
    check_refs(doc)
    return doc


class Contract:
    """Read only the operation shapes implemented by the four local adapters."""
    def __init__(self, raw):
        self.doc = doc = parse(raw)
        self.name = doc['info']['title']
        require(identifier(self.name), 'Use a short identifier for the API title.')
        self.account = doc.get('x-flowforge-account', 'Lab')
        require(identifier(self.account), 'Use a valid synthetic account label.')
        servers = doc['servers']
        require(isinstance(servers,list) and len(servers)==1, 'Declare one local server.')
        match = re.fullmatch(r'http://127\.0\.0\.1:([1-9][0-9]{3,4})/?',servers[0]['url'])
        require(match and 1024 <= int(match[1]) <= 65535, 'Only a loopback HTTP fixture is supported.')
        self.port = int(match[1])
        self.operations = {}
        paths = doc['paths']
        require(isinstance(paths,dict) and 0 < len(paths) <= 2, 'Supply only the intended operation and receipt path.')
        for path, methods in paths.items():
            require(isinstance(methods,dict) and methods, 'Missing API operation.')
            for method, operation in methods.items():
                require(method in ('get','post','put') and method not in self.operations
                        and isinstance(operation,dict) and 'servers' not in operation,
                        'Provide one operation of each required method without server overrides.')
                self.operations[method] = (path,operation)

    def schema(self, value):
        seen = set()
        while isinstance(value,dict) and '$ref' in value:
            ref = value['$ref']
            require(ref not in seen and len(seen)<12, 'Recursive or too-deep schema reference.')
            seen.add(ref)
            value = self.doc['components']['schemas'][ref.split('/')[-1]]
        require(isinstance(value,dict) and not set(value).intersection(
            ('oneOf','anyOf','allOf','not','if','then','else','patternProperties','$dynamicRef')),
            'Use simple local object and primitive schemas.')
        return value

    def fields(self, value):
        obj = self.schema(value)
        props = obj['properties']
        require(obj['type']=='object' and isinstance(props,dict) and 0<len(props)<=16
                and not obj.get('nullable') and isinstance(obj.get('required'),list)
                and sorted(obj['required'])==sorted(props) and all(identifier(k) for k in props),
                'Declare every supported field as required in a flat object.')
        return {k:self.schema(v) for k,v in props.items()}

    def line(self, obj, key):
        items = obj[key]
        require(items['type']=='array' and not items.get('nullable'), 'Expected a required array of entries.')
        props = self.fields(items['items'])
        require(all(v['type'] in ('string','integer','boolean') and not v.get('nullable')
                    for v in props.values()), 'Unsupported or nullable line field type.')
        return {name:v['type'] for name,v in props.items()}

    def check(self, properties, **expected):
        require(set(properties)==set(expected), 'Unexpected request or response fields.')
        for k, t in expected.items():
            value = properties[k]
            if t == 'cursor':
                require((value['type']=='string' and value.get('nullable') is True)
                        or value['type'] in (['string','null'],['null','string']),
                        'The time cursor must support a null end marker.')
            else:
                require(value['type']==t and not value.get('nullable'), 'Unexpected API field type.')

    def auth(self, operation):
        security = operation.get('security', self.doc.get('security'))
        require(isinstance(security,list) and len(security)==1 and isinstance(security[0],dict)
                and len(security[0])==1, 'Expected one authentication scheme.')
        name, scopes = next(iter(security[0].items()))
        scheme = self.doc['components']['securitySchemes'][name]
        require(scopes==[] and isinstance(scheme,dict), 'Unsupported authorization requirements.')
        if scheme['type']=='http' and scheme.get('scheme','').lower()=='bearer':
            return name,'bearer'
        require(scheme['type']=='apiKey' and scheme.get('in')=='header'
                and scheme.get('name','').lower()=='x-api-key', 'Use bearer or X-API-Key authentication.')
        return name,'key'

    def parameters(self, op, expected):
        items = op.get('parameters',[])
        actual = []
        for param in items:
            schema = self.schema(param['schema'])
            require(schema['type']=='string' and type(param.get('required',False)) is bool,
                    'Invalid endpoint parameter.')
            actual.append((param['in'],param['name'],param.get('required',False)))
        require(sorted(actual)==sorted(expected), 'Required endpoint parameters do not match the adapter.')

    def body(self, op, code=None):
        if code is None:
            item = op['requestBody']
            require(item.get('required') is True, 'Specify a required request body.')
        else:
            item = op['responses'][code]
        return self.fields(item['content']['application/json']['schema'])

    def inspect(self, side):
        ops = self.operations
        receipt_path = None
        if side=='source':
            require(set(ops) in ({'get'},{'post'}), 'Supply exactly one time API operation.')
            adapter = 'time' if 'get' in ops else 'shifts'
            path, op = ops[METHODS[adapter].lower()]
            result = self.body(op,'200')
            if adapter=='time':
                require('requestBody' not in op,'GET time operations cannot require a request body.')
                self.parameters(op,[('query','period',True),('query','cursor',False)])
                self.check(result,items='array',next='cursor',total='integer')
                fields = self.line(result,'items')
            else:
                self.parameters(op,[])
                self.check(self.body(op),weekEnding='string')
                self.check(result,results='array',count='integer',weekEnding='string')
                fields = self.line(result,'results')
            flag = None
        else:
            require(set(ops) in ({'post','get'},{'put','get'}),
                    'Supply a payroll write operation and a receipt GET operation.')
            adapter = 'batch' if 'post' in ops else 'ledger'
            path, op = ops[METHODS[adapter].lower()]
            lookup, read = ops['get']
            require(lookup.endswith('/{batch}') and 'requestBody' not in read,
                    'Expected a receipt GET path ending in /{batch}.')
            receipt_path = lookup.removesuffix('/{batch}')
            params = [('header','Idempotency-Key',True)]
            if adapter=='ledger':
                require(path.endswith('/{batch}'), 'Expected PUT path ending in /{batch}.')
                path = path.removesuffix('/{batch}')
                params.append(('path','batch',True))
            self.parameters(op,params)
            self.parameters(read,[('path','batch',True)])
            require(self.auth(op)==self.auth(read),'Write and receipt authentication must match.')
            require('404' in read['responses'],'Declare a 404 missing-batch response.')
            codes = set(op['responses']) & {'200','201','202'}
            require(codes,'Missing write acknowledgment.')
            for code in codes:
                self.check(self.body(op,code),reference='string')
            body, result = self.body(op), self.body(read,'200')
            if adapter=='batch':
                expected = dict(batch='string',period='string',lines='array')
                array = 'lines'
            else:
                expected = dict(reference='string',weekEnding='string',earnings='array')
                array = 'earnings'
            self.check(body,**expected)
            self.check(result,**expected)
            sent, fields = self.line(body,array),self.line(result,array)
            extra = set(fields)-set(sent)
            require(len(extra)==1 and all(fields.get(k)==v for k,v in sent.items()),
                    'The receipt must return every write field plus one acceptance field.')
            flag = next(iter(extra))
        for base in [path,receipt_path if receipt_path is not None else path]:
            require(len(base)<=160 and re.fullmatch(PATH,base), 'Unsupported endpoint path.')
        _, auth = self.auth(op)
        stem = re.sub('(Export|Import)$','',self.name) or self.name
        stem = re.sub('[^A-Z0-9_]','_',stem.upper())
        settings = dict(adapter=adapter,path=path,port=self.port,auth=auth,
                        token_env='FLOWFORGE_'+stem,account=self.account)
        if receipt_path and receipt_path != path:
            settings['receipt_path'] = receipt_path
        return settings,fields,flag


def normalize(name):
    return re.sub('[^a-z0-9]', '', name.lower())


def suggest(adapter, props, flag, edits):
    keys = FIELDS[adapter]
    require(isinstance(edits,dict) and set(edits)<=set(keys), 'Unknown mapping override.')
    require(len(keys)==len(props), 'Missing or extra line fields. Check the selected contract.')
    expected_types = {key:'string' for key in keys}
    if adapter=='shifts':
        expected_types.update(minutes='integer',approved='boolean',signed='boolean')
    if adapter=='ledger':
        expected_types.update(hundredths='integer',accepted='boolean')
    require(Counter(expected_types.values())==Counter(props.values()),'Incompatible field types.')
    result = []
    ambiguous = set()
    for key in keys:
        kind = expected_types[key]
        choices = sorted(name for name,t in props.items() if t==kind
                         and (name==flag)==(key in ('status','accepted')))
        require(choices,'The contract has incompatible field types.')
        known = {normalize(key),*ALIASES.get(key,())}
        matches = [name for name in choices if normalize(name) in known]
        if len(matches)>1:
            ambiguous.add(key)
        wire, basis = None,'Choose'
        if key in edits:
            wire = edits[key]
            require(wire in choices,'Choose a declared field of the correct type.')
            basis = 'Reviewed'
        elif len(matches)==1:
            wire = matches[0]
            basis = 'Exact' if wire==key else 'Alias'
        elif key in props and key not in choices:
            raise Invalid('A declared field has an incompatible type or role.')
        result.append(dict(key=key,wire=wire,choices=choices,basis=basis))
    counts = Counter(x['wire'] for x in result if x['wire'])
    for item in result:
        if counts[item['wire']] > 1:
            item['basis'] = 'Conflict'
    annotate(result, ambiguous)
    return result


def design(payload,tenant='Orchard'):
    """Inspect two bounded JSON strings without network, writes, secrets or code generation."""
    try:
        require(identifier(tenant) and isinstance(payload,dict),'Invalid workspace or design request.')
        model_demo = payload.get('example') == 'suggestions'
        example = payload.get('example') is True or model_demo
        allowed = {'example'} if example else {'source','target'}
        require(set(payload)-{'overrides'} == allowed, 'Choose the example or two OpenAPI JSON files.')
        overrides = payload.get('overrides',{})
        require(isinstance(overrides,dict) and set(overrides)<={'source','target'},'Unknown override side.')
        report = {'issues':[]}
        registry = {'tenant':tenant}
        for side in ('source','target'):
            if model_demo:
                # Deliberately unfamiliar property names for review practice.
                if side == 'source':
                    doc = example_document('time', 18081, title='PracticeTime', spec={
                        'fields': {'worker':'EmployeeIdentifier', 'day':'WorkedDay'}})
                else:
                    doc = example_document('batch', 18082, title='PracticePayroll', spec={
                        'fields': {'cost_center':'DepartmentNumber', 'site':'WorkSiteId'}})
                raw = json.dumps(doc)
            else:
                raw = read_file(EXAMPLES/f'{side}.openapi.json') if example else payload[side]
            contract = Contract(raw)
            settings, props, flag = contract.inspect(side)
            adapter = settings['adapter']
            fields = suggest(adapter,props,flag,overrides.get(side,{}))
            report[side] = dict(name=contract.name,method=METHODS[adapter],**settings,fields=fields)
            if side=='target':
                report[side].setdefault('receipt_path',settings['path'])
            for row in fields:
                if row['basis'] in ('Choose','Conflict'):
                    report['issues'].append(f"Resolve {side} field {row['key']} with a unique selection.")
            aliases = {f['key']:f['wire'] for f in fields if f['wire'] != f['key']}
            if aliases:
                settings['fields'] = aliases
            registry[side+'s'] = {contract.name:settings}
        require(report['source']['token_env'] != report['target']['token_env'],
                'Use distinct API titles and separate credentials.')
        report['registry'] = None if report['issues'] else registry
        return report
    except Invalid:
        raise
    except (KeyError, IndexError, TypeError, AttributeError, RecursionError, OSError, ValueError):
        raise Invalid('Unsupported or malformed OpenAPI JSON. Check the contract guide.') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('target',type=Path)
    parser.add_argument('--tenant',default='Orchard')
    parser.add_argument('--output',type=Path,help='Create a new registry when the schema matches')
    args = parser.parse_args()
    try:
        result = design(dict(source=read_file(args.source),target=read_file(args.target)),args.tenant)
        print(json.dumps(result,indent=2))
        if not result['registry']:
            return 1
        if args.output:
            from onboard import publish
            publish(args.output,result['registry'])
        return 0
    except (OSError,ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
