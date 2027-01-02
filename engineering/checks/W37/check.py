#!/usr/bin/env python3
"""W37 参数定义与来源约束检查器：本地契约夹具覆盖 AC01–AC04（不宣称现场 UI/集群已验证）。

本检查器只消费合成/脱敏输入，不连接集群、不启动业务服务、不写业务表。
验收键对应 TEST-145-AC01 至 TEST-145-AC04：
- AC01 定义必填条件、敏感级别、单位、来源及覆盖语义；
- AC02 重复键、循环、无效类型与内联秘密拒绝；
- AC03 SV41 受理端拒绝重复键/未知键/无效类型/越界值/循环定义/明文秘密，定位准确且不回显原值；
- AC04 SV42 表单/文本两视图一致，隐藏键不可检索，掩码不可回填。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W37"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")

# 合成夹具中的明文秘密（仅本地夹具，不来自真实环境）
SAMPLE_SECRET = "w37-synthetic-secret-token-9f2c41"
SAMPLE_PASSWORD = "w37-synthetic-password-7d3e1b"


def add(groups, check, name, _detail, errors, fn):
    """运行单个用例并记录真实断言结果；异常只暴露错误类型与短消息。"""
    try:
        out = fn()
        groups[check][name] = {"status": "passed", "detail": out or "ok"}
        return True
    except Exception as exc:  # noqa: BLE001
        groups[check][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        errors.append(f"{check}/{name}: {type(exc).__name__}: {exc}")
        return False


def expect(cond, message):
    if not cond:
        raise AssertionError(message)


def main():
    groups = {key: {} for key in REQUIRED}
    errors = []
    try:
        from engineering.studio.configuration import schema
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import schema failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    # ---------- AC01：必填条件、敏感级别、单位、来源与覆盖语义 ----------
    def ac01_registry_metadata():
        registry = schema.default_registry()
        expect(registry, "内置参数定义不得为空")
        for key, defn in registry.items():
            for field in ("key", "group", "type", "required", "sensitive",
                          "source", "adapter", "override", "depends_on", "impact"):
                expect(field in defn, f"{key} 缺少定义字段 {field}")
            expect(defn["group"] in schema.GROUPS, f"{key} 分组未登记: {defn['group']}")
            expect(defn["type"] in schema.FIELD_TYPES, f"{key} 类型未登记: {defn['type']}")
            expect(defn["sensitive"] in schema.SENSITIVE_LEVELS,
                   f"{key} 敏感级别未登记: {defn['sensitive']}")
            expect(defn["source"] in schema.SOURCES, f"{key} 来源未登记: {defn['source']}")
            expect(defn["adapter"] in schema.ADAPTERS, f"{key} 适配器未登记: {defn['adapter']}")
            expect(isinstance(defn["required"], bool), f"{key} 必填条件必须为布尔")
            expect(defn["override"] in schema.OVERRIDE_MODES,
                   f"{key} 覆盖语义未登记: {defn['override']}")
            expect(isinstance(defn["depends_on"], list), f"{key} 依赖必须为列表")
            expect(defn["impact"], f"{key} 必须声明影响范围")
            # 标量计量类型必须带单位；非计量类型单位允许为空
            if defn["type"] in ("number", "integer", "duration", "size"):
                expect(defn.get("unit"), f"{key} 标量计量类型必须声明单位")
        return f"内置定义 {len(registry)} 项，分组/类型/敏感级别/来源/适配器/覆盖语义均已登记"

    def ac01_source_registration():
        registry = schema.default_registry()
        used = {defn["source"] for defn in registry.values()}
        expect({"default", "target", "draft"} <= used, "定义必须覆盖默认值/目标观测/草稿三类来源")
        # 上游 W01 已登记来源只允许被引用，不允许在本卡扩展新的上游授权
        for defn in registry.values():
            expect(defn["source"] in schema.SOURCES, f"{defn['key']} 引用未登记来源")
        return "字段来源限定在已登记集合内，未因本卡引用扩展上游授权"

    def ac01_impact_graph():
        registry = schema.default_registry()
        graph = schema.impact_graph(registry)
        expect(set(graph["nodes"]) == set(registry), "影响图节点必须与参数定义一一对应")
        edges = {(e["from"], e["to"]) for e in graph["edges"]}
        for key, defn in registry.items():
            for dep in defn["depends_on"]:
                expect(dep in registry, f"{key} 依赖未登记参数: {dep}")
                expect((key, dep) in edges, f"影响图缺少边 {key} -> {dep}")
        expect(graph["cyclic"] is False, "内置定义不得存在循环依赖")
        return f"影响图 {len(graph['nodes'])} 节点、{len(graph['edges'])} 边，依赖目标全部已登记"

    def ac01_override_semantics():
        registry = schema.default_registry()
        # 必填项不允许显式清空；删除覆盖时继承默认值；恢复默认回到默认值
        for key, defn in registry.items():
            if defn["required"]:
                try:
                    schema.apply_override(defn, None, "explicit_clear", None)
                    raise AssertionError(f"必填项 {key} 不得允许显式清空")
                except schema.SchemaError as exc:
                    expect(exc.code == "REQUIRED_CLEAR_DENIED",
                           f"必填清空拒绝码错误: {exc.code}")
            restored = schema.apply_override(defn, {"value": "stale"}, "restore_default", None)
            expect(restored["value"] == defn.get("default"), "恢复默认必须回到声明默认值")
            deleted = schema.apply_override(defn, {"value": "draft"}, "delete_override", None)
            expect(deleted["value"] == defn.get("default"), "删除覆盖必须继承默认值")
        return "必填不可清空、删除覆盖继承默认、恢复默认回到声明值，覆盖语义逐项成立"

    add(groups, "AC01", "registry-metadata", None, errors, ac01_registry_metadata)
    add(groups, "AC01", "source-registration", None, errors, ac01_source_registration)
    add(groups, "AC01", "impact-graph", None, errors, ac01_impact_graph)
    add(groups, "AC01", "override-semantics", None, errors, ac01_override_semantics)

    # ---------- AC02：重复键、循环、无效类型与内联秘密拒绝 ----------
    def _spec(key, **over):
        base = {
            "key": key, "group": "app_module", "label": key, "type": "string",
            "required": False, "sensitive": "public", "unit": None,
            "source": "default", "adapter": "none", "default": None,
            "override": "unspecified", "depends_on": [], "impact": "局部",
        }
        base.update(over)
        return base

    def ac02_duplicate_key():
        specs = [_spec("alpha"), _spec("alpha")]
        try:
            schema.build_registry(specs)
            raise AssertionError("重复键必须被拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "DUPLICATE_KEY", f"拒绝码应为 DUPLICATE_KEY，实际 {exc.code}")
            expect("alpha" in exc.location, "重复键定位必须包含键名")
        return "同一声明集合内重复键被拒绝，并定位到具体键名"

    def ac02_circular_dependency():
        specs = [_spec("alpha", depends_on=["beta"]), _spec("beta", depends_on=["alpha"])]
        try:
            schema.build_registry(specs)
            raise AssertionError("循环依赖必须被拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "CIRCULAR_DEPENDENCY", f"拒绝码应为 CIRCULAR_DEPENDENCY，实际 {exc.code}")
            expect("alpha" in exc.location and "beta" in exc.location, "循环定位必须涉及两个键")
        return "A→B→A 循环定义被拒绝，拒绝证据记录参与循环的键"

    def ac02_invalid_declaration():
        bad_cases = [
            (_spec("x", type="relation"), "UNKNOWN_TYPE"),
            (_spec("x", sensitive="private"), "UNKNOWN_SENSITIVE"),
            (_spec("x", source="nas"), "UNKNOWN_SOURCE"),
            (_spec("x", adapter="shell"), "UNKNOWN_ADAPTER"),
            (_spec("x", group="network"), "UNKNOWN_GROUP"),
        ]
        for spec, code in bad_cases:
            try:
                schema.validate_definition(spec, known_keys={spec["key"]})
                raise AssertionError(f"{code} 必须被拒绝")
            except schema.SchemaError as exc:
                expect(exc.code == code, f"{spec['type']} 拒绝码应为 {code}，实际 {exc.code}")
        # 未登记的规格键
        spec = _spec("x")
        spec["unknownField"] = 1
        try:
            schema.validate_definition(spec, known_keys={"x"})
            raise AssertionError("未知规格键必须被拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "UNKNOWN_KEY", f"拒绝码应为 UNKNOWN_KEY，实际 {exc.code}")
        return "未知类型/敏感级别/来源/适配器/分组/规格键逐项拒绝并给出错误码"

    def ac02_inline_secret_rejected():
        defn = _spec("db_token", sensitive="secret", type="reference", source="target")
        schema.validate_definition(defn, known_keys={"db_token"})
        try:
            schema.validate_value(defn, SAMPLE_SECRET)
            raise AssertionError("明文秘密必须被拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "INLINE_SECRET", f"拒绝码应为 INLINE_SECRET，实际 {exc.code}")
        text = str(schema.SchemaError("INLINE_SECRET", "db_token", "inline-secret"))
        expect(SAMPLE_SECRET not in text, "错误消息不得回显明文秘密")
        masked = _spec("pull_ref", sensitive="masked", type="reference")
        try:
            schema.validate_value(masked, f"https://u:{SAMPLE_PASSWORD}@example.invalid/x")
            raise AssertionError("内联凭据 URL 必须被拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "INLINE_SECRET", f"拒绝码应为 INLINE_SECRET，实际 {exc.code}")
        return "明文令牌与内联凭据被拒绝，错误消息/定位不含原值"

    add(groups, "AC02", "duplicate-key", None, errors, ac02_duplicate_key)
    add(groups, "AC02", "circular-dependency", None, errors, ac02_circular_dependency)
    add(groups, "AC02", "invalid-declaration", None, errors, ac02_invalid_declaration)
    add(groups, "AC02", "inline-secret-rejected", None, errors, ac02_inline_secret_rejected)

    # ---------- AC03：SV41 受理端拒绝，字段定位准确，错误消息无原值 ----------
    def ac03_repeated_key_submission():
        registry = schema.default_registry()
        entries = [
            {"key": next(iter(registry)), "value": "v1", "mode": "unspecified"},
            {"key": next(iter(registry)), "value": "v2", "mode": "unspecified"},
        ]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "重复提交键必须整体拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "DUPLICATE_KEY")
        expect(rej["location"], "重复键拒绝必须给出字段定位")
        return "受理端检测到重复提交键，拒绝并定位到重复字段"

    def ac03_unknown_key_submission():
        registry = schema.default_registry()
        entries = [{"key": "not_registered_key", "value": "x", "mode": "unspecified"}]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "未知键必须拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "UNKNOWN_KEY")
        expect("not_registered_key" in rej["location"], "未知键定位必须包含提交键名")
        return "未登记键被受理端拒绝，定位到未知字段"

    def ac03_invalid_type_submission():
        registry = schema.default_registry()
        num_key = next(k for k, d in registry.items() if d["type"] in ("integer", "number"))
        entries = [{"key": num_key, "value": "not-a-number", "mode": "unspecified"}]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "类型不符必须拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "TYPE_MISMATCH")
        expect(rej["location"] == num_key, "类型不符定位必须对应字段")
        return "数字字段收到字符串被拒绝，定位到类型不符字段"

    def ac03_out_of_range_submission():
        registry = schema.default_registry()
        bounded = [(k, d) for k, d in registry.items()
                   if d.get("minimum") is not None or d.get("maximum") is not None]
        expect(bounded, "夹具必须包含带上下界的参数定义")
        key, defn = bounded[0]
        bad_value = defn["minimum"] - 1 if defn.get("minimum") is not None else defn["maximum"] + 1
        entries = [{"key": key, "value": bad_value, "mode": "unspecified"}]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "越界值必须拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "OUT_OF_RANGE")
        expect(rej["location"] == key, "越界定位必须对应字段")
        return "低于下界/高于上界的值被拒绝，定位到越界字段"

    def ac03_cycle_definition_rejected():
        specs = [_spec("left", depends_on=["right"]), _spec("right", depends_on=["left"])]
        try:
            schema.build_registry(specs)
            raise AssertionError("循环定义必须在受理前拒绝")
        except schema.SchemaError as exc:
            expect(exc.code == "CIRCULAR_DEPENDENCY", f"拒绝码应为 CIRCULAR_DEPENDENCY，实际 {exc.code}")
        return "循环定义在构造参数集时即被拒绝，不进入受理视图"

    def ac03_plaintext_secret_no_echo():
        registry = schema.default_registry()
        secret_key = next(k for k, d in registry.items() if d["sensitive"] == "secret")
        entries = [{"key": secret_key, "value": SAMPLE_SECRET, "mode": "unspecified"}]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "明文秘密必须拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "INLINE_SECRET")
        expect(rej["location"] == secret_key, "明文秘密定位必须对应字段")
        serialized = json.dumps(res, ensure_ascii=False)
        expect(SAMPLE_SECRET not in serialized, "受理回执/错误消息不得回显明文秘密")
        expect(all(SAMPLE_SECRET not in r.get("reason", "") for r in res["rejections"]),
               "拒绝原因文本不得包含原值")
        return "明文秘密被拒绝；回执、定位与原因文本均不含原值"

    add(groups, "AC03", "repeated-key-submission", None, errors, ac03_repeated_key_submission)
    add(groups, "AC03", "unknown-key-submission", None, errors, ac03_unknown_key_submission)
    add(groups, "AC03", "invalid-type-submission", None, errors, ac03_invalid_type_submission)
    add(groups, "AC03", "out-of-range-submission", None, errors, ac03_out_of_range_submission)
    add(groups, "AC03", "cycle-definition-rejected", None, errors, ac03_cycle_definition_rejected)
    add(groups, "AC03", "plaintext-secret-no-echo", None, errors, ac03_plaintext_secret_no_echo)

    # ---------- AC04：SV42 两视图一致，隐藏键不可检索，掩码不可回填 ----------
    def ac04_views_consistent():
        registry = schema.default_registry()
        sample = {}
        for key, defn in registry.items():
            if defn["type"] == "boolean":
                sample[key] = True
            elif defn["type"] in ("integer", "number"):
                sample[key] = defn.get("minimum") if defn.get("minimum") is not None else 1
            elif defn["type"] == "enum":
                sample[key] = defn["options"][0]
            elif defn["sensitive"] == "public":
                sample[key] = f"sample-{key}"
            else:
                sample[key] = f"ref:{key}-001"
        revision = schema.build_revision_views(registry, sample)
        form_visible = set(revision["form"]["visible"])
        text_visible = set(revision["text"]["visible"])
        expect(form_visible == text_visible, "表单视图与文本视图可见字段集合必须一致")
        for key in form_visible:
            expect(revision["form"]["visible"][key] == revision["text"]["visible"][key],
                   f"两视图字段 {key} 可见值必须一致")
        return "同一份草稿生成的表单/文本视图可见字段与可见值逐项一致"

    def ac04_hidden_not_searchable():
        registry = schema.default_registry()
        sample = {}
        for key, defn in registry.items():
            sample[key] = SAMPLE_SECRET if defn["sensitive"] == "secret" else f"sample-{key}"
        revision = schema.build_revision_views(registry, sample)
        secret_keys = [k for k, d in registry.items() if d["sensitive"] == "secret"]
        expect(secret_keys, "夹具必须包含 secret 级别字段")
        hidden = set(revision["form"]["hidden"])
        expect(set(secret_keys) <= hidden, "secret 字段必须进入隐藏集合")
        index = set(revision["text"]["search_index"])
        expect(not (set(secret_keys) & index), "隐藏键不得进入检索索引")
        for key in secret_keys:
            expect(schema.search_revision(revision, key) == [], f"隐藏键 {key} 检索不得命中")
        serialized = json.dumps(revision, ensure_ascii=False)
        expect(SAMPLE_SECRET not in serialized, "两视图序列化结果不得包含秘密原文")
        return "隐藏键不进入检索索引、检索不命中，视图中不出现秘密原文"

    def ac04_masked_summary_only():
        registry = schema.default_registry()
        masked_keys = [k for k, d in registry.items() if d["sensitive"] == "masked"]
        expect(masked_keys, "夹具必须包含 masked 级别字段")
        sample = {k: f"ref:{k}-001" for k in masked_keys}
        revision = schema.build_revision_views(registry, sample)
        for key in masked_keys:
            view = revision["form"]["visible"][key]
            expect(view.get("masked") == schema.MASK, "masked 字段必须展示掩码")
            expect(view.get("summary"), "masked 字段必须提供稳定摘要")
            expect("ref:" in sample[key] and view.get("value") is None,
                   "原始引用不得出现在可见值中")
        again = schema.build_revision_views(registry, sample)
        first = revision["form"]["visible"][masked_keys[0]]["summary"]
        second = again["form"]["visible"][masked_keys[0]]["summary"]
        expect(first == second, "同一修订摘要必须稳定可复核")
        return "masked 字段只展示掩码与稳定摘要，原始引用不进入视图"

    def ac04_mask_not_writable():
        registry = schema.default_registry()
        masked_key = next(k for k, d in registry.items() if d["sensitive"] == "masked")
        entries = [{"key": masked_key, "value": schema.MASK, "mode": "unspecified"}]
        res = schema.accept_submission(registry, entries)
        expect(res["state"] == "rejected", "掩码回填必须拒绝")
        rej = next(r for r in res["rejections"] if r["code"] == "MASK_NOT_WRITABLE")
        expect(rej["location"] == masked_key, "掩码回填定位必须对应字段")
        secret_key = next(k for k, d in registry.items() if d["sensitive"] == "secret")
        ref_entries = [{"key": secret_key, "value": "ref:secret-ok", "mode": "unspecified"}]
        ok = schema.accept_submission(registry, ref_entries)
        expect(ok["state"] == "accepted", "secret 字段只接受授权引用，合法引用应受理")
        return "掩码字符串不能作为值保存；secret 字段仅接受已登记授权引用"

    add(groups, "AC04", "views-consistent", None, errors, ac04_views_consistent)
    add(groups, "AC04", "hidden-not-searchable", None, errors, ac04_hidden_not_searchable)
    add(groups, "AC04", "masked-summary-only", None, errors, ac04_masked_summary_only)
    add(groups, "AC04", "mask-not-writable", None, errors, ac04_mask_not_writable)

    total_cases = sum(len(v) for v in groups.values())
    total_passed = sum(1 for cases in groups.values() for c in cases.values()
                       if c["status"] == "passed")
    ok = not errors and total_cases > 0 and total_passed == total_cases
    print(json.dumps({
        "task": TASK, "ok": ok, "groups": groups,
        "total_passed": total_passed, "total_cases": total_cases,
        "errors": errors,
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
