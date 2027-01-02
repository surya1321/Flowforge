"""OpenAPI fixture documents for four invented API contracts."""
from api_lab import PROVIDERS
from connectors import FIELDS, METHODS


def obj(properties):
    return {'type':'object', 'properties':properties, 'required':list(properties),
            'additionalProperties':False}


def content(schema):
    return {'content':{'application/json':{'schema':schema}}}


def response(schema):
    return {'description':'Successful response', **content(schema)}


def parameter(name, where, required=True):
    return {'name':name,'in':where,'required':required,'schema':{'type':'string'}}


def example_document(adapter, port, *, spec=None, title=None):
    kind, name, _, path, auth = next(row for row in PROVIDERS if row[2] == adapter)
    spec = spec or {}
    path = spec.get('path',path)
    names = spec.get('fields',{})
    method = METHODS[adapter].lower()
    scheme = ({'type':'http','scheme':'bearer'} if auth=='bearer' else
              {'type':'apiKey','in':'header','name':'X-API-Key'})
    props = {}
    for field in FIELDS[adapter]:
        t = 'string'
        if field in ('minutes','hundredths'):
            t = 'integer'
        if field in ('accepted','signed') or (adapter=='shifts' and field=='approved'):
            t = 'boolean'
        props[names.get(field,field)] = {'type':t}
    doc = dict(openapi='3.0.3', info=dict(title=title or name,version='1.0.0'),
               servers=[{'url':f'http://127.0.0.1:{port}'}],
               security=[{'access':[]}],paths={},
               components=dict(schemas={},securitySchemes={'access':scheme}))
    if 'account' in spec:
        doc['x-flowforge-account'] = spec['account']
    schemas = doc['components']['schemas']

    def rows(key, properties):
        schemas[key] = obj(properties)
        return {'type':'array','items':{'$ref':'#/components/schemas/'+key}}

    text = {'type':'string'}
    integer = {'type':'integer'}
    if kind=='sources':
        if adapter=='time':
            body = obj(dict(items=rows('Line',props),next={'type':'string','nullable':True},total=integer))
            op = dict(parameters=[parameter('period','query'),parameter('cursor','query',False)])
        else:
            body = obj(dict(results=rows('Line',props),weekEnding=text,count=integer))
            op = dict(requestBody={'required':True,**content(obj(dict(weekEnding=text)))})
        op['responses'] = {'200':response(body)}
        doc['paths'][path] = {method:op}
    else:
        key, week, items, flag = (('reference','weekEnding','earnings','accepted') if adapter=='ledger'
                                  else ('batch','period','lines','status'))
        columns = {k:v for k,v in props.items() if k != names.get(flag,flag)}
        send = obj({key:text,week:text,items:rows('Line',columns)})
        receipt = obj({key:text,week:text,items:rows('ReceiptLine',props)})
        params = [parameter('Idempotency-Key','header')]
        if method=='put':
            params.append(parameter('batch','path'))
        suffix = '/{batch}'
        write = path+suffix if method=='put' else path
        read = spec.get('receipt_path',path)+suffix
        doc['paths'][write] = {method:dict(parameters=params,requestBody={'required':True,**content(send)},
                                           responses={'202':response(obj({'reference':text}))})}
        doc['paths'].setdefault(read,{})['get'] = dict(parameters=[parameter('batch','path')],
            responses={'200':response(receipt),'404':{'description':'No batch under that reference'}})
    # A JSON round trip makes each property independent for callers who edit a fixture.
    import json
    return json.loads(json.dumps(doc))
