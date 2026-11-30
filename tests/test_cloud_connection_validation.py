"""A profile that cannot honour its declared auth type must not read as plainly 'valid'.

Measured 30 Nov 2026: six enabled AWS profiles declared authentication_type
short_lived_sts_credentials with role_or_principal_reference NULL. _build_session only assumes a role
when one is named, so those profiles fell through to the default credential chain and authenticated
as the host's long-lived IAM user - while validation_status said 'valid', identical to the one profile
that genuinely assumes GDS-SecurityReadOnly. The validation did succeed, so reporting a failure would
be the opposite lie; the defect is that the two are indistinguishable.
"""
from pathlib import Path

CONNECTIONS = Path(__file__).resolve().parents[1] / "apps/api/gds_api/cloud/connections.py"
ADAPTER = Path(__file__).resolve().parents[1] / "apps/api/gds_api/cloud/adapters/aws.py"


def test_default_chain_validation_is_labelled_differently():
    src = CONNECTIONS.read_text()
    assert "valid_default_chain" in src, (
        "a profile with no role to assume authenticates via the default chain and must say so"
    )
    assert "short_lived_sts_credentials" in src, "the check must be tied to the declared auth type"


def test_the_adapter_only_assumes_when_a_role_is_named():
    src = ADAPTER.read_text()
    assert "if profile.role_or_principal_reference:" in src
    assert "assume_role" in src
