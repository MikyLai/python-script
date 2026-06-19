import os
import sys
from pathlib import Path
from typing import Any

import yaml

TEMPLATE_PROJECT = "app/itc-93939/azure/lights-off"
REF = "1.0.0"
ENV = os.getenv("ENV", "dev")

SHUTDOWN_ORDER = [
    "aca",
    "aks",
    "vm",
    "vmss",
    "kusto",
    "psql",
    "sqlmi",
]

SUPPORTED_SERVICES: dict[str, dict[str, Any]] = {
    "aca": {
        "template": "/templates/aca/aca-pwr-mgmt.yml",
        "stage": "aca-shutdown",
        "job": "containerapp-power-management",
        "needs": [],
    },
    "aks": {
        "template": "/templates/aks/aks-pwr-mgmt.yml",
        "stage": "aks-shutdown",
        "job": "aks-power-management",
        "needs": ["vault-auth-power-mgmt", "azure-auth-test"],
    },
    "vm": {
        "template": "/templates/vm/vm-pwr-mgmt.yml",
        "stage": "vm-shutdown",
        "job": "vm-power-management",
        "needs": ["vault-auth-power-mgmt", "azure-auth-test"],
    },
    "vmss": {
        "template": "/templates/vmss/vmss-pwr-mgmt.yml",
        "stage": "vmss-shutdown",
        "job": "vmss-power-management",
        "needs": ["vault-auth-vmss-power-mgmt", "azure-auth-test-vmss"],
    },
    "kusto": {
        "template": "/templates/kusto/kusto-pwr-mgmt.yml",
        "stage": "kusto-shutdown",
        "job": "kusto-power-management",
        "needs": ["vault-auth-kusto-power-mgmt", "azure-auth-test-kusto"],
    },
    "psql": {
        "template": "/templates/postgresql/postgresql-pwr-mgmt.yml",
        "stage": "psql-shutdown",
        "job": "psql-power-management",
        "needs": ["vault-auth-psql-power-mgmt", "azure-auth-test-psql"],
    },
    "sqlmi": {
        "template": "/templates/sql-mi/sql-mi-pwr-mgmt.yml",
        "stage": "sqlmi-power-management",
        "job": None,
        "needs": [],
    },
}


def normalize_services(raw_services: Any) -> list[str]:
    if not isinstance(raw_services, list):
        raise ValueError("services must be a list")

    services = []

    for item in raw_services:
        service = str(item).strip().lower()

        if service:
            services.append(service)

    if not services:
        raise ValueError("services cannot be empty")

    unknown = [
        service
        for service in services
        if service not in SUPPORTED_SERVICES
    ]

    if unknown:
        supported = ", ".join(SHUTDOWN_ORDER)

        raise ValueError(
            f"Unsupported service(s): {unknown}. Supported: {supported}"
        )

    services_set = set(services)
    return [
        service
        for service in SHUTDOWN_ORDER
        if service in services_set
    ]


def build_include_entry(service: str) -> list[str]:
    return [
        "",
        f"  # {service.upper()} Power Management Template",
        f"  - project: '{TEMPLATE_PROJECT}'",
        f"    ref: {REF}",
        f"    file: '{SUPPORTED_SERVICES[service]['template']}'",
    ]


def find_previous_job(
    service: str,
    requested_services: list[str],
) -> str | None:
    previous_job = None
    requested_set = set(requested_services)

    for candidate in SHUTDOWN_ORDER:
        if candidate == service:
            break

        if candidate in requested_set:
            job = SUPPORTED_SERVICES[candidate].get("job")

            if job:
                previous_job = job

    return previous_job


def build_job_override_section(service: str, requested_services: list[str]) -> list[str]:
    service_definition = SUPPORTED_SERVICES[service]
    job = service_definition.get("job")

    if not job:
        return []

    lines = [
        "",
        f"{job}:",
        f"  stage: {service_definition['stage']}",
    ]

    needs = list(service_definition.get("needs", []))

    previous_job = find_previous_job(service, requested_services)

    if previous_job:
        needs.append({
            "job": previous_job,
            "optional": True,
        })

    if needs:
        lines.append("  needs:")

        for need in needs:
            if isinstance(need, dict):
                lines.append(f"    - job: {need['job']}")
                lines.append("      optional: true")
            else:
                lines.append(f"    - {need}")

    return lines


def build_variable_section(
    config: dict[str, Any],
    extra_vars: dict[str, Any],
) -> list[str]:

    app_id = str(
        config.get("app_id", "")
    ).strip()

    az_account = str(
        config.get("az_account", "")
    ).strip()

    if not app_id:
        raise ValueError("app_id is required")

    if not az_account:
        raise ValueError("az_account is required")

    lines = [
        "",
        "# Configure variables for your project",
        "variables:",
        f'  ENV: "{ENV}"',
        f'  AZURE_ACCOUNT: "{az_account}"',
        f'  ASSET_ID: "{app_id}"',
    ]

    for key, value in extra_vars.items():
        lines.append(
            f'  {key}: "{value}"'
        )

    return lines


def main() -> int:

    config_path = Path(
        f"env/{ENV}/app.yml"
    )

    config = yaml.safe_load(
        config_path.read_text(
            encoding="utf-8"
        )
    )

    services = normalize_services(
        config["services"]
    )

    extra_vars = {
        key: value
        for key, value in config.items()
        if key not in {
            "app_id",
            "az_account",
            "services",
        }
    }

    extra_info = f", extra_vars={extra_vars}" if extra_vars else ""
    print(
        f"Generating pipeline for "
        f"app_id={config['app_id']}, "
        f"az_account={config['az_account']}, "
        f"services={services}"
        f"{extra_info}"
    )

    lines: list[str] = [
        "include:",
        "  # REQUIRED: Vault Service Template",
        "  - project: 'ci/stable/security/vault-service'",
        "    ref: 5.3.3",
        "    file: 'templates/vault-service.yml'",
    ]

    for ser in services:
        lines.extend(build_include_entry(ser))

    lines.extend([
        "",
        "stages:",
        "  - .pre",
        "  - vault-auth",
    ])

    for ser in services:
        lines.append(f"  - {SUPPORTED_SERVICES[ser]['stage']}")

    for ser in services:
        lines.extend(build_job_override_section(ser, services))

    lines.extend(build_variable_section(config, extra_vars))

    output_path = Path("generated-child-pipeline.yml")

    output_path.write_text(
        "\n".join(lines).rstrip() + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(
        f"{output_path} generated successfully"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())

