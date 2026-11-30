from pathlib import Path
p = Path("/opt/gds-os/config/cron/root.crontab")
s = p.read_text()
anchor = "42 5 * * * cd /opt/gds-os && set -a && . /opt/.env 2>/dev/null && set +a && PYTHONPATH=/opt/gds-os/apps/api ./apps/api/venv/bin/python scripts/ops/source_code_access.py >> /var/log/gds-source-access.log 2>&1\n"
assert s.count(anchor) == 1, "cron anchor not found"
block = ("# A supplier that has been unreachable for a week and one serving traffic look identical in a register nobody\n"
         "# measures, so every provider is probed daily and the history is what DE.CM-06 and MANAGE-3.1 read.\n"
         "48 5 * * * cd /opt/gds-os && set -a && . /opt/.env 2>/dev/null && set +a && PYTHONPATH=/opt/gds-os/apps/api "
         "./apps/api/venv/bin/python scripts/ops/supplier_health.py >> /var/log/gds-supplier-health.log 2>&1\n")
if "supplier_health.py" in s:
    print("already scheduled")
else:
    p.write_text(s.replace(anchor, anchor + block, 1))
    print("supplier probe scheduled daily at 05:48")
