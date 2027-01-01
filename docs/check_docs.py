"""只读检查执行文档、契约样本、追踪矩阵和原派发器定义。"""
from pathlib import Path
from datetime import datetime
from collections import Counter
from itertools import combinations
import json
import re
import sys

sys.dont_write_bytecode = True
if sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')
if __package__:
    from .plan import plan
else:
    from plan import plan

here = Path(__file__).resolve().parent
root = here.parent
dirs = [next(here.glob(f'{n:02}-*')) for n in range(9)]


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return path.read_text(encoding='utf-8-sig')


def distinct(pairs):
    d = dict(pairs)
    check(len(d) == len(pairs), 'JSON 重复键')
    return d


def sample(s, v, name):
    kind = s['type']
    types = dict(object=dict, array=list, string=str, integer=int, boolean=bool)
    check(type(v) is types[kind], name)
    if kind == 'object':
        if "binding_changes" in s["properties"]:
            check(isinstance(v.get("role"), dict) and v["role"].get("version") == v.get("expected_version"),
                  name+" role.version 与 expected_version 不一致")
        if "x-hh-resource-batch" in s:
            check(s['x-hh-resource-batch'] == [1, 100], name+' 批量上下限')
            entries, removed = v.get('entries'), v.get('removed')
            check(isinstance(entries, list) and isinstance(removed, list), name+' 批次结构')
            check(1 <= len(entries) + len(removed) <= 100, name+' 合计数量')
            ids = [x.get('resource_id') if isinstance(x, dict) else None for x in entries] + removed
            check(all(isinstance(x, str) for x in ids) and len(set(ids)) == len(ids), name+' 重复或交集')
        check(set(s.get('required', [])) <= v.keys() <= s['properties'].keys(), name)
        for rule in s.get('allOf', []):
            conditions = rule['if']['properties']
            if all(v.get(k) == field['const'] for k, field in conditions.items()):
                then = rule['then']
                check(then and set(then) <= {'required', 'properties'}, name+' 未支持的条件')
                check(set(then.get('required', [])) <= v.keys(), name+' 条件必填')
                for field, allowed in then.get('properties', {}).items():
                    check(allowed is False, name+' 仅支持禁止字段')
                    check(field not in v, name+' 条件禁用 '+field)
        for k, val in v.items():
            sample(s['properties'][k], val, name + '.' + k)
    if kind == 'array':
        if 'x-hh-unique-by' in s:
            field = s['x-hh-unique-by']
            check(all(isinstance(x, dict) and isinstance(x.get(field), str) for x in v)
                  and len({x[field] for x in v}) == len(v), name+' 业务键重复')
        check(s.get('minItems', 0) <= len(v) <= s.get('maxItems', 10**6), name)
        if s.get('uniqueItems'):
            check(len(v) == len({json.dumps(x, sort_keys=True) for x in v}), name+' 数组重复项')
        for val in v:
            sample(s['items'], val, name)
    if kind == 'integer':
        check(s.get('minimum', -10**20) <= v <= s.get('maximum', 10**20), name)
    if kind == 'string':
        check(s.get('minLength', 0) <= len(v) <= s.get('maxLength', 10**6), name)
        check(v in s.get('enum', [v]) and re.match(s.get('pattern', ''), v), name)
        if s.get('format') == 'date-time':
            check(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
                               r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", v),
                  name+" RFC3339")
            check(datetime.fromisoformat(v.replace('Z', '+00:00')).tzinfo is not None, name)


def find(pattern, text):
    return re.findall(pattern, text, re.M)


def check_identity(op, text):
    oid = op["operationId"]
    auth = find(r"^认证 ([^。]+)。", text)
    check(len(auth) == 1, oid+" 认证声明")
    expected = [] if auth[0] == "公开协议入口" else [{auth[0]: []}]
    check(op.get("security") == expected, oid+" 认证类型漂移")
    check("调用方 "+op["x-caller"]+" ·" in text, oid+" 调用方漂移")


def check_sync(op, text):
    """Check the two message shapes and the documented content binding offline."""
    request = op['requestBody']['content']['application/json']
    response = op['responses']['200']['content']['application/json']
    preview, result = request['example'], response['example']
    schema = request['schema']
    check(op['operationId'] == 'API-022' and op['tags'] == ['P04']
          and op['security'] == [{'cookie': []}], '资源同步归属或身份')
    check(set(schema['required']) == {'app_id', 'mode', 'entries', 'removed', 'expected_version'}
          and schema['additionalProperties'] is False, '资源同步输入')
    check(set(schema['properties']['mode']['enum']) == {'PREVIEW', 'APPLY'}
          and preview['mode'] == 'PREVIEW', '资源同步模式')
    check({'added', 'changed', 'blocked', 'removed', 'version', 'manifest_digest', 'affected_grants'}
          <= set(response['schema']['required']), '资源差异不完整')
    response_schema = response["schema"]
    expiry = response_schema["properties"]["expires_at"]
    check(expiry.get("format") == "date-time" and expiry["type"] == "string", "预览时间格式")
    check(schema.get("x-hh-resource-batch") == [1, 100], "资源总数约束")
    pattern = "^sha256:[0-9a-f]{64}$"
    for current in (schema, response_schema):
        check(current["properties"]["manifest_digest"].get("pattern") == pattern, "摘要格式约束")
    check("mode" in response_schema["required"] and result["mode"] == "PREVIEW", "响应模式")
    sample(response_schema, result, "预览响应")
    confirmed = dict(result, mode="APPLY")
    for field in ("preview_ref", "expires_at"):
        del confirmed[field]
    sample(response_schema, confirmed, "确认响应")
    for field in ("preview_ref", "expires_at"):
        for bad in ({k: v for k, v in result.items() if k != field}, {**confirmed, field: result[field]}):
            try:
                sample(response_schema, bad, "响应绑定")
            except ValueError:
                continue
            raise ValueError("响应未约束 "+field)
    payload = {k: v for k, v in preview.items() if k != 'mode'}
    payload['entries'] = sorted(payload['entries'], key=lambda item: item['resource_id'])
    payload['removed'] = sorted(payload['removed'])
    check(result['manifest_digest'] == 'sha256:' + plan.digest(payload), '清单摘要与示例不符')
    examples = find(r'^确认示例 `(.+)`', text.split('## API-022 ')[1].split('\n## ')[0])
    check(len(examples) == 1, '缺 API-022 确认示例')
    apply = json.loads(examples[0], object_pairs_hook=distinct)
    check(apply == dict(preview, mode='APPLY', preview_ref=result['preview_ref'],
                        manifest_digest=result['manifest_digest']), '确认内容偏离预览')
    sample(schema, apply, 'API-022 APPLY')
    for key in ('preview_ref', 'manifest_digest'):
        for invalid in ({k: v for k, v in apply.items() if k != key},
                        {**preview, key: apply[key]}, {**apply, key: ''}):
            try:
                sample(schema, invalid, 'API-022')
            except ValueError:
                continue
            raise ValueError('API-022 未阻止非法绑定 '+key)


def check_schedule(cards, graph, waves, breakdown):
    groups = {}
    for number, members in find(r'^\| (\d+) \| ([A-Z0-9、]+) \|', waves):
        for key in members.split('、'):
            check(key not in groups, key+' 重复波次')
            groups[key] = int(number)
    check(groups.keys() == cards.keys(), '并行波次与卡片差异')
    rows = find(r'^\| ([A-Z]\d\d) \| ([^|]+) \| ([^|]+) \|$', graph)
    check(len(rows) == len(cards) and {k for k, _, _ in rows} == cards.keys(), '依赖表遗漏')
    for key, parents, children in rows:
        deps = cards[key]['requires']
        after = [k for k, c in cards.items() if key in c['requires']]
        check(parents == ('、'.join(deps) or '—') and
              sorted(children.split('、')) == (sorted(after) or ['—']), key+' 依赖表不符')
        check(groups[key] == 1 + max((groups[p] for p in deps), default=0), key+' 波次错误')
    rows = find(r'^\| \[([A-Z]\d\d)\]\([^)]+\) \| (.+?) \| (.+?) \| (.+?) \| (TEST-\d+-AC\d+) \|$', breakdown)
    check(len(rows) == len({r[0] for r in rows}) == 43, '工程增量分解不完整')
    reqs = dict(find(r'^\| \[TASK-([A-Z]\d\d) .*?\| REQ-(\d{3}) \|', read(dirs[6] / '任务进度表.md')))
    for key, deps, work, assertion, test in rows:
        c = cards[key]
        check(deps == '、'.join(c['requires']) and c['work'].endswith(work)
              and assertion == c['acceptance'][-1] and test == f"TEST-{reqs[key]}-AC{len(c['acceptance']):02}",
              key+' 工程任务与派发定义不符')


def check_studio(cards, breakdown, matrix, scenarios, order, prd):
    """Cross-check the Studio dispatch index and each scenario against the actual AC."""
    rows = find(r'^\| \[(W\d\d) ([^\]]+)\]\([^)]+\) \| (.+?) \| (\d+) \| (R\d) \| (REQ-\d+) \|', breakdown)
    check([r[0] for r in rows] == [k for k in order if k in plan.STUDIO], 'Studio 执行顺序错误')
    cases = {k: (given, expected) for k, given, expected in find(
        r'^\| (SV\d\d) \| [^|]+ \| ([^|]+) \| ([^|]+) \|$', scenarios)}
    used = set()
    depth = {}
    for key in order:
        depth[key] = 1 + max((depth[d] for d in cards[key]['requires']), default=0)
    for key, title, deps, wave, risk, req in rows:
        card = cards[key]
        check((title, deps, int(wave), risk) ==
              (card['title'], '、'.join(card['requires']), depth[key], card['risk']), key+' 专项索引漂移')
        check(any(line.startswith('| '+req+' |') and '[TASK-'+key+']' in line
                  for line in matrix.splitlines()), key+' 专项需求映射错误')
        assigned = []
        for assertion in card['acceptance']:
            if not assertion.startswith('SV'):
                continue
            code = assertion[:4]
            check(code in cases, key+' 未知场景 '+code)
            given, expected = cases[code]
            check(assertion == f'{code} · {given}。{expected.rstrip("。")}。', key+' 场景断言漂移 '+code)
            assigned.append(code)
        check(assigned and len(assigned) == len(set(assigned)), key+' 场景缺失或重复')
        used.update(assigned)
    check(used == set(cases) == {f'SV{i:02}' for i in range(1, 96)}, 'Studio 验收覆盖不完整')
    appendix = find(r'^\| (HDS-\d\d) · [^|]+ \| ([^|]+) \| ([^|]+) \|$', prd)
    headings = find(r'^### (HDS-\d\d) ', prd)
    check(sorted(headings) == [f'HDS-{i:02}' for i in range(1, 45)] ==
          [row[0] for row in appendix], 'Studio PRD 定义与附录编号不一致')
    tasks = find(r'^\| REQ-\d+ \| ([^|]+) \| .*?\[TASK-(W\d\d)\]', matrix)
    refs = find(r'^\| (SV\d\d) \| ([^|]+) \|', scenarios)
    for hds, task_ids, scenario_ids in appendix:
        check(task_ids.split('、') == sorted(k for sources, k in tasks if hds in sources.split('、')),
              hds+' PRD 任务反查不符')
        check(scenario_ids.split('、') == sorted(k for k, sources in refs if hds in sources.split('、')),
              hds+' PRD 场景反查不符')


def check_feature(card, feature, row):
    """One requirement must list exactly the tests referenced by its matrix row."""
    key = card['id']
    pattern = r'TEST-[A-Z0-9-]+'
    expected = find(pattern, row)
    actual = find(pattern, feature)
    check(len(expected) == len(set(expected)) and sorted(actual) == sorted(expected),
          key+' 功能清单与追踪矩阵用例不一致')
    check(all(condition in feature for condition in card['acceptance']), key+' 功能清单验收条件漂移')
    check(all('TEST-'+x in expected for x in card['required_checks']
              if x.startswith(('V3-', 'OI'))), key+' 矩阵遗漏跨模块或协议验收')


def check_preview(req, resp):
    check(req["mode"] == resp["mode"] and req["role"]["role_id"] == resp["role_id"], "角色或阶段漂移")
    if req["mode"] != "PREVIEW":
        return
    check(resp["version"] == req["expected_version"], "预览版本漂移")
    targets = {"ADD": "added", "REMOVE": "removed", "REAUTHORIZE": "reauthorized"}
    expected = {x["resource_id"]: targets[x["operation"]] for x in req.get("binding_changes", [])}
    seen = set()
    for field in (*targets.values(), "blocked"):
        for key in resp[field]:
            check(key in expected and key not in seen and field in ("blocked", expected[key]),
                  "差量重复、越界或操作不符 "+key)
            seen.add(key)
    check(seen == expected.keys(), "预览遗漏变更")


def check_vector(op, req, resp, source):
    oid = op["operationId"]
    check(isinstance(req, dict), source+" 请求须为对象")
    if "requestBody" in op:
        sample(next(iter(op["requestBody"]["content"].values()))["schema"], req, source+".request")
    else:
        args = {a["name"]: a for a in op["parameters"] if a["in"] == "query"}
        sample(dict(type="object", properties={k:a["schema"] for k,a in args.items()},
                    required=[k for k,a in args.items() if a["required"]]), req, source+".query")
    if "200" in op["responses"]:
        sample(next(iter(op["responses"]["200"]["content"].values()))["schema"], resp, source+".response")
    else:
        check(isinstance(resp, dict) and set(resp) == {"Location"}, source+" 跳转字段")
        sample(op["responses"]["303"]["headers"]["Location"]["schema"], resp["Location"], source)
    if oid == "API-027":
        check_preview(req, resp)


def check_confirmation(request, preview, apply):
    check_preview(request, preview)
    check(request["mode"] == "PREVIEW" and apply["mode"] == "APPLY", "预览确认顺序")
    check(not preview["blocked"], "阻断项禁止提交")
    check(apply == dict(request, mode="APPLY", preview_ref=preview["preview_ref"]),
          "凭证或确认意图不符")


def check_vectors(spec, sources):
    operations = {o["operationId"]: o for methods in spec["paths"].values() for o in methods.values()}
    covered = set()
    for path, text in sources.items():
        flow = []
        for number, line in enumerate(text.splitlines(), 1):
            if not (line.startswith("| TEST-API-") or "合成请求" in line):
                continue
            match = re.match(r"(?:\| TEST-)?(API-\d{3})(?: \|| 合成请求)", line)
            where = f"{path}:{number}"
            check(match and match[1] in operations, where+" 接口编号")
            oid = match[1]
            if path.name == "API测试规范.md":
                covered.add(oid)
            pair = re.findall(chr(96)+"(.*?)"+chr(96), line)
            check(len(pair) == 2, where+" 请求响应对")
            try:
                req, resp = (json.loads(x, object_pairs_hook=distinct) for x in pair)
                check_vector(operations[oid], req, resp, where)
                if oid == "API-027" and path.name == "前后端联调规范.md":
                    flow.append((req, resp))
            except ValueError as exc:
                raise ValueError(f"{where} {oid} {exc}") from exc
        if path.name == "前后端联调规范.md":
            check(len(flow) == 2, "API-027 缺少预览或提交样例")
            check_confirmation(*flow[0], flow[1][0])
    check(covered == operations.keys(), "测试向量未覆盖全部接口")


def check_binding(spec):
    paths = spec["paths"]
    query = paths["/v1/resources"]["get"]
    save = paths["/v1/roles/save"]["post"]
    lookup = paths["/v1/results"]["get"]
    for op in (query, save, lookup):
        check("PAGE-009" in op["x-caller"].split("、"), "角色页面调用链")
    check(any(p["name"] == "view" and "GRANTABLE" in p["schema"]["enum"]
              for p in query["parameters"]), "缺少候选视图")
    def response(op):
        return op["responses"]["200"]["content"]["application/json"]["schema"]
    item = response(query)["properties"]["items"]["items"]
    check({"generation", "grantable"} <= set(item["required"]), "缺少当前代次或授权标志")
    req = save["requestBody"]["content"]["application/json"]["schema"]
    changes = req["properties"]["binding_changes"]
    expected = changes["items"]["properties"]
    check(changes.get("x-hh-unique-by") == "resource_id"
          and expected["expected_generation"] == item["properties"]["generation"]
          and set(expected["operation"]["enum"]) == {"ADD", "REMOVE", "REAUTHORIZE"},
          "角色差量业务键、代次或操作漂移")
    for schema in (req, response(save)):
        check("mode" in schema["required"] and set(schema["properties"]["mode"]["enum"])
              == {"PREVIEW", "APPLY"} and len(schema.get("allOf", [])) == 2, "角色预览或提交条件缺失")
    check(len(response(lookup).get("allOf", [])) == 5, "查证状态约束缺失")


def main():
    cards = plan.read_cards()
    files = {f: read(f) for d in dirs for f in d.rglob('*.md')}
    for name in ('AGENTS.md', 'README.md'):
        files[root / name] = read(root / name)

    def doc(i, name):
        return files[dirs[i] / (name + '.md')]

    links = 0
    for f, body in files.items():
        check(body.startswith('# ') and '\ufffd' not in body, f)
        for ref in find(r'\]\(([^)\n]+)\)', body):
            if not ref.startswith(('https://', 'http://', '#')):
                check((f.parent / ref.split('#')[0]).is_file(), f'{f.name} → {ref}')
                links += 1
    packs = {f.stem[5:]: f for f in files if f.parent.name in ('后端任务包', '前端任务包')}
    prompts = {f.stem[5:]: f for f in files if f.parent.name == 'Agent任务提示词'}
    check(cards.keys() == packs.keys() == prompts.keys(), '任务包或提示词缺失')
    check(sum(f.name.startswith('TASK-') for f in files) == 2 * len(cards), '任务重复')
    matrix = doc(7, '需求追踪矩阵').split('## 反向查询')[0]
    tests = '\n'.join(doc(7, n) for n in ['测试用例', '前后端联调规范', 'UI视觉验收规范', 'API测试规范'])
    tids = find(r'^\| (TEST-[A-Z0-9-]+) \|', tests)
    check(len(tids) == len(set(tids)), '测试编号重复')
    check(set(tids) == set(find(r'TEST-[A-Z0-9-]+', matrix)), '测试矩阵')
    check(len(find(r'^\| REQ-', matrix)) == len(cards), '矩阵行数')
    requirements = find(r'^## (REQ-\d+) ', doc(1, '功能清单'))
    check(len(requirements) == len(set(requirements)) == len(cards), '需求重复或遗漏')
    check(set(requirements) == set(find(r'^\| (REQ-\d+) ', matrix)), '需求未进入矩阵')
    order = find(r'\[TASK-([A-Z]\d\d) ', doc(6, '任务执行顺序'))
    check(set(order) == set(cards) and len(order) == len(cards), '执行顺序')
    edges = {(dep, k) for k, c in cards.items() for dep in c['requires']}
    check(edges == set(find(r' ([A-Z]\d\d) --> ([A-Z]\d\d)', doc(6, '任务依赖图'))), '依赖边')
    check(all(order.index(x) < order.index(y) for x, y in edges), '前置顺序')
    check_schedule(cards, doc(6, '任务依赖图'), doc(6, '并行开发策略'), doc(6, 'V3.3任务分解'))
    check_studio(cards, doc(6, 'HH-Deploy-Studio-开发任务拆分'), matrix,
                 doc(7, 'HH-Deploy-Studio-验收矩阵'), order, doc(1, 'HH-Deploy-Studio-PRD'))
    ancestry = plan.validate(cards)
    for x, y in find(r'([A-Z]\d\d) 与 ([A-Z]\d\d)', doc(6, '开发阶段划分')):
        check(x not in ancestry[y] and y not in ancestry[x], f'{x} {y} 不能并行')
    check(sum(len(c['acceptance']) for k, c in cards.items() if k not in plan.STUDIO) == 303,
          '原卡验收数量变更')
    check(sum(len(cards[k]['acceptance']) for k in plan.STUDIO) == 286, 'Studio 验收数量变更')
    for code, (owner, review) in plan.ENGINEERING_CASES.items():
        case = next(item for item in cards[owner]['cases'] if item['id'] == code)
        line = next(l for l in doc(7, '前后端联调规范').splitlines() if l.startswith('| TEST-'+code+' |'))
        check(f'| TASK-{owner} | {review}、D07 |' in line and
              all(case[x] in line for x in ('scenario', 'expected', 'evidence')), code+' 复验说明不符')
    scopes, levels = {}, Counter()
    test_rows = {l.split('|')[1].strip(): l for l in tests.splitlines() if l.startswith('| TEST-')}
    for k, c in cards.items():
        body = files[packs[k]]
        check(packs[k].relative_to(root).as_posix() in files[prompts[k]], k + ' 提示词')
        check(find(r'^## (\d+)\. ', body) == list(map(str, range(1, 16))), k)
        check(c['definition'] in body and c['title'] in body and c['risk'] in body, k+' 定义')
        check(all(x in body for x in ('result.json', 'report.md', 'tests.json', 'run.sig', 'approval.sig')),
              k + ' 验签材料缺失')
        if 'freeze_check' in c:
            check(c['freeze_check'] in body and c['freeze_check'] in files[prompts[k]], k+' 冻结检查漂移')
        if 'revision_check' in c:
            check(c['revision_check'] in body and c['revision_check'] in files[prompts[k]], k+' 修订验收漂移')
        for key in c['required_checks']:
            check('- [ ] '+key+' ' in body, k+' '+key)
        for condition in c['acceptance']:
            check(condition.rstrip('。') in body, k+' 验收')
        steps = find(r'^(\d+)\. ', body.split('## 7.')[1].split('## 8.')[0])
        check(steps and steps == list(map(str, range(1, len(steps)+1))), k+' 执行步骤编号不连续')
        req = find(r'REQ-\d{3}', body)[0]
        row = next(l for l in matrix.splitlines() if l.startswith('| ' + req + ' |'))
        check(f'[TASK-{k}]' in row and f'## {req} ' in doc(1, '功能清单'), k+' 需求')
        check(all(f'TEST-{req[4:]}-AC{n:02}' in row for n in range(1, len(c['acceptance'])+1)), k)
        for n, condition in enumerate(c['acceptance'], 1):
            tid = f'TEST-{req[4:]}-AC{n:02}'
            check(condition in test_rows.get(tid, ''), tid+' 测试条件漂移')
        if c['requires']:
            check('、'.join(c['requires'])+' 已签收' in body.split('## 4.')[0], k+' 任务包前置失配')
        feature = doc(1, '功能清单').split('## '+req+' ')[1].split('\n## ')[0]
        check_feature(c, feature, row)
        level = find('推荐 (L[123])', body)[0]
        levels[level] += 1
        check(any(f'[TASK-{k} ' in l and f'| {level} |' in l for l in doc(6, '任务进度表').splitlines()), k)
        for src in find(r'docs/[\w./-]+\.md', body.split('## 5.')[0]):
            check((root / src).is_file(), k+' 来源 '+src)
        for x in c['paths']:
            check(chr(96)+x+chr(96) in body, k+' 白名单 '+x)
        scopes[k] = find(rf'^python docs/plan/plan.py scope {k} (.+)$', body)[0].split()
        for path in scopes[k]:
            plan.check_path(c, path)
    conflicts = 0
    for x, y in combinations(cards, 2):
        if x in ancestry[y] or y in ancestry[x]:
            continue
        check(not set(scopes[x]).intersection(scopes[y]), f'同文件并发 {x} {y}')
        for a in cards[x]['paths']:
            for b in cards[y]['paths']:
                if plan.within(a.rstrip('/'), b) or plan.within(b.rstrip('/'), a):
                    check(any(x in l and y in l and max((a, b), key=len) in l
                              for l in doc(6, '并行开发策略').splitlines()), (a, b))
                    conflicts += 1
    pages, comps = doc(2, '页面详细设计'), doc(5, '组件接口契约')
    db, apis = doc(3, '数据库设计'), doc(3, 'API接口契约')
    spec = json.loads(read(dirs[3] / 'openapi.json'), object_pairs_hook=distinct)
    check(spec['openapi'] == '3.1.0', 'OpenAPI 版本')
    plan.check_contracts(cards, doc(3, 'V3.2模块化单体与认证契约'), db, spec, matrix)
    lookup = spec["paths"]["/v1/results"]["get"]
    check("PAGE-008" in lookup["x-caller"].split("、") and lookup["security"] == [{"cookie": []}]
          and "RESOURCE_SYNC_APPLY" in lookup["description"], "PAGE-008 查证链")
    result = lookup['responses']['200']['content']['application/json']['schema']
    check(set(result['properties']['status'].get('enum', [])) ==
          {'APPLIED','FAILED','PROCESSING','UNKNOWN','EXPIRED'}, '查证五态')
    check('binding_changes' in spec['paths']['/v1/roles/save']['post']['requestBody']['content']['application/json']['schema']['properties'], '缺少角色资源变更')
    check_binding(spec)
    check_vectors(spec, {p: files[p] for p in [*packs.values(), dirs[7]/"API测试规范.md",
                                               dirs[7]/"前后端联调规范.md"]})
    for oid in ("021", "027", "086"):
        op = next(o for methods in spec["paths"].values() for o in methods.values()
                  if o["operationId"] == "API-"+oid)
        index = next(l for l in apis.splitlines() if l.startswith("| API-"+oid+" |"))
        check(" | "+op["x-role"]+" | "+op["x-caller"]+" | " in index, oid+" 接口索引漂移")
        check("API-"+oid in next(l for l in doc(2, "页面清单").splitlines()
                                if l.startswith("| PAGE-009 |")), oid+" 角色页面清单遗漏")
    for req in ("REQ-028", "REQ-047"):
        line = next(l for l in matrix.splitlines() if l.startswith("| "+req+" |"))
        feature = doc(1, "功能清单").split("## "+req+" ")[1].split("\n## ")[0]
        check(all(x in line and x in feature for x in ("DB-070", "DB-071", "API-026", "API-027")),
              req+" 缺少角色绑定追踪")
    check_sync(spec['paths']['/v1/resources/sync']['post'], apis)
    for k, card in cards.items():
        group = doc(6, '任务执行顺序').split('[TASK-' + k + ' ')[1].splitlines()[0]
        expected = '、'.join(card['requires']) or '—'
        check(' | ' + expected + ' | ' in group, k + ' 派发顺序与前置不符')
        check(card['work'] in files[packs[k]], k + ' 交付描述与派发器不符')
    ops = set()
    for path, methods in spec['paths'].items():
        for method, op in methods.items():
            oid = op['operationId']
            check(oid not in ops and op['tags'][0] in cards and op['x-caller'] != '—', oid)
            ops.add(oid)
            check(oid+' '+op['summary'] in apis and 'TEST-'+oid in tids, oid)
            text = apis.split('## '+oid+' ')[1].split('\n## ')[0]
            check(method.upper()+' '+path in text and op['x-role'] in text, oid)
            check_identity(op, text)
            quoted = find(r'^(?:请求|返回)示例 '+chr(96)+'(.+)'+chr(96), text)
            check(len(quoted) == 2, oid+' 需要两份示例')
            req, resp = [json.loads(x, object_pairs_hook=distinct) for x in quoted]
            check_vector(op, req, resp, oid)
            if method == 'get':
                expected = {p['name']:p['example'] for p in op['parameters']
                            if p['in'] == 'query' and p['required']}
                check(expected.items() <= req.items(), oid+' 查询示例')
            else:
                check(req == next(iter(op['requestBody']['content'].values()))['example'], oid+' 请求示例')
            if '200' in op['responses']:
                check(resp == next(iter(op['responses']['200']['content'].values()))['example'], oid+' 返回示例')
            else:
                check(resp['Location'] == op['responses']['303']['headers']['Location']['example'], oid+' 跳转')
            if oid in ('API-022','API-028','API-030'):
                keys = ('visible','masked','rejected') if oid == 'API-030' else ('added','removed','blocked')
                if oid == 'API-022':
                    keys += ('changed',)
                check(all(not set(resp[x]).intersection(resp[y]) for x,y in combinations(keys, 2)), oid+' 示例集合冲突')
            for auth in op['security']:
                check(auth.keys() <= spec['components']['securitySchemes'].keys(), oid)
            for arg in op['parameters']:
                sample(arg['schema'], arg['example'], oid+'.'+arg['name'])
            for res in [op.get('requestBody', {})] + list(op['responses'].values()):
                if '$ref' in res:
                    res = spec['components']['responses'][res['$ref'].split('/')[-1]]
                for value in res.get('content', {}).values():
                    sample(value['schema'], value['example'], oid)
            for code in find(r'DB-\d+', op['x-db']):
                check('| '+code+' |' in db, oid+' '+code)
            for pid in find(r'PAGE-\d+', op['x-caller']):
                check(oid in pages.split('## '+pid+' ')[1].split('\n## ')[0], oid+' '+pid)
    for prefix, text, token in [('API', apis, '## '), ('PAGE', pages, '## '),
                                ('CMP', comps, '## '), ('DB', db, '| ')]:
        found = find('^'+re.escape(token)+'('+prefix+r'-\d{3}) ', text)
        check(len(found) == len(set(found)) and set(found) == set(find(prefix+r'-\d{3}', matrix)), prefix)
        if prefix == 'API':
            check(ops == set(found), '契约条目差异')
        if prefix == 'CMP':
            for cid in found:
                check('PAGE-' in comps.split('## '+cid+' ')[1].split('\n## ')[0], cid)
        if prefix == 'PAGE':
            for pid in found:
                part = pages.split('## '+pid+' ')[1].split('\n## ')[0]
                for oid in find(r'API-\d+', part):
                    op = next(o for m in spec['paths'].values() for o in m.values() if o['operationId'] == oid)
                    check(pid in op['x-caller'], pid+' '+oid)
                for cid in find(r'CMP-\d+', part):
                    check(pid in comps.split('## '+cid+' ')[1].split('\n## ')[0], pid+' '+cid)
    print(f'任务 {len(cards)}，提示词 {len(prompts)}，依赖边 {len(edges)}，路径样本 {sum(map(len,scopes.values()))}，已登记路径交集 {conflicts}')
    print(f'模型 {dict(levels)}，操作 {len(ops)}，测试设计 {len(tids)}，本地链接 {links}，检查通过')


if __name__ == '__main__':
    main()
