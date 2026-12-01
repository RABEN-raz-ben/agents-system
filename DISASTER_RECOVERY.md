# Disaster recovery

Keep a printed or encrypted offline copy of the release SHA, disk-unlock procedure, trusted backup manifest digest, role-key recovery location, model revisions and SSH/tailnet recovery contacts. Keep secrets separate from the data snapshot.

| Incident | First action | Evidence before resuming |
|---|---|---|
| Power loss or reboot | Restore power, unlock encrypted storage from the trusted console when required, and check the right volumes mounted. Inspect the systemd service and the previous boot journal. | Health endpoint, authenticated readiness, old task digest, known file and a new synthetic job. Unfinished jobs should be interrupted. Inspect executing approvals manually. |
| Missing disk, corrupt SQLite or full filesystem | Stop the service and scheduled submissions. Preserve the failing disk, SQLite files and logs. Verify free space and mount identity. | Restore a verified backup to a **fresh project**. Compare known records, file contents and a historical task digest on the new volume. |
| Bad release or model | Stop admissions. Preserve new writes, config and model digests. | Select the old release and project or previous tested local model. Run local inference and the quality/load check. |
| Lost or exposed role keys | Isolate remote access, rotate all affected keys in the protected config, and recreate the app with trusted keys. | Old key receives 401 and a newly authorized role gets only its documented access. Review local audit and provider ledgers. |
| Host destroyed or stolen | Revoke the host from the tailnet, revoke provider keys where applicable, reinstall the verified OS on replacement hardware. | Restore encrypted backups, install trusted weights, re-enroll only the intended host, test both allowed and denied devices. |

## Commands on Ubuntu

Use a trusted administrator shell in /opt/relay. Adjust the project and port to the installed values.

```sh
systemctl status relay-workbench.service --no-pager
journalctl -u relay-workbench.service -b --no-pager -n 100
journalctl -u relay-workbench.service -b -1 --no-pager -n 100
df -h / /var/lib/docker
docker compose -p relay-workbench --profile '*' ps -a
curl --fail http://127.0.0.1:8780/healthz
docker compose -p relay-workbench exec -T app python -m scripts.check_server
```

A Docker health check can report unhealthy while its process still runs. Restart policies restart exited containers. Inspect diagnostics, correct the cause and restart the service when a running but unhealthy instance needs intervention. On a reboot that cannot unlock encrypted disks automatically, restoration of AC power alone does not bring the app online. Arrange local console access, a UPS and a tested unlock policy.

Rehearse twice on the purchased server: a normal controlled reboot with a pending job, then a **disposable data** recovery drill with the original disk or volume retained. Never use a deliberate power cut against the only copy of personal data. Record recovery-point age, unlock-to-service time, time to restore, digest and failed checks. [Transfer and rollback](MIGRATION_GUIDE.md) · [Backup](BACKUP_AND_RECOVERY.md)

When staging or rolling back, keep the original stopped before any second copy can run the same schedules. Start the new copy with `RELAY_AUTOMATIONS_DISABLED=1`, verify restored records over authenticated HTTP, and check pending approvals and missed or uncertain runs. Restore an older release using its verified pre-upgrade snapshot in a fresh directory or volume. Keep new writes available for manual reconciliation. Rotate role or webhook keys when required and repeat the allowed and denied access checks before authorizing automation. [Server acceptance](docs/SERVER_ACCEPTANCE.md)
