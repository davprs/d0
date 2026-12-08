#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
: "${D0_KUBE_RELEASE:?Set D0_KUBE_RELEASE to the deployed Helm release prefix}"
: "${D0_KUBE_NAMESPACE:?Set D0_KUBE_NAMESPACE to the owned test namespace}"
release=$D0_KUBE_RELEASE
namespace=$D0_KUBE_NAMESPACE
run_id=$(cat /proc/sys/kernel/random/uuid | cut -c1-12)
run_label=d0.dev/matomo-operations-run
temporary_root=${D0_ACCEPTANCE_TMPDIR:-${TMPDIR:-$PWD/.runtime}}
mkdir -p "$temporary_root"
work=$(mktemp -d "$temporary_root/d0-matomo-kubernetes.XXXXXX")
timeout_seconds=${D0_KUBE_MATOMO_TIMEOUT:-600}
archive_job="d0-matomo-archive-$run_id"
retention_job="d0-matomo-retention-$run_id"
backup_job="d0-matomo-backup-$run_id"
rights_pod="d0-matomo-rights-$run_id"
snapshot_pod="d0-matomo-snapshot-$run_id"
upgrade_failure_pod="d0-matomo-upgrade-fail-$run_id"
upgrade_success_pod="d0-matomo-upgrade-ok-$run_id"
restore_pod="d0-matomo-restore-$run_id"
restore_db="d0-matomo-restore-db-$run_id"
restore_data="d0-matomo-restore-data-$run_id"
restore_policy="d0-matomo-restore-net-$run_id"
visitor=$(cat /proc/sys/kernel/random/uuid | tr -d '-' | cut -c1-16)
sentinel=$(cat /proc/sys/kernel/random/uuid)
visit=
snapshot=

cleanup() {
  original_status=$?
  trap - EXIT HUP INT TERM
  cleanup_status=0
  # Only this invocation's uniquely labeled resources are eligible for deletion.
  if ! kubectl -n "$namespace" delete job -l "$run_label=$run_id" \
    --cascade=foreground --wait=true --ignore-not-found >/dev/null; then
    echo 'Owned Kubernetes Matomo operation Job cleanup failed' >&2
    cleanup_status=1
  fi
  if ! kubectl -n "$namespace" delete pod,service,networkpolicy,persistentvolumeclaim \
    -l "$run_label=$run_id" --wait=true --ignore-not-found >/dev/null; then
    echo 'Owned Kubernetes Matomo restore/test resource cleanup failed' >&2
    cleanup_status=1
  fi
  if ! kubectl -n "$namespace" exec "$database_pod" -- sh -c \
    'MYSQL_PWD="$(cat "$D0_SECRET_MATOMO_DB_ADMIN_FILE")" exec mariadb --user=root --database=matomo --execute="DELETE FROM matomo_option WHERE option_name = '\''d0_operations_sentinel'\''"'; then
    echo 'Owned Kubernetes Matomo operations sentinel cleanup failed' >&2
    cleanup_status=1
  fi
  if ! rm -rf "$work" || [ -e "$work" ]; then
    echo 'Owned Kubernetes Matomo temporary-directory cleanup failed' >&2
    cleanup_status=1
  fi
  if [ "$original_status" -ne 0 ]; then
    exit "$original_status"
  fi
  exit "$cleanup_status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

matomo_pod="${release}-matomo-0"
database_pod="${release}-matomo-db-0"
db_admin() {
  kubectl -n "$namespace" exec "$database_pod" -- sh -c \
    'MYSQL_PWD="$(cat "$D0_SECRET_MATOMO_DB_ADMIN_FILE")" exec mariadb --user=root --default-character-set=utf8mb4 --batch --skip-column-names --database=matomo --execute="$1"' \
    sh "$1"
}
restore_admin() {
  kubectl -n "$namespace" exec "$restore_db" -- sh -c \
    'MYSQL_PWD="$(cat /run/secrets/admin/credentials)" exec mariadb --user=root --default-character-set=utf8mb4 --batch --skip-column-names --database=mysql --execute="$1"' \
    sh "$1"
}
create_cron() {
  operation=$1
  job_name=$2
  kubectl -n "$namespace" create job "$job_name" \
    --from="cronjob/${release}-matomo-${operation}" >/dev/null
  kubectl -n "$namespace" label job "$job_name" "$run_label=$run_id" --overwrite >/dev/null
}
wait_job() {
  job_name=$1
  attempts=0
  while :; do
    complete=$(kubectl -n "$namespace" get job "$job_name" -o jsonpath='{.status.succeeded}')
    failed=$(kubectl -n "$namespace" get job "$job_name" -o jsonpath='{.status.failed}')
    if [ "${complete:-0}" -ge 1 ]; then
      return 0
    fi
    if [ "${failed:-0}" -ge 3 ]; then
      kubectl -n "$namespace" logs "job/$job_name" --all-containers --prefix --tail=80 || :
      echo "Kubernetes Matomo operation failed: $job_name" >&2
      return 1
    fi
    attempts=$((attempts + 2))
    if [ "$attempts" -ge "$timeout_seconds" ]; then
      echo "Timed out waiting for Kubernetes Matomo operation: $job_name" >&2
      return 1
    fi
    sleep 2
  done
}
wait_pod() {
  pod_name=$1
  attempts=0
  while :; do
    phase=$(kubectl -n "$namespace" get pod "$pod_name" -o jsonpath='{.status.phase}')
    case "$phase" in
      Succeeded) return 0;;
      Failed|Unknown)
        kubectl -n "$namespace" logs "$pod_name" --all-containers --prefix --tail=80 || :
        echo "Kubernetes Matomo utility pod failed: $pod_name" >&2
        return 1;;
    esac
    attempts=$((attempts + 2))
    if [ "$attempts" -ge "$timeout_seconds" ]; then
      echo "Timed out waiting for Kubernetes Matomo utility pod: $pod_name" >&2
      return 1
    fi
    sleep 2
  done
}
wait_failed_pod() {
  pod_name=$1
  attempts=0
  while :; do
    phase=$(kubectl -n "$namespace" get pod "$pod_name" -o jsonpath='{.status.phase}')
    case "$phase" in
      Failed) return 0;;
      Succeeded)
        echo "Kubernetes utility pod unexpectedly succeeded: $pod_name" >&2
        return 1;;
      Unknown)
        echo "Kubernetes utility pod state is unknown: $pod_name" >&2
        return 1;;
    esac
    attempts=$((attempts + 2))
    if [ "$attempts" -ge "$timeout_seconds" ]; then
      echo "Timed out waiting for expected Kubernetes utility-pod failure: $pod_name" >&2
      return 1
    fi
    sleep 2
  done
}
track_visit() {
  kubectl -n "$namespace" exec "$matomo_pod" -- curl \
    --fail --silent --show-error --output /dev/null --get \
    --data 'idsite=1' --data 'rec=1' --data 'action_name=d0-kubernetes-operations' \
    --data-urlencode "url=http://example.invalid/d0-kubernetes/$run_id" \
    --data "_id=$visitor" http://127.0.0.1:8080/matomo.php
}

kubectl -n "$namespace" get cronjob "${release}-matomo-archive" >/dev/null
kubectl -n "$namespace" get cronjob "${release}-matomo-retention" >/dev/null
kubectl -n "$namespace" get cronjob "${release}-matomo-backup" -o json >"$work/backup-cron.json"
kubectl -n "$namespace" get job -l d0.dev/job=matomo-init -o json >"$work/init-jobs.json"
kubectl -n "$namespace" get statefulset "${release}-matomo-db" -o json >"$work/database.json"
live_config_before=$(kubectl -n "$namespace" exec "$matomo_pod" -- \
  sha256sum /var/www/html/config/config.ini.php | cut -d ' ' -f 1)
live_server_uuid=$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'd0_operations_instance_uuid'")
printf '%s\n' "$live_server_uuid" | grep -Eiq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'

# Run the actual rendered CronJobs, not hand-built substitutes.
create_cron archive "$archive_job"
wait_job "$archive_job"
track_visit
expired_visit=$(db_admin "SELECT idvisit FROM matomo_log_visit WHERE idsite = 1 AND HEX(idvisitor) = UPPER('$visitor') ORDER BY idvisit DESC LIMIT 1")
case "$expired_visit" in *[!0-9]*|'') echo 'Kubernetes tracker did not create an expired-data fixture' >&2; exit 1;; esac
db_admin "UPDATE matomo_log_visit SET visit_first_action_time = UTC_TIMESTAMP() - INTERVAL 365 DAY, visit_last_action_time = UTC_TIMESTAMP() - INTERVAL 365 DAY WHERE idvisit = $expired_visit"
create_cron retention "$retention_job"
wait_job "$retention_job"
[ "$(db_admin "SELECT COUNT(*) FROM matomo_log_visit WHERE idvisit = $expired_visit")" = 0 ] || {
  echo 'Kubernetes Matomo retention did not delete the expired raw visit' >&2
  exit 1
}
archive_month=$(db_admin "SELECT DATE_FORMAT(UTC_TIMESTAMP(), '%Y_%m')")
case "$archive_month" in *[!0-9_]*|'') echo 'Could not determine the current Kubernetes Matomo archive schema' >&2; exit 1;; esac
# Exercise ReportsPurger itself with expired rows in both real archive table types.
db_admin "CREATE TABLE IF NOT EXISTS matomo_archive_numeric_1900_01 LIKE matomo_archive_numeric_$archive_month; CREATE TABLE IF NOT EXISTS matomo_archive_blob_1900_01 LIKE matomo_archive_blob_$archive_month; DELETE FROM matomo_archive_numeric_1900_01 WHERE name = 'd0_expired_report'; DELETE FROM matomo_archive_blob_1900_01 WHERE name = 'd0_expired_report'; INSERT INTO matomo_archive_numeric_1900_01 (idarchive, name, idsite, date1, date2, period, ts_archived, value) VALUES (1, 'd0_expired_report', 1, '1900-01-01', '1900-01-01', 1, '1900-01-02 00:00:00', 1); INSERT INTO matomo_archive_blob_1900_01 (idarchive, name, idsite, date1, date2, period, ts_archived, value) VALUES (1, 'd0_expired_report', 1, '1900-01-01', '1900-01-01', 1, '1900-01-02 00:00:00', 'expired-report')"
[ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_numeric_1900_01 WHERE name = 'd0_expired_report'")" = 1 ]
[ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_blob_1900_01 WHERE name = 'd0_expired_report'")" = 1 ]
create_cron retention "${retention_job}-reports"
wait_job "${retention_job}-reports"
for archive_type in numeric blob; do
  [ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_${archive_type}_1900_01 WHERE name = 'd0_expired_report'")" = 0 ] || {
    echo "Kubernetes Matomo retention did not purge the expired $archive_type report" >&2
    exit 1
  }
done
[ "$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'delete_logs_older_than'")" = 180 ]
[ "$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'delete_reports_older_than'")" = 24 ]
metrics=$(kubectl -n "$namespace" exec "$matomo_pod" -- curl \
  --fail --silent --show-error http://127.0.0.1:8080/d0-metrics.php)
for operation in archive retention; do
  printf '%s\n' "$metrics" | grep -Eq "^d0_matomo_operation_last_success_timestamp_seconds\\{operation=\"${operation}\"\\} [0-9]{1,10}$"
done

track_visit
visit=$(db_admin "SELECT idvisit FROM matomo_log_visit WHERE idsite = 1 AND HEX(idvisitor) = UPPER('$visitor') ORDER BY idvisit DESC LIMIT 1")
case "$visit" in *[!0-9]*|'') echo 'Kubernetes tracker did not create a numeric visit descriptor' >&2; exit 1;; esac
db_admin "INSERT INTO matomo_option (option_name, option_value, autoload) VALUES ('d0_operations_sentinel', '$sentinel', 0)"

# Reuse the actual operations image, secret volumes, and security context for a
# single rights pod. Export content is validated without printing visitor data.
python - "$work/backup-cron.json" "$work/rights.json" "$namespace" "$rights_pod" \
  "$run_id" "$run_label" "$visit" <<'PY'
import copy
import json
import sys

source, target, namespace, name, run_id, run_label, visit = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    cron = json.load(handle)
template = copy.deepcopy(cron["spec"]["jobTemplate"]["spec"]["template"])
template["metadata"]["name"] = name
template["metadata"]["namespace"] = namespace
template["metadata"].setdefault("labels", {})[run_label] = run_id
template["spec"]["restartPolicy"] = "Never"
script = """set -eu
/operations/rights.sh export --site 1 --visit "$D0_TEST_VISIT" --output /backup/rights.json
[ "$(stat -c '%a' /backup/rights.json)" = 600 ]
php -r '$payload = json_decode(file_get_contents("/backup/rights.json"), true, 512, JSON_THROW_ON_ERROR); $found = false; foreach ($payload as $rows) { foreach ($rows as $row) { if ((string) ($row["idvisit"] ?? "") === getenv("D0_TEST_VISIT")) { $found = true; } } } exit($found ? 0 : 1);'
/operations/rights.sh delete --site 1 --visit "$D0_TEST_VISIT"
"""
container = template["spec"]["containers"][0]
container["command"] = ["sh", "-c", script]
container.setdefault("env", []).append({"name": "D0_TEST_VISIT", "value": visit})
pod = {"apiVersion": "v1", "kind": "Pod", "metadata": template["metadata"], "spec": template["spec"]}
with open(target, "w", encoding="utf-8") as handle:
    json.dump(pod, handle)
PY
kubectl -n "$namespace" create -f "$work/rights.json" >/dev/null
wait_pod "$rights_pod"
[ "$(db_admin "SELECT COUNT(*) FROM matomo_log_visit WHERE idvisit = $visit")" = 0 ]

# Derive one-off pods from the actual initialization Job. Force its retained-version
# branch: a missing restic credential must fail before initialization, then the valid
# retry must publish a protected pre-upgrade snapshot and advance the marker.
kubectl -n "$namespace" exec "$matomo_pod" -- sh -c \
  "printf '0.0.0-test\n' > /var/www/html/d0-operations/core-version"
python - "$work/init-jobs.json" "$work/upgrade-failure.json" "$work/upgrade-success.json" \
  "$namespace" "$upgrade_failure_pod" "$upgrade_success_pod" "$run_id" "$run_label" <<'PY'
import copy
import json
import sys

(source, failure_target, success_target, namespace, failure_name, success_name,
 run_id, run_label) = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    jobs = json.load(handle)["items"]
assert jobs, "The rendered Matomo initialization Job is missing"
job = max(jobs, key=lambda item: item["metadata"]["creationTimestamp"])
for target, name, missing_credential in (
    (failure_target, failure_name, True),
    (success_target, success_name, False),
):
    template = copy.deepcopy(job["spec"]["template"])
    template["metadata"]["name"] = name
    template["metadata"]["namespace"] = namespace
    template["metadata"].setdefault("labels", {})[run_label] = run_id
    spec = template["spec"]
    spec["restartPolicy"] = "Never"
    spec.pop("initContainers", None)
    if missing_credential:
        container = spec["containers"][0]
        env = {item["name"]: item for item in container.get("env", [])}
        env["D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE"] = {
            "name": "D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE",
            "value": "/run/secrets/missing",
        }
        container["env"] = list(env.values())
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": template["metadata"], "spec": spec}
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(pod, handle)
PY
kubectl -n "$namespace" create -f "$work/upgrade-failure.json" >/dev/null
wait_failed_pod "$upgrade_failure_pod"
kubectl -n "$namespace" logs "$upgrade_failure_pod" >"$work/upgrade-failure.log"
[ "$(kubectl -n "$namespace" exec "$matomo_pod" -- cat /var/www/html/d0-operations/core-version)" = 0.0.0-test ]
kubectl -n "$namespace" create -f "$work/upgrade-success.json" >/dev/null
wait_pod "$upgrade_success_pod"
kubectl -n "$namespace" logs "$upgrade_success_pod" >"$work/upgrade-success.log"
[ "$(kubectl -n "$namespace" exec "$matomo_pod" -- cat /var/www/html/d0-operations/core-version)" != 0.0.0-test ]

# Start the real online backup CronJob and prove DB/web/tracker availability while
# its pod is running. The backup success marker is checked immediately afterward.
create_cron backup "$backup_job"
attempts=0
backup_pod=
while [ -z "$backup_pod" ]; do
  backup_pod=$(kubectl -n "$namespace" get pods -l "job-name=$backup_job" \
    -o jsonpath='{.items[0].metadata.name}')
  attempts=$((attempts + 1))
  [ "$attempts" -lt 60 ]
  sleep 1
done
attempts=0
while :; do
  phase=$(kubectl -n "$namespace" get pod "$backup_pod" -o jsonpath='{.status.phase}')
  [ "$phase" = Running ] && break
  if [ "$phase" = Succeeded ] || [ "$phase" = Failed ] || [ "$phase" = Unknown ]; then
    echo 'Kubernetes online backup completed before concurrent availability could be exercised' >&2
    exit 1
  fi
  attempts=$((attempts + 1))
  [ "$attempts" -lt "$timeout_seconds" ]
  sleep 1
done
[ "$(db_admin 'SELECT 1')" = 1 ]
kubectl -n "$namespace" exec "$matomo_pod" -- curl --fail --silent --show-error \
  http://127.0.0.1:8080/d0-health.php | grep -qx ok
track_visit
[ "$(kubectl -n "$namespace" get pod "$backup_pod" -o jsonpath='{.status.phase}')" = Running ] || {
  echo 'Kubernetes online backup completed before concurrent availability checks finished' >&2
  exit 1
}
wait_job "$backup_job"
metrics=$(kubectl -n "$namespace" exec "$matomo_pod" -- curl \
  --fail --silent --show-error http://127.0.0.1:8080/d0-metrics.php)
printf '%s\n' "$metrics" | grep -Eq '^d0_matomo_operation_last_success_timestamp_seconds\{operation="backup"\} [0-9]{1,10}$'

# Read restic metadata through the same rendered operations pod contract.
python - "$work/backup-cron.json" "$work/snapshot.json" "$namespace" "$snapshot_pod" \
  "$run_id" "$run_label" <<'PY'
import copy
import json
import sys

source, target, namespace, name, run_id, run_label = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    cron = json.load(handle)
template = copy.deepcopy(cron["spec"]["jobTemplate"]["spec"]["template"])
template["metadata"]["name"] = name
template["metadata"]["namespace"] = namespace
template["metadata"].setdefault("labels", {})[run_label] = run_id
template["spec"]["restartPolicy"] = "Never"
container = template["spec"]["containers"][0]
container["command"] = ["sh", "-c", """set -eu
. /operations/secrets.sh
export RESTIC_PASSWORD="$(matomo_restic_password)"
export RESTIC_REPOSITORY=/repository
exec restic snapshots --no-lock --json
"""]
for mount in container.get("volumeMounts", []):
    if mount["name"] == "matomo-backups":
        mount["readOnly"] = True
pod = {"apiVersion": "v1", "kind": "Pod", "metadata": template["metadata"], "spec": template["spec"]}
with open(target, "w", encoding="utf-8") as handle:
    json.dump(pod, handle)
PY
kubectl -n "$namespace" create -f "$work/snapshot.json" >/dev/null
wait_pod "$snapshot_pod"
kubectl -n "$namespace" logs "$snapshot_pod" >"$work/snapshots.json"
snapshot=$(python - "$work/snapshots.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    snapshots = json.load(handle)
assert any(
    "d0-matomo-pre-upgrade" in snapshot.get("tags", []) for snapshot in snapshots
), "Routine retention pruned the protected pre-upgrade snapshot"
print(max(snapshots, key=lambda snapshot: snapshot["time"])["short_id"])
PY
)
case "$snapshot" in *[!A-Za-z0-9_-]*|'') echo 'No valid Kubernetes Matomo snapshot was published' >&2; exit 1;; esac

# Build fresh database, service, PVC, data PVC, and narrowly additive network
# policy. Restore has no live matomo-data mount and no live dependency waiters.
python - "$work/backup-cron.json" "$work/database.json" "$work/restore.json" \
  "$namespace" "$release" "$run_id" "$run_label" "$restore_pod" "$restore_db" \
  "$restore_data" "$restore_policy" "$snapshot" "$sentinel" "$live_server_uuid" <<'PY'
import copy
import json
import sys

(source, database_source, target, namespace, release, run_id, run_label, restore_pod,
 restore_db, restore_data, restore_policy, snapshot, sentinel, live_server_uuid) = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    cron = json.load(handle)
with open(database_source, encoding="utf-8") as handle:
    database = json.load(handle)
labels = {run_label: run_id}
resources = []
for name in (restore_db, restore_data):
    resources.append({
        "apiVersion": "v1", "kind": "PersistentVolumeClaim",
        "metadata": {"name": name, "namespace": namespace, "labels": labels},
        "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}},
    })
resources.append({
    "apiVersion": "v1", "kind": "Service",
    "metadata": {"name": restore_db, "namespace": namespace, "labels": labels},
    "spec": {
        "selector": {"d0.dev/matomo-restore-db": run_id},
        "ports": [{"port": 3306, "targetPort": 3306}],
    },
})
resources.append({
    "apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
    "metadata": {"name": restore_policy, "namespace": namespace, "labels": labels},
    "spec": {
        "podSelector": {"matchLabels": labels},
        "policyTypes": ["Ingress", "Egress"],
        "ingress": [{"from": [{"podSelector": {"matchLabels": labels}}], "ports": [{"port": 3306}]}],
        "egress": [
            {"to": [{"podSelector": {"matchLabels": labels}}], "ports": [{"port": 3306}]},
            {"to": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
            }], "ports": [{"port": 53, "protocol": "UDP"}, {"port": 53, "protocol": "TCP"}]},
        ],
    },
})
image = database["spec"]["template"]["spec"]["containers"][0]["image"]
resources.append({
    "apiVersion": "v1", "kind": "Pod",
    "metadata": {
        "name": restore_db, "namespace": namespace,
        "labels": {**labels, "d0.dev/matomo-restore-db": run_id},
    },
    "spec": {
        "automountServiceAccountToken": False,
        "restartPolicy": "Never",
        "securityContext": {"runAsNonRoot": True, "fsGroup": 999},
        "containers": [{
            "name": "mariadb", "image": image, "imagePullPolicy": "IfNotPresent",
            "env": [{"name": "MARIADB_ROOT_PASSWORD_FILE", "value": "/run/secrets/admin/credentials"}],
            "securityContext": {
                "runAsNonRoot": True, "runAsUser": 999, "runAsGroup": 999,
                "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": False,
                "capabilities": {"drop": ["ALL"]},
            },
            "volumeMounts": [
                {"name": "data", "mountPath": "/var/lib/mysql"},
                {"name": "admin", "mountPath": "/run/secrets/admin", "readOnly": True},
            ],
        }],
        "volumes": [
            {"name": "data", "persistentVolumeClaim": {"claimName": restore_db}},
            {"name": "admin", "secret": {
                "secretName": "local-matomo-db-admin",
                "items": [{"key": "credentials", "path": "credentials"}], "defaultMode": 0o440,
            }},
        ],
    },
})
template = copy.deepcopy(cron["spec"]["jobTemplate"]["spec"]["template"])
template["metadata"]["name"] = restore_pod
template["metadata"]["namespace"] = namespace
# Do not inherit operational-job labels: their rendered NetworkPolicies would
# otherwise be unioned with the restore-only policy and expose the live backend.
template["metadata"]["labels"] = dict(labels)
spec = template["spec"]
spec["restartPolicy"] = "Never"
spec["automountServiceAccountToken"] = False
spec.pop("serviceAccountName", None)
spec.pop("initContainers", None)
container = spec["containers"][0]
container["command"] = ["/operations/restore.sh"]
container["volumeMounts"] = [m for m in container["volumeMounts"] if m["name"] != "matomo-data"]
for mount in container["volumeMounts"]:
    if mount["name"] == "matomo-backups":
        mount["readOnly"] = True
spec["volumes"] = [v for v in spec["volumes"] if v["name"] != "matomo-data"]
for alias in ("matomo-db-admin", "matomo-db-runtime"):
    container["volumeMounts"].append({"name": f"secret-{alias}", "mountPath": f"/run/secrets/{alias}", "readOnly": True})
    spec["volumes"].append({"name": f"secret-{alias}", "secret": {
        "secretName": f"local-{alias}", "items": [{"key": "credentials", "path": "credentials"}],
        "defaultMode": 0o440,
    }})
container["volumeMounts"].append({"name": "restore-data", "mountPath": "/restore/data"})
spec["volumes"].append({"name": "restore-data", "persistentVolumeClaim": {"claimName": restore_data}})
values = {
    "D0_RESTORE_ISOLATED": "yes",
    "D0_SERVICE_MATOMO_DB_HOST": f"{release}-matomo-db",
    "RESTORE_SNAPSHOT": snapshot,
    "RESTORE_MARIADB_HOST": restore_db,
    "RESTORE_LIVE_SERVER_UUID": live_server_uuid,
    "RESTORE_MATOMO_DATA": "/restore/data",
    "RESTORE_SENTINEL": sentinel,
    "D0_SECRET_MATOMO_DB_ADMIN_FILE": "/run/secrets/matomo-db-admin/credentials",
    "D0_SECRET_MATOMO_DB_RUNTIME_FILE": "/run/secrets/matomo-db-runtime/credentials",
}
env = {item["name"]: item for item in container.get("env", [])}
for name, value in values.items():
    env[name] = {"name": name, "value": value}
container["env"] = list(env.values())
resources.append({"apiVersion": "v1", "kind": "Pod", "metadata": template["metadata"], "spec": spec})
with open(target, "w", encoding="utf-8") as handle:
    for resource in resources:
        handle.write(json.dumps(resource) + "\n---\n")
PY
kubectl -n "$namespace" create -f "$work/restore.json" >/dev/null
attempts=0
until kubectl -n "$namespace" exec "$restore_db" -- sh -c \
  'MYSQL_PWD="$(cat /run/secrets/admin/credentials)" mariadb-admin --protocol=socket --user=root --silent ping' >/dev/null 2>&1; do
  attempts=$((attempts + 1))
  if [ "$attempts" -ge "$timeout_seconds" ]; then
    echo 'Fresh isolated Kubernetes MariaDB did not become available' >&2
    exit 1
  fi
  sleep 1
done
wait_pod "$restore_pod"
[ "$(restore_admin "SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo_restore'")" = 1 ]
[ "$(restore_admin "SELECT COUNT(*) FROM matomo_restore.matomo_option WHERE option_name = 'd0_operations_sentinel' AND option_value = '$sentinel'")" = 1 ]
[ "$(restore_admin "SELECT COUNT(*) FROM matomo_restore.matomo_report WHERE deleted = 0")" = 0 ]
[ "$(db_admin "SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo_restore'")" = 0 ]
[ "$live_config_before" = "$(kubectl -n "$namespace" exec "$matomo_pod" -- sha256sum /var/www/html/config/config.ini.php | cut -d ' ' -f 1)" ]
printf 'Kubernetes rendered CronJobs, rights export/delete, protected pre-upgrade backup, concurrent online backup, and fresh isolated suppressed exact-sentinel restore passed.\n'
