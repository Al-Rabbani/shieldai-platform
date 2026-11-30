"""The disclosure channel has to resolve, not merely exist.

Measured 30 Nov 2026 while building this: api and app served a well-formed RFC 9116 security.txt whose Policy URL
answered 404, www and the apex both pointed at this host with a certificate covering only app.* so the main domain
failed TLS entirely, and no control measured any of it. These guards hold the published artifact, the certificate it
depends on and the document it points at.
"""
import importlib.util
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
NGX_OS = ROOT / "config/nginx/gds-os"
NGX_API = ROOT / "config/nginx/gds-api"
POLICY = ROOT / "docs/security/vulnerability-disclosure-policy.md"
PAGE = ROOT / "config/disclosure/vulnerability-disclosure.html"

spec = importlib.util.spec_from_file_location("assess_disclosure_guard", ASSESS)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_the_policy_document_covers_every_section_the_collector_requires():
    text = POLICY.read_text()
    src = ASSESS.read_text()
    collector = src.split("def chk_disclosure_channel")[1].split("\ndef ")[0]
    required = re.findall(r'"(## [^"]+)"', collector)
    assert len(required) == 6, f"expected six required sections, found {required}"
    missing = [h for h in required if h not in text]
    assert not missing, f"the collector requires sections the document does not carry: {missing}"


def test_the_policy_document_states_its_limits():
    """A disclosure policy with no limitations section is a marketing page."""
    text = POLICY.read_text().lower()
    for claim in ("no bounty", "no encrypted channel", "mailbox"):
        assert claim in text, f"the policy does not state: {claim}"


def test_the_published_page_is_served_by_the_release():
    assert PAGE.exists(), "no disclosure page is shipped"
    page = PAGE.read_text()
    assert "president@globaldigitalstreams.com" in page
    deploy = (ROOT / "scripts/ops/deploy.sh").read_text()
    assert "config/disclosure" in deploy, "deploy does not install the disclosure page"
    assert "/var/www/disclosure" in deploy


def test_both_vhosts_serve_the_policy_url():
    for path in (NGX_OS, NGX_API):
        assert "location = /vulnerability-disclosure" in path.read_text(), f"{path.name} does not serve the policy"


def test_the_main_domain_does_not_borrow_the_app_certificate():
    """www and the apex pointed here with the app certificate, so https://www.* failed with a name mismatch."""
    text = NGX_OS.read_text()
    marker = "# GDS OS — www.globaldigitalsecurity.io (marketing placeholder)"
    block = text[text.index(marker):]
    block = block[: block.index("\n}\n")]
    assert "live/www.globaldigitalsecurity.io" in block, "the www block does not use the www certificate"
    assert "live/app.globaldigitalsecurity.io" not in block, "the www block still borrows the app certificate"


def test_the_port_80_block_can_answer_an_acme_challenge():
    """A server-level `return` runs before location matching and refuses the challenge, which cost a cycle."""
    text = NGX_OS.read_text()
    tail = text[text.index("    listen 80;\n    server_name www.globaldigitalsecurity.io"):]
    assert "location ^~ /.well-known/acme-challenge/" in tail, "no ACME location on port 80"
    assert "    return 404;\n" not in tail, "a server-level return would refuse the ACME challenge"


def test_the_published_security_txt_has_not_expired():
    """RFC 9116 requires an Expires, and an expired security.txt is worse than none."""
    text = NGX_OS.read_text()
    stamps = re.findall(r"Expires: ([0-9T:.Z-]+)", text)
    assert stamps, "no Expires is published"
    for stamp in set(stamps):
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        days = (when - datetime.now(timezone.utc)).days
        assert days >= 30, f"the published security.txt expires in {days} days and must be renewed"


def test_the_three_controls_are_wired_to_what_they_measure():
    wanted = {"ID.RA-05": "risk_register", "ID.RA-06": "risk_register", "ID.RA-08": "disclosure_channel"}
    cat = (ROOT / "scripts/ops/catalogue_nist_csf.py").read_text()
    for control, collector in wanted.items():
        row = cat[cat.index(f'("{control}"'):]
        row = row[: row.index('),')]
        assert collector in row, f"{control} is not wired to {collector}"
    assert "disclosure_channel" in mod.COLLECTORS
