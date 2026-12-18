"""OpenAPI fingerprint/diff tests."""

from app.agent.openapi_diff import diff_contracts, fingerprint_contract, parse_openapi


def _spec_v1() -> dict:
    return {
        "openapi": "3.0.0",
        "info": {"title": "Payments", "version": "1.0.0"},
        "paths": {
            "/v1/charges": {
                "post": {
                    "operationId": "createCharge",
                    "parameters": [
                        {"name": "currency", "in": "query", "required": False},
                        {"name": "amount", "in": "query", "required": True},
                    ],
                    "responses": {"200": {}, "402": {}},
                }
            },
            "/v1/legacy": {"get": {"responses": {"200": {}}}},
        },
        "components": {
            "schemas": {
                "Charge": {
                    "type": "object",
                    "properties": {"id": {}, "amount": {}, "legacy_flag": {}},
                    "required": ["id"],
                }
            }
        },
    }


def _spec_v2_breaking() -> dict:
    spec = _spec_v1()
    spec["info"] = {"title": "Payments", "version": "2.0.0"}
    # /v1/legacy removed; currency param removed; customer now required;
    # 402 response removed; schema property removed + required added.
    del spec["paths"]["/v1/legacy"]
    post = spec["paths"]["/v1/charges"]["post"]
    post["parameters"] = [
        {"name": "amount", "in": "query", "required": True},
        {"name": "customer", "in": "query", "required": True},
    ]
    post["responses"] = {"200": {}}
    spec["components"]["schemas"]["Charge"] = {
        "type": "object",
        "properties": {"id": {}, "amount": {}, "receipt_email": {}},
        "required": ["id", "receipt_email"],
    }
    return spec


def test_identical_specs_have_no_changes() -> None:
    fp = fingerprint_contract(_spec_v1())
    diff = diff_contracts(fp, fingerprint_contract(_spec_v1()))
    assert diff.changes == []
    assert diff.severity == "INFO"
    assert diff.has_breaking is False


def test_breaking_diff_classifies_changes() -> None:
    diff = diff_contracts(
        fingerprint_contract(_spec_v1()), fingerprint_contract(_spec_v2_breaking())
    )
    kinds = {c.kind for c in diff.changes}
    assert "endpoint_removed" in kinds
    assert "parameter_removed" in kinds
    assert "parameter_added_required" in kinds
    assert "response_removed" in kinds
    assert "schema_property_removed" in kinds
    assert "schema_property_added_required" in kinds
    assert "version_changed" in kinds
    assert diff.has_breaking is True
    assert diff.severity == "BREAKING"
    removed = next(c for c in diff.changes if c.kind == "endpoint_removed")
    assert removed.path == "/v1/legacy"
    assert removed.breaking is True


def test_additive_diff_is_non_breaking() -> None:
    v2 = _spec_v1()
    v2["paths"]["/v1/charges"]["post"]["parameters"].append(
        {"name": "coupon", "in": "query", "required": False}
    )
    v2["paths"]["/v1/refunds"] = {"post": {"responses": {"200": {}}}}
    diff = diff_contracts(fingerprint_contract(_spec_v1()), fingerprint_contract(v2))
    assert diff.changes
    assert all(not c.breaking for c in diff.changes)
    assert diff.severity == "NON_BREAKING"


def test_parse_openapi_json_yaml_and_garbage() -> None:
    assert parse_openapi('{"openapi": "3.0.0", "paths": {}}') is not None
    assert parse_openapi(b'{"swagger": "2.0", "paths": {}}') is not None
    yaml_doc = "openapi: 3.0.0\ninfo:\n  title: T\n  version: '1'\npaths: {}\n"
    assert parse_openapi(yaml_doc) is not None
    assert parse_openapi("<html>not a spec</html>") is None
    assert parse_openapi({"hello": "world"}) is None
    assert parse_openapi("") is None


def test_fingerprint_is_trimmed() -> None:
    spec = _spec_v1()
    spec["paths"]["/v1/charges"]["post"]["summary"] = "Create a charge"
    spec["paths"]["/v1/charges"]["post"]["description"] = "Long text"
    fp = fingerprint_contract(spec)
    op = fp["paths"]["/v1/charges"]["post"]
    assert set(op.keys()) == {
        "operationId",
        "parameters",
        "request_body_required",
        "responses",
    }
