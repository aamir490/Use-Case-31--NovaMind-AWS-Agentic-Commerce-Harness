"""Read-only IAM Access Analyzer validation for local candidates or deployed roles."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = (ROOT / "infrastructure/template.yaml", ROOT / "infrastructure/phase-b-harness.yaml")
ROLE_NAMES = (
    "novamind-commerce-dev-api-role",
    "novamind-commerce-dev-worker-role",
    "novamind-commerce-dev-tools-role",
    "novamind-commerce-dev-hooks-role",
    "novamind-commerce-dev-gateway-role",
    "novamind-commerce-dev-harness-role",
)
ACCOUNT = "123456789012"
REGION = "us-east-1"


class CfnLoader(yaml.SafeLoader):
    pass


def _intrinsic(loader: CfnLoader, suffix: str, node: yaml.Node) -> dict[str, Any]:
    key = "Fn::" + suffix if suffix in {"Sub", "GetAtt", "Join", "Select", "If", "Equals", "Not", "GetAZs", "ImportValue", "FindInMap", "Split", "Base64", "Cidr", "Transform"} else suffix
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {key: value}


CfnLoader.add_multi_constructor("!", _intrinsic)


def load_templates() -> list[dict[str, Any]]:
    return [yaml.load(path.read_text(encoding="utf-8"), Loader=CfnLoader) for path in TEMPLATES]


def placeholder_arn(name: str) -> str:
    if name == "ShopifySecretArn":
        return f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:placeholder"
    if name == "HarnessArn":
        return f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:harness/placeholder"
    if "Gateway" in name:
        return f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/placeholder"
    if name in {"Api", "Worker", "Tools", "Hooks", "HooksLambdaArn"}:
        return f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:placeholder"
    if name == "StateTable":
        return f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/placeholder"
    return f"arn:aws:iam::{ACCOUNT}:role/placeholder"


def resolve(value: Any) -> Any:
    if isinstance(value, list):
        return [resolve(item) for item in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1:
        key, inner = next(iter(value.items()))
        if key == "Ref":
            return {"AWS::AccountId": ACCOUNT, "AWS::Region": REGION, "AWS::Partition": "aws"}.get(inner, placeholder_arn(str(inner)))
        if key == "Fn::GetAtt":
            name, attr = inner if isinstance(inner, list) else str(inner).split(".", 1)
            if attr == "Arn":
                return placeholder_arn(str(name))
            return "placeholder"
        if key == "Fn::Sub":
            template = inner[0] if isinstance(inner, list) else inner
            variables = resolve(inner[1]) if isinstance(inner, list) and len(inner) > 1 else {}
            def replace(match: re.Match[str]) -> str:
                token = match.group(1)
                if token in variables:
                    return str(variables[token])
                if token.startswith("AWS::"):
                    return str(resolve({"Ref": token}))
                resource, dot, attribute = token.partition(".")
                return placeholder_arn(resource) if dot and attribute == "Arn" else str(resolve({"Ref": resource}))
            return re.sub(r"\$\{([^}]+)\}", replace, str(template))
        if key == "Fn::Join":
            delimiter, items = inner
            return str(delimiter).join(str(resolve(item)) for item in items)
        if key == "Condition":
            return True
    return {key: resolve(inner) for key, inner in value.items()}


def local_documents() -> list[tuple[str, str, str, dict[str, Any]]]:
    docs: list[tuple[str, str, str, dict[str, Any]]] = []
    templates = load_templates()
    role_names = {
        logical_id: str(resource.get("Properties", {}).get("RoleName", logical_id))
        for template in templates
        for logical_id, resource in template.get("Resources", {}).items()
        if resource.get("Type") == "AWS::IAM::Role"
    }
    for template in templates:
        for logical_id, resource in template.get("Resources", {}).items():
            props = resource.get("Properties", {})
            if resource.get("Type") == "AWS::IAM::Role":
                role = str(props.get("RoleName", logical_id))
                trust = resolve(props.get("AssumeRolePolicyDocument", {}))
                docs.append((role, "trust", "RESOURCE_POLICY", trust))
                for policy in props.get("Policies", []):
                    docs.append((role, str(policy.get("PolicyName", "inline")), "IDENTITY_POLICY", resolve(policy.get("PolicyDocument", {}))))
            elif resource.get("Type") == "AWS::IAM::Policy":
                for role in props.get("Roles", []):
                    role_name = role_names.get(role.get("Ref"), str(resolve(role))) if isinstance(role, dict) else str(resolve(role))
                    docs.append((role_name, str(props.get("PolicyName", logical_id)), "IDENTITY_POLICY", resolve(props.get("PolicyDocument", {}))))
    return docs


def aws_json(args: list[str]) -> dict[str, Any]:
    result = subprocess.run(["aws", *args, "--profile", "novamind", "--region", REGION, "--output", "json"], check=True, capture_output=True, text=True)
    return json.loads(result.stdout or "{}")


def deployed_documents() -> list[tuple[str, str, str, dict[str, Any]]]:
    docs: list[tuple[str, str, str, dict[str, Any]]] = []
    for role_name in ROLE_NAMES:
        role_data = aws_json(["iam", "get-role", "--role-name", role_name])["Role"]
        docs.append((role_name, "trust", "RESOURCE_POLICY", role_data["AssumeRolePolicyDocument"]))
        for policy_name in aws_json(["iam", "list-role-policies", "--role-name", role_name]).get("PolicyNames", []):
            doc = aws_json(["iam", "get-role-policy", "--role-name", role_name, "--policy-name", policy_name])["PolicyDocument"]
            docs.append((role_name, policy_name, "IDENTITY_POLICY", doc))
        for attached in aws_json(["iam", "list-attached-role-policies", "--role-name", role_name]).get("AttachedPolicies", []):
            policy = aws_json(["iam", "get-policy", "--policy-arn", attached["PolicyArn"]])["Policy"]
            version = aws_json(["iam", "get-policy-version", "--policy-arn", attached["PolicyArn"], "--version-id", policy["DefaultVersionId"]])
            docs.append((role_name, attached["PolicyName"], "IDENTITY_POLICY", version["PolicyVersion"]["Document"]))
    return docs


def validate(documents: list[tuple[str, str, str, dict[str, Any]]], mode: str) -> int:
    failures = 0
    for role, name, policy_type, document in documents:
        label = f"{mode}: {role} / {name} ({policy_type})"
        try:
            result = aws_json(["accessanalyzer", "validate-policy", "--policy-type", policy_type, "--policy-document", json.dumps(document, separators=(",", ":")), *(["--validate-policy-resource-type", "AWS::IAM::AssumeRolePolicyDocument"] if name == "trust" else [])])
        except subprocess.CalledProcessError as exc:
            print(f"FAIL {label}: {exc.stderr.strip()}")
            failures += 1
            continue
        findings = result.get("findings", [])
        errors = [item for item in findings if item.get("findingType") == "ERROR"]
        print(f"{'FAIL' if errors else 'PASS'} {label}: {len(findings)} finding(s), {len(errors)} error(s)")
        for item in findings:
            print(f"  {item.get('findingType')}: {item.get('issueCode')} â€” {item.get('findingDetails', '')}")
        failures += bool(errors)
    return int(failures > 0)


def main() -> int:
    global REGION
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("placeholders", "deployed"), default="placeholders")
    parser.add_argument("--region", default=REGION, help="AWS Region for actual IAM reads in deployed mode")
    args = parser.parse_args()
    REGION = args.region
    if args.mode == "placeholders":
        print("PLACEHOLDER ARN VALIDATION: resolves local CloudFormation candidates using synthetic us-east-1/account ARNs; findings do not validate deployed role or resource ARNs.")
        docs = local_documents()
    else:
        print("ACTUAL DEPLOYED ARN VALIDATION: reads role trust, inline policies, and attached managed policy versions from IAM, then validates those documents; no IAM writes are performed.")
        docs = deployed_documents()
    if not docs:
        print("No IAM documents found.", file=sys.stderr)
        return 2
    return validate(docs, args.mode)


if __name__ == "__main__":
    raise SystemExit(main())

